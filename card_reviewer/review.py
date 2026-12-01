"""Item-by-item whole-card distribution comparison for allowed pattern pairs."""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Sequence

from .distribution import ZERO, build_card_distribution
from .model import (
    ComparisonItem,
    GenerationRule,
    Observation,
    RegistrationOffset,
    pattern_to_blocks,
)
from .reconstruction import ReconstructionReport, verify_reconstruction


@dataclass(frozen=True)
class Difference:
    """One whole-card observation whose probability differs between patterns."""

    observation: Observation
    probability_x: Fraction
    probability_y: Fraction
    delta: Fraction

    def to_dict(self, *, microcells: int) -> dict[str, Any]:
        px, py = self.probability_x, self.probability_y
        return {
            "observation_bits": list(self.observation),
            "observation_blocks": pattern_to_blocks(self.observation, microcells),
            "probability_x": {"numerator": px.numerator, "denominator": px.denominator},
            "probability_y": {"numerator": py.numerator, "denominator": py.denominator},
            "probability_x_text": f"{px.numerator}/{px.denominator}"
            if px.denominator != 1
            else str(px.numerator),
            "probability_y_text": f"{py.numerator}/{py.denominator}"
            if py.denominator != 1
            else str(py.numerator),
            "delta": {"numerator": self.delta.numerator, "denominator": self.delta.denominator},
        }


@dataclass
class ComparisonResult:
    """Comparison of two exact whole-card distributions for one custodian."""

    custodian: str
    equal: bool
    support_size_x: int
    support_size_y: int
    difference_count: int
    witness: Difference | None
    differences: list[Difference] = field(default_factory=list)

    def to_dict(self, *, microcells: int, max_differences: int | None = 100) -> dict[str, Any]:
        diffs = self.differences
        truncated = False
        if max_differences is not None and len(diffs) > max_differences:
            diffs = diffs[:max_differences]
            truncated = True
        return {
            "custodian": self.custodian,
            "distributions_equal": self.equal,
            "support_size_pattern_x": self.support_size_x,
            "support_size_pattern_y": self.support_size_y,
            "difference_observation_count": self.difference_count,
            "differences_truncated": truncated,
            "witness": self.witness.to_dict(microcells=microcells) if self.witness else None,
            "differences": [d.to_dict(microcells=microcells) for d in diffs],
        }


@dataclass
class ItemReview:
    """One allowed comparison item, evaluated for every requested custodian."""

    index: int
    name: str
    pattern_x: Observation
    pattern_y: Observation
    results: dict[str, ComparisonResult]

    @property
    def equal(self) -> bool:
        """True iff the whole-card distribution is equal for every custodian."""
        return all(result.equal for result in self.results.values())

    def to_dict(self, *, microcells: int) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "pattern_x": list(self.pattern_x),
            "pattern_y": list(self.pattern_y),
            "distributions_equal_for_all_custodians": self.equal,
            "custodians": {
                custodian: result.to_dict(microcells=microcells)
                for custodian, result in self.results.items()
            },
        }


@dataclass
class ReviewReport:
    """Full review output: security items plus optional reconstruction checks."""

    name: str
    rule: GenerationRule
    items: list[ItemReview]
    reconstruction: ReconstructionReport | None = None

    @property
    def security_ok(self) -> bool:
        return all(item.equal for item in self.items)

    @property
    def reconstruction_ok(self) -> bool:
        return self.reconstruction is None or self.reconstruction.ok

    @property
    def accepted(self) -> bool:
        """Acceptance verdict: every comparison indistinguishable AND every
        allowed offset reads the original back with the public threshold."""
        return self.security_ok and self.reconstruction_ok

    def to_dict(self, *, max_failures: int | None = 50, max_differences: int | None = 100) -> dict[str, Any]:
        m = self.rule.microcells
        return {
            "name": self.name,
            "accepted": self.accepted,
            "security_ok": self.security_ok,
            "reconstruction_ok": self.reconstruction_ok,
            "rule": self.rule.to_dict(),
            "comparison_item_count": len(self.items),
            "items": [item.to_dict(microcells=m) for item in self.items],
            "reconstruction": (
                self.reconstruction.to_dict(max_failures=max_failures)
                if self.reconstruction is not None
                else None
            ),
        }


def compare_card_distributions(
    dist_x: dict[Observation, Fraction],
    dist_y: dict[Observation, Fraction],
    *,
    custodian: str = "A",
) -> ComparisonResult:
    """Compare two exact card distributions and pick a deterministic witness.

    The witness is the differing observation with the largest absolute
    probability gap; ties are broken by lexicographically smallest observation
    tuple so results are reproducible.
    """
    differences: list[Difference] = []
    for observation in set(dist_x) | set(dist_y):
        px = dist_x.get(observation, ZERO)
        py = dist_y.get(observation, ZERO)
        if px != py:
            differences.append(
                Difference(
                    observation=observation,
                    probability_x=px,
                    probability_y=py,
                    delta=px - py,
                )
            )
    differences.sort(key=lambda d: (-abs(d.delta), d.observation))
    witness = differences[0] if differences else None
    return ComparisonResult(
        custodian=custodian,
        equal=not differences,
        support_size_x=len(dist_x),
        support_size_y=len(dist_y),
        difference_count=len(differences),
        witness=witness,
        differences=differences,
    )


def compare_patterns(
    rule: GenerationRule,
    pattern_x: Sequence[int],
    pattern_y: Sequence[int],
    *,
    custodian: str = "A",
) -> ComparisonResult:
    """Convenience: compare one pair of patterns for one custodian."""
    dist_x = build_card_distribution(rule, pattern_x, custodian)
    dist_y = build_card_distribution(rule, pattern_y, custodian)
    return compare_card_distributions(dist_x, dist_y, custodian=custodian)


def _coerce_comparison(comp: Any, index: int) -> ComparisonItem:
    if isinstance(comp, ComparisonItem):
        return comp
    if isinstance(comp, dict):
        x = comp.get("x", comp.get("pattern_x", comp.get("a")))
        y = comp.get("y", comp.get("pattern_y", comp.get("b")))
        name = str(comp.get("name", f"item-{index + 1}"))
        if x is None or y is None:
            raise ValueError(
                f"comparison #{index} dict must provide x/y (or pattern_x/pattern_y)"
            )
        from .model import coerce_bits

        n_hint = None  # length validated later against the rule
        return ComparisonItem(coerce_bits(x, what=f"comparison {index} x"),
                              coerce_bits(y, what=f"comparison {index} y"), name)
    if isinstance(comp, (tuple, list)) and len(comp) == 2:
        from .model import coerce_bits

        x, y = comp
        if isinstance(x, ComparisonItem):  # pragma: no cover - defensive
            return x
        return ComparisonItem(
            coerce_bits(x, what=f"comparison {index} x"),
            coerce_bits(y, what=f"comparison {index} y"),
            name=f"item-{index + 1}",
        )
    raise TypeError(f"unsupported comparison item: {comp!r}")


def review_rule(
    rule: GenerationRule,
    comparisons: Sequence[ComparisonItem | Sequence[Sequence[int]] | dict],
    *,
    offsets: Sequence[RegistrationOffset] = (),
    threshold: int = 2,
    transparency: str = "or",
    images: Sequence[Sequence[int]] | None = None,
    custodians: Sequence[str] = ("A", "B"),
    check_reconstruction: bool = True,
    name: str = "",
) -> ReviewReport:
    """Run the full reviewer over a rule and an allowed comparison corpus.

    Parameters
    ----------
    rule:
        Validated :class:`GenerationRule`.
    comparisons:
        Sequence of :class:`ComparisonItem`, ``(x, y)`` bit-pattern pairs,
        or mapping specs (see ``card_reviewer.io`` for the JSON form).
    offsets:
        Allowed registration offsets for the overlay check.
    threshold:
        Public black-count threshold (decode black iff count >= threshold).
    transparency:
        ``"or"`` (physical) or ``"and"`` combination rule.
    images:
        Target original patterns for the reconstruction check.  Defaults to
        the deduplicated union of all patterns appearing in ``comparisons``.
    custodians:
        Which card owners to evaluate (default both ``"A"`` and ``"B"``).
    check_reconstruction:
        Set False to skip the overlay/threshold verification.
    """
    if not comparisons:
        raise ValueError("at least one comparison item is required")
    for custodian in custodians:
        if custodian not in ("A", "B"):
            raise ValueError(f"custodians must contain only 'A'/'B', got {custodian!r}")

    items: list[ItemReview] = []
    seen_patterns: list[Observation] = []
    for index, comp in enumerate(comparisons):
        item = _coerce_comparison(comp, index)
        if len(item.x) != rule.n_pixels or len(item.y) != rule.n_pixels:
            raise ValueError(
                f"comparison item {index} patterns must have length {rule.n_pixels}; "
                f"got {len(item.x)} and {len(item.y)}"
            )
        results: dict[str, ComparisonResult] = {}
        for custodian in custodians:
            dist_x = build_card_distribution(rule, item.x, custodian)
            dist_y = build_card_distribution(rule, item.y, custodian)
            results[custodian] = compare_card_distributions(
                dist_x, dist_y, custodian=custodian
            )
        items.append(
            ItemReview(
                index=index,
                name=item.name or f"item-{index + 1}",
                pattern_x=item.x,
                pattern_y=item.y,
                results=results,
            )
        )
        for pat in (item.x, item.y):
            if pat not in seen_patterns:
                seen_patterns.append(pat)

    reconstruction: ReconstructionReport | None = None
    if check_reconstruction:
        if not images:
            target_images = seen_patterns
        else:
            target_images = [tuple(int(b) for b in p) for p in images]
        reconstruction = verify_reconstruction(
            rule,
            target_images,
            list(offsets),
            threshold=threshold,
            transparency=transparency,
        )

    return ReviewReport(
        name=name or rule.name,
        rule=rule,
        items=items,
        reconstruction=reconstruction,
    )


def format_report_text(report: ReviewReport) -> str:
    """Render a compact human-readable verdict (used by the CLI demo)."""
    lines: list[str] = []
    title = report.name or "card-rule review"
    lines.append(f"=== 生成规则审查报告: {title} ===")
    lines.append(
        f"像素数 N={report.rule.n_pixels} width={report.rule.width} "
        f"微格数 m={report.rule.microcells} 置换模式={report.rule.permutation_mode}"
    )
    lines.append("")
    lines.append("[1] 单保管员整张卡分布逐项比对 (精确有理数)")
    for item in report.items:
        px = "".join(map(str, item.pattern_x))
        py = "".join(map(str, item.pattern_y))
        verdict = "相同 ✅" if item.equal else "不同 ❌"
        lines.append(f"  #{item.index + 1} {item.name}: {px} vs {py} -> {verdict}")
        for custodian, res in item.results.items():
            if res.equal:
                lines.append(
                    f"      保管员 {custodian}: 分布完全相同 "
                    f"(支撑大小 {res.support_size_x}/{res.support_size_y})"
                )
            else:
                w = res.witness
                assert w is not None
                blocks = pattern_to_blocks(w.observation, report.rule.microcells)
                lines.append(
                    f"      保管员 {custodian}: 发现 {res.difference_count} 个不同观察; "
                    f"见证观察={blocks}"
                )
                lines.append(
                    f"        P(该观察 | 图案X) = "
                    f"{w.probability_x.numerator}/{w.probability_x.denominator}; "
                    f"P(该观察 | 图案Y) = "
                    f"{w.probability_y.numerator}/{w.probability_y.denominator}"
                )
    lines.append("")
    lines.append("[2] 叠合套准偏移 + 公开阈值读回检查")
    recon = report.reconstruction
    if recon is None:
        lines.append("  已跳过重建检查。")
    else:
        lines.append(
            f"  阈值 t={recon.threshold}, 透明规则={recon.transparency}; "
            f"总检查 {len(recon.checks)} 组, 全部通过: {'是 ✅' if recon.ok else '否 ❌'}"
        )
        for check in recon.checks:
            pat = "".join(map(str, check.pattern))
            status = "通过 ✅" if check.ok else f"失败 ❌ ({len(check.failures)} 个像素失配)"
            lines.append(
                f"    图案 {pat} 偏移 {check.offset}: {status} "
                f"(枚举印刷 outcomes={check.outcomes_checked})"
            )
            if not check.ok and check.failures:
                f0 = check.failures[0]
                lines.append(
                    f"      首条见证: 像素#{f0.pixel_index} 期望={f0.expected} "
                    f"解码={f0.decoded} 叠合黑格数={f0.black_count} "
                    f"阈值={f0.threshold} 该卡对概率="
                    f"{f0.probability.numerator}/{f0.probability.denominator}"
                )
    lines.append("")
    lines.append(
        f"总体验收结论: {'通过 (安全且可读回) ✅' if report.accepted else '不通过 ❌'}"
    )
    return "\n".join(lines)
