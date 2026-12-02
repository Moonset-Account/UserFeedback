"""Pre-release layout verification.

For every allowed sample and every level that can have non-zero mip weight the
module:

1. applies the exact rational affine map to the rational sample coordinate;
2. builds the four adjacent bilinear texels with exact weights and drops
   zero-weight corners;
3. applies the declared edge replication rule (clamp / repeat / mirror
   resolve the neighbor inside the texture rect; ``direct`` and
   ``replicate_band`` address atlas cells raw);
4. classifies each actually-read cell against the tenant ownership grid:
   own texture / another tenant / uninitialized / outside atlas;
5. emits :class:`Finding` objects carrying enough exact data to recompute the
   sampling coordinates step by step.

The acceptance pattern required by the task -- finest level clean, the level
one mip down already overflowing -- is evaluated by
:class:`AcceptanceVerdict`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from .geometry import (
    Affine2D,
    Footprint,
    Rat,
    Rect,
    bilinear_footprint,
    clamp_cell_to_rect,
    frac_str,
    mirror_cell_to_rect,
    rat,
    repeat_cell_to_rect,
)
from .model import (
    EDGE_CLAMP,
    EDGE_DIRECT,
    EDGE_MIRROR,
    EDGE_REPEAT,
    EDGE_REPLICATE_BAND,
    Layout,
    Owner,
    Placement,
    SampleSpec,
)

# Classification labels ----------------------------------------------------

CLASS_SAFE_OWN = "safe_own"
CLASS_OTHER_TENANT = "other_tenant"
CLASS_UNINITIALIZED = "uninitialized"
CLASS_OUTSIDE_ATLAS = "outside_atlas"

FINDING_OTHER = "other_tenant"
FINDING_UNINIT = "uninitialized"
FINDING_OUTSIDE = "outside_atlas"

UNSAFE_CLASSES = {CLASS_OTHER_TENANT, CLASS_UNINITIALIZED, CLASS_OUTSIDE_ATLAS}


@dataclass
class CellHit:
    """One active (non-zero bilinear weight) corner read."""

    level: int
    sample_id: str
    texture_id: str
    tenant_id: str
    corner_label: str
    raw_cell: tuple[int, int]
    read_cell: tuple[int, int]
    weight: Rat
    edge_rule: str
    edge_resolved: bool
    classification: str
    owners: list[Owner] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "sample_id": self.sample_id,
            "texture_id": self.texture_id,
            "tenant_id": self.tenant_id,
            "corner": self.corner_label,
            "raw_cell": list(self.raw_cell),
            "read_cell": list(self.read_cell),
            "weight": frac_str(self.weight),
            "edge_rule": self.edge_rule,
            "edge_resolved": self.edge_resolved,
            "classification": self.classification,
            "owners": [o.to_dict() for o in self.owners],
        }


@dataclass
class LevelEvaluation:
    """Full recomputation record for one sample on one level."""

    sample_id: str
    texture_id: str
    level: int
    coord: tuple[Rat, Rat]
    affine: Affine2D
    mapped: tuple[Rat, Rat]
    footprint: Footprint
    edge_rule: str
    weight_range: tuple[Rat, Rat] | None
    hits: list[CellHit]

    @property
    def findings_hits(self) -> list[CellHit]:
        return [h for h in self.hits if h.classification in UNSAFE_CLASSES]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "texture_id": self.texture_id,
            "level": self.level,
            "coord": [frac_str(self.coord[0]), frac_str(self.coord[1])],
            "affine": self.affine.to_dict(),
            "mapped": [frac_str(self.mapped[0]), frac_str(self.mapped[1])],
            "footprint": {
                "x0": self.footprint.x0,
                "y0": self.footprint.y0,
                "x1": self.footprint.x1,
                "y1": self.footprint.y1,
                "fx": frac_str(self.footprint.fx),
                "fy": frac_str(self.footprint.fy),
                "corners": [
                    {
                        "label": c.label,
                        "cell": list(c.cell),
                        "weight": frac_str(c.weight),
                        "read": c.is_read,
                    }
                    for c in self.footprint.corners
                ],
            },
            "edge_rule": self.edge_rule,
            "weight_range": (
                [frac_str(self.weight_range[0]), frac_str(self.weight_range[1])]
                if self.weight_range is not None
                else None
            ),
            "hits": [h.to_dict() for h in self.hits],
        }


@dataclass
class Finding:
    """A single unsafe read with a fully recomputable coordinate trace."""

    finding_id: str
    sample_id: str
    texture_id: str
    tenant_id: str
    level: int
    kind: str
    cell: tuple[int, int]
    raw_cell: tuple[int, int]
    corner_label: str
    weight: Rat
    mapped: tuple[Rat, Rat]
    coord: tuple[Rat, Rat]
    edge_rule: str
    foreign_textures: list[str]
    foreign_tenants: list[str]
    trace: list[str]

    def recompute_text(self) -> str:
        return "\n".join(self.trace)

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "sample_id": self.sample_id,
            "texture_id": self.texture_id,
            "tenant_id": self.tenant_id,
            "level": self.level,
            "kind": self.kind,
            "cell": list(self.cell),
            "raw_cell": list(self.raw_cell),
            "corner": self.corner_label,
            "weight": frac_str(self.weight),
            "coord": [frac_str(self.coord[0]), frac_str(self.coord[1])],
            "mapped": [frac_str(self.mapped[0]), frac_str(self.mapped[1])],
            "edge_rule": self.edge_rule,
            "foreign_textures": self.foreign_textures,
            "foreign_tenants": self.foreign_tenants,
            "recompute_trace": self.trace,
        }


@dataclass
class AcceptanceVerdict:
    fine_level: int | None
    coarse_level: int | None
    fine_clean: bool
    coarse_violation_count: int
    matches: bool
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fine_level": self.fine_level,
            "coarse_level": self.coarse_level,
            "fine_clean": self.fine_clean,
            "coarse_violation_count": self.coarse_violation_count,
            "matches_acceptance_pattern": self.matches,
            "reasons": self.reasons,
        }


@dataclass
class VerificationReport:
    name: str
    input_issues: list[str]
    evaluations: list[LevelEvaluation]
    findings: list[Finding]
    acceptance: AcceptanceVerdict

    @property
    def ok(self) -> bool:
        return not self.findings and not self.input_issues

    def findings_for(self, texture_id: str | None = None,
                     level: int | None = None) -> list[Finding]:
        out = self.findings
        if texture_id is not None:
            out = [f for f in out if f.texture_id == texture_id]
        if level is not None:
            out = [f for f in out if f.level == level]
        return out

    def offending_groups(self) -> list[dict[str, Any]]:
        """Group findings by ``(texture, level)`` as required by the task."""
        groups: dict[tuple[str, int], dict[str, Any]] = {}
        for f in self.findings:
            key = (f.texture_id, f.level)
            g = groups.setdefault(key, {
                "texture_id": f.texture_id,
                "tenant_id": f.tenant_id,
                "level": f.level,
                "kinds": set(),
                "cells": set(),
                "sample_ids": set(),
                "foreign_textures": set(),
                "finding_ids": [],
            })
            g["kinds"].add(f.kind)
            g["cells"].add(f.cell)
            g["sample_ids"].add(f.sample_id)
            g["foreign_textures"].update(f.foreign_textures)
            g["finding_ids"].append(f.finding_id)
        result = []
        for g in sorted(groups.values(), key=lambda d: (d["level"], d["texture_id"])):
            result.append({
                "texture_id": g["texture_id"],
                "tenant_id": g["tenant_id"],
                "level": g["level"],
                "kinds": sorted(g["kinds"]),
                "cells": sorted(list(c) for c in g["cells"]),
                "sample_ids": sorted(g["sample_ids"]),
                "foreign_textures": sorted(g["foreign_textures"]),
                "finding_ids": g["finding_ids"],
            })
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "input_issues": self.input_issues,
            "findings": [f.to_dict() for f in self.findings],
            "offending_groups": self.offending_groups(),
            "acceptance": self.acceptance.to_dict(),
            "evaluations": [e.to_dict() for e in self.evaluations],
        }

    def render_text(self) -> str:
        lines: list[str] = []
        lines.append(f"=== 图集布局核验报告: {self.name} ===")
        if self.input_issues:
            lines.append("输入一致性问题:")
            lines.extend(f"  - {msg}" for msg in self.input_issues)
        if not self.findings:
            lines.append("结论: 所有允许采样在所有非零权重层级都只读取本租户格子。")
        else:
            lines.append(f"结论: 发现 {len(self.findings)} 处越界读取，分组如下:")
            for g in self.offending_groups():
                lines.append(
                    f"  [纹理 {g['texture_id']} / 租户 {g['tenant_id']} / "
                    f"级 L{g['level']}] 类型={','.join(g['kinds'])} "
                    f"格子={g['cells']} 样本={g['sample_ids']} "
                    f"外源纹理={g['foreign_textures']}"
                )
            lines.append("")
            for f in self.findings:
                lines.append(f"-- {f.finding_id} {f.kind} @ {f.cell} "
                             f"(texture={f.texture_id}, level=L{f.level})")
                lines.extend("   " + t for t in f.trace)
        a = self.acceptance
        lines.append("")
        lines.append(
            f"验收模式(最细 L{a.fine_level} 干净 -> 缩小一级 L{a.coarse_level} 越界): "
            f"{'满足' if a.matches else '不满足'}"
        )
        for reason in a.reasons:
            lines.append(f"  - {reason}")
        return "\n".join(lines)


# Classification -----------------------------------------------------------


def classify_cell(
    layout: Layout,
    level: int,
    cell: tuple[int, int],
    texture_id: str,
    grid: dict[int, dict[tuple[int, int], list[Owner]]] | None = None,
) -> tuple[str, list[Owner]]:
    """Classify an atlas cell for a read issued by ``texture_id``."""
    spec = layout.levels.get(level)
    cx, cy = cell
    if spec is None or not (0 <= cx < spec.width and 0 <= cy < spec.height):
        return CLASS_OUTSIDE_ATLAS, []
    if grid is None:
        grid = layout.ownership_grid()
    owners = grid.get(level, {}).get(cell, [])
    if not owners:
        return CLASS_UNINITIALIZED, []
    foreign = [o for o in owners if o.texture_id != texture_id]
    if foreign:
        return CLASS_OTHER_TENANT, owners
    return CLASS_SAFE_OWN, owners


def _resolve_for_rule(
    raw_cell: tuple[int, int], placement: Placement
) -> tuple[tuple[int, int], bool]:
    """Return the actual cache cell read under the declared edge rule."""
    rule = placement.edge_rule
    if rule == EDGE_CLAMP:
        return clamp_cell_to_rect(raw_cell, placement.rect), True
    if rule == EDGE_REPEAT:
        return repeat_cell_to_rect(raw_cell, placement.rect), True
    if rule == EDGE_MIRROR:
        return mirror_cell_to_rect(raw_cell, placement.rect), True
    # direct and replicate_band address the raw atlas cell.
    return raw_cell, False


def _kind_for(classification: str) -> str | None:
    return {
        CLASS_OTHER_TENANT: FINDING_OTHER,
        CLASS_UNINITIALIZED: FINDING_UNINIT,
        CLASS_OUTSIDE_ATLAS: FINDING_OUTSIDE,
    }.get(classification)


def evaluate_sample_level(
    layout: Layout,
    sample: SampleSpec,
    level: int,
    grid: dict[int, dict[tuple[int, int], list[Owner]]] | None = None,
) -> LevelEvaluation:
    """Recompute one sample on one level (exact arithmetic)."""
    if grid is None:
        grid = layout.ownership_grid()
    affine = sample.maps[level]
    coord = sample.coord
    mapped = affine.apply(coord)
    footprint = bilinear_footprint(*mapped)

    placement = layout.placement(sample.texture_id, level)
    if placement is None:
        # No rectangle for this texture on this level: treat as direct and
        # attribute to the sample's texture id; verification records an
        # input issue separately.
        rule = EDGE_DIRECT
        tenant_id = "unknown"
    else:
        rule = placement.edge_rule
        tenant_id = placement.tenant_id

    wr = sample.weight_ranges.get(level)
    hits: list[CellHit] = []
    for corner in footprint.corners:
        if corner.weight == 0:
            continue  # zero-weight cell is not a read
        raw_cell = corner.cell
        read_cell, resolved = _resolve_for_rule(raw_cell, placement) if placement else (raw_cell, False)
        classification, owners = classify_cell(
            layout, level, read_cell, sample.texture_id, grid
        )
        # Edge-resolved reads are by construction inside the texture rect;
        # if overlapping rectangles make classification foreign, keep that
        # signal (layout overlap defect) rather than hiding it.
        hits.append(CellHit(
            level=level,
            sample_id=sample.sample_id,
            texture_id=sample.texture_id,
            tenant_id=tenant_id,
            corner_label=corner.label,
            raw_cell=raw_cell,
            read_cell=read_cell,
            weight=corner.weight,
            edge_rule=rule,
            edge_resolved=resolved,
            classification=classification,
            owners=owners,
        ))

    return LevelEvaluation(
        sample_id=sample.sample_id,
        texture_id=sample.texture_id,
        level=level,
        coord=coord,
        affine=affine,
        mapped=mapped,
        footprint=footprint,
        edge_rule=rule,
        weight_range=(wr.lo, wr.hi) if wr is not None else None,
        hits=hits,
    )


def mip_pair_weights(mip: Rat) -> tuple[int, int, Rat, Rat]:
    """Exact trilinear pair for a continuous mip coordinate.

    Returns ``(level_lo, level_hi, w_lo, w_hi)`` where
    ``w_lo = 1 - frac(mip)`` and ``w_hi = frac(mip)``.  A zero weight means
    that layer contributes no reads.
    """
    mip = rat(mip)
    lo = math_floor(mip)
    frac = mip - lo
    return lo, lo + 1, 1 - frac, frac


def math_floor(value: Rat) -> int:
    import math

    return math.floor(value)


def evaluate_mip_pair(
    layout: Layout, sample: SampleSpec, mip: Rat,
    grid: dict[int, dict[tuple[int, int], list[Owner]]] | None = None,
) -> list[tuple[LevelEvaluation, Rat]]:
    """Evaluate both interpolation layers with their exact blend weights.

    Layers whose blend weight is exactly zero are omitted (the rule that a
    zero-weight layer is not computed as a read).  When both weights are
    non-zero both levels are evaluated.
    """
    lo, hi, w_lo, w_hi = mip_pair_weights(mip)
    out: list[tuple[LevelEvaluation, Rat]] = []
    if w_lo > 0 and lo in sample.maps:
        out.append((evaluate_sample_level(layout, sample, lo, grid), w_lo))
    if w_hi > 0 and hi in sample.maps:
        out.append((evaluate_sample_level(layout, sample, hi, grid), w_hi))
    return out


# Main entry point ---------------------------------------------------------


def _build_finding(
    idx: int,
    ev: LevelEvaluation,
    hit: CellHit,
) -> Finding:
    kind = _kind_for(hit.classification) or FINDING_UNINIT
    foreign = [o for o in hit.owners if o.texture_id != ev.texture_id]
    foreign_textures = sorted({o.texture_id for o in foreign})
    foreign_tenants = sorted({o.tenant_id for o in foreign})

    trace: list[str] = []
    trace.extend(ev.footprint.trace(coord=ev.coord, affine=ev.affine))
    trace.append(
        f"该角点实际读取格子: {hit.read_cell}"
        + (f"（边缘规则 {hit.edge_rule} 将原始邻格 {hit.raw_cell} "
           f"解析到本纹理矩形内）" if hit.edge_resolved else
           f"（边缘规则 {hit.edge_rule}，直接按图集坐标读取原始邻格）")
    )
    if hit.classification == CLASS_OTHER_TENANT:
        trace.append(
            f"归属判定: 格子 {hit.read_cell} 属于其他租户 "
            f"纹理 {foreign_textures} / 租户 {foreign_tenants}，"
            f"本样本属于纹理 {ev.texture_id}（租户 {hit.tenant_id}）"
        )
    elif hit.classification == CLASS_UNINITIALIZED:
        trace.append(
            f"归属判定: 格子 {hit.read_cell} 不属于任何纹理矩形或复制边带，"
            f"为未初始化格子"
        )
    else:
        trace.append(
            f"归属判定: 格子 {hit.read_cell} 超出 {ev.level} 级图集范围"
        )
    trace.append(
        f"复算结论: 样本 {ev.sample_id}（纹理 {ev.texture_id}）在 L{ev.level} "
        f"因角点 {hit.corner_label}（权重 {frac_str(hit.weight)}>0）"
        f"读到违规格子 {hit.read_cell}，类型={kind}"
    )

    return Finding(
        finding_id=f"F{idx:04d}",
        sample_id=ev.sample_id,
        texture_id=ev.texture_id,
        tenant_id=hit.tenant_id,
        level=ev.level,
        kind=kind,
        cell=hit.read_cell,
        raw_cell=hit.raw_cell,
        corner_label=hit.corner_label,
        weight=hit.weight,
        mapped=ev.mapped,
        coord=ev.coord,
        edge_rule=ev.edge_rule,
        foreign_textures=foreign_textures,
        foreign_tenants=foreign_tenants,
        trace=trace,
    )


def check_acceptance(
    report: VerificationReport,
    fine_level: int | None = None,
    coarse_level: int | None = None,
) -> AcceptanceVerdict:
    """Evaluate the required acceptance pattern.

    Defaults: finest atlas level (minimum level index) must be clean and the
    next level (``fine + 1``, i.e. one mip shrink) must contain violations.
    """
    if fine_level is None:
        levels = sorted({f.level for f in report.evaluations})
        fine_level = min(levels) if levels else None
    if coarse_level is None and fine_level is not None:
        coarse_level = fine_level + 1
    fine_clean = fine_level is not None and not report.findings_for(level=fine_level)
    coarse_count = len(report.findings_for(level=coarse_level)) if coarse_level is not None else 0
    coarse_bad = coarse_count > 0
    reasons: list[str] = []
    if fine_level is None:
        reasons.append("没有可评估的层级")
    else:
        reasons.append(
            f"最细级 L{fine_level}: {'无越界读取' if fine_clean else '存在越界读取（不满足最细级干净）'}"
        )
    if coarse_level is None:
        reasons.append("缺少缩小一级的层级，无法构成验收模式")
    else:
        reasons.append(
            f"缩小一级 L{coarse_level}: {coarse_count} 处越界读取"
            + ("（符合“缩小一级才越界”）" if coarse_bad else "（未发现越界）")
        )
    matches = bool(fine_clean and coarse_bad)
    if matches:
        reasons.append("验收模式成立: 最细一级没问题，缩小一级才发生越界")
    return AcceptanceVerdict(
        fine_level=fine_level,
        coarse_level=coarse_level,
        fine_clean=fine_clean,
        coarse_violation_count=coarse_count,
        matches=matches,
        reasons=reasons,
    )


def verify_layout(
    layout: Layout,
    fine_level: int | None = None,
    coarse_level: int | None = None,
) -> VerificationReport:
    """Run the full verification and build the report."""
    issues = layout.input_issues()
    grid = layout.ownership_grid()
    evaluations: list[LevelEvaluation] = []
    findings: list[Finding] = []

    for sample in layout.samples:
        for level in sample.participating_levels():
            if level not in sample.maps:
                continue  # recorded as input issue
            ev = evaluate_sample_level(layout, sample, level, grid)
            evaluations.append(ev)
            for hit in ev.findings_hits:
                findings.append((ev, hit))

    # Deterministic ordering and stable ids.
    findings.sort(key=lambda f: (
        f[1].level, f[0].sample_id, f[1].corner_label, f[1].read_cell
    ))
    built = [_build_finding(i + 1, ev, hit)
             for i, (ev, hit) in enumerate(findings)]

    report = VerificationReport(
        name=layout.name,
        input_issues=issues,
        evaluations=evaluations,
        findings=built,
        acceptance=AcceptanceVerdict(None, None, False, 0, False),
    )
    report.acceptance = check_acceptance(report, fine_level, coarse_level)
    return report
