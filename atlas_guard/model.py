"""Input domain model for the atlas layout guard.

A :class:`Layout` is the complete pre-release snapshot:

* :class:`LevelSpec` -- atlas dimensions per mip level (texel grid);
* :class:`Placement` -- one public texture's rectangle on one level, with the
  edge replication rule in effect for that level;
* :class:`ReplicaBand` -- an already-present tenant-owned edge replica band
  (optional; repair creates new ones);
* :class:`SampleSpec` -- an allowed rational sample coordinate of a public
  texture, its affine map to every relevant level's center space, and the
  per-level mip weight ranges;
* :class:`FreeRect` -- a rectangle the repair planner may write into.

The JSON schema uses integers for cell rectangles and strings such as
``"3/4"`` (or JSON numbers) for rationals.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .geometry import Affine2D, Rat, Rect, frac_str, rat

# Edge rules ---------------------------------------------------------------

EDGE_DIRECT = "direct"
"""Raw atlas bilinear reads: the four neighbor cells are addressed as-is."""

EDGE_CLAMP = "clamp_to_edge"
"""Out-of-rect neighbor indices are clamped to the rect boundary texels."""

EDGE_REPEAT = "repeat"
"""Out-of-rect neighbor indices wrap periodically inside the rect."""

EDGE_MIRROR = "mirror"
"""Out-of-rect neighbor indices are reflected across the rect edges."""

EDGE_REPLICATE_BAND = "replicate_band"
"""Raw reads happen, but out-of-rect cells must be tenant-owned replica bands."""

EDGE_RULES = {
    EDGE_DIRECT,
    EDGE_CLAMP,
    EDGE_REPEAT,
    EDGE_MIRROR,
    EDGE_REPLICATE_BAND,
}

EDGE_ALIASES = {
    "clamp": EDGE_CLAMP,
    "clamp": EDGE_CLAMP,
    "clamp-to-edge": EDGE_CLAMP,
    "clamp_to_edge": EDGE_CLAMP,
    "edge": EDGE_CLAMP,
    "repeat": EDGE_REPEAT,
    "wrap": EDGE_REPEAT,
    "mirror": EDGE_MIRROR,
    "reflect": EDGE_MIRROR,
    "direct": EDGE_DIRECT,
    "none": EDGE_DIRECT,
    "atlas": EDGE_DIRECT,
    "replicate": EDGE_REPLICATE_BAND,
    "replicate_band": EDGE_REPLICATE_BAND,
    "edge_band": EDGE_REPLICATE_BAND,
    "copy_edge": EDGE_REPLICATE_BAND,
}


def normalize_edge_rule(value: str | None) -> str:
    if value is None:
        return EDGE_DIRECT
    key = str(value).strip().lower().replace("-", "_")
    if key in EDGE_RULES:
        return key
    if key in EDGE_ALIASES:
        return EDGE_ALIASES[key]
    raise ValueError(f"unknown edge replication rule: {value!r}")


# Domain objects -----------------------------------------------------------


@dataclass(frozen=True)
class LevelSpec:
    level: int
    width: int
    height: int

    def to_dict(self) -> dict[str, int]:
        return {"level": self.level, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LevelSpec":
        return cls(int(data["level"]), int(data["width"]), int(data["height"]))


@dataclass(frozen=True)
class Placement:
    """A texture rectangle on one atlas level."""

    texture_id: str
    tenant_id: str
    level: int
    rect: Rect
    edge_rule: str = EDGE_DIRECT

    def __post_init__(self) -> None:
        normalize_edge_rule(self.edge_rule)  # validate early

    def to_dict(self) -> dict[str, Any]:
        return {
            "texture_id": self.texture_id,
            "tenant_id": self.tenant_id,
            "level": self.level,
            "rect": self.rect.to_dict(),
            "edge_rule": self.edge_rule,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any],
                  default_rules: dict[str, str] | None = None) -> "Placement":
        tid = str(data["texture_id"])
        rule = data.get("edge_rule")
        if rule is None and default_rules and tid in default_rules:
            rule = default_rules[tid]
        return cls(
            texture_id=tid,
            tenant_id=str(data["tenant_id"]),
            level=int(data["level"]),
            rect=Rect.from_dict(data["rect"]),
            edge_rule=normalize_edge_rule(rule or EDGE_DIRECT),
        )


@dataclass(frozen=True)
class ReplicaBand:
    """An already copied edge band occupying atlas cells of one tenant."""

    texture_id: str
    tenant_id: str
    level: int
    rect: Rect
    side: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "texture_id": self.texture_id,
            "tenant_id": self.tenant_id,
            "level": self.level,
            "rect": self.rect.to_dict(),
            "side": self.side,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReplicaBand":
        return cls(
            texture_id=str(data["texture_id"]),
            tenant_id=str(data["tenant_id"]),
            level=int(data["level"]),
            rect=Rect.from_dict(data["rect"]),
            side=data.get("side"),
        )


@dataclass(frozen=True)
class WeightRange:
    """Possible contribution weight of one mip level in inter-level blending."""

    lo: Rat
    hi: Rat

    def __post_init__(self) -> None:
        lo, hi = rat(self.lo), rat(self.hi)
        if lo < 0 or hi > 1 or lo > hi:
            raise ValueError(f"weight range must satisfy 0 <= lo <= hi <= 1: {lo}..{hi}")
        object.__setattr__(self, "lo", lo)
        object.__setattr__(self, "hi", hi)

    @property
    def active(self) -> bool:
        """The level can have a non-zero weight (hi > 0)."""
        return self.hi > 0

    def to_dict(self) -> list[str]:
        return [frac_str(self.lo), frac_str(self.hi)]

    @classmethod
    def from_pair(cls, pair: object) -> "WeightRange":
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            return cls(pair[0], pair[1])
        raise ValueError(f"weight range must be [lo, hi], got {pair!r}")


@dataclass(frozen=True)
class SampleSpec:
    """An allowed rational sampling coordinate for one public texture."""

    sample_id: str
    texture_id: str
    coord: tuple[Rat, Rat]
    maps: dict[int, Affine2D]
    weight_ranges: dict[int, WeightRange] = field(default_factory=dict)
    mip: Rat | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "coord", (rat(self.coord[0]), rat(self.coord[1])))
        if self.mip is not None:
            object.__setattr__(self, "mip", rat(self.mip))
        normalized: dict[int, Affine2D] = {}
        for level, aff in self.maps.items():
            normalized[int(level)] = aff if isinstance(aff, Affine2D) else Affine2D.from_dict(aff)
        object.__setattr__(self, "maps", normalized)
        ranges: dict[int, WeightRange] = {}
        for level, wr in self.weight_ranges.items():
            ranges[int(level)] = wr if isinstance(wr, WeightRange) else WeightRange.from_pair(wr)
        object.__setattr__(self, "weight_ranges", ranges)

    def participating_levels(self) -> list[int]:
        """Levels that must be computed for this sample.

        With explicit weight ranges every level whose upper bound is positive
        participates (conservative over all allowed mip blends).  Without
        ranges every level carrying an affine map is checked at weight one.
        """
        if self.weight_ranges:
            return sorted(lv for lv, wr in self.weight_ranges.items() if wr.active)
        return sorted(self.maps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "texture_id": self.texture_id,
            "coord": [frac_str(self.coord[0]), frac_str(self.coord[1])],
            "maps": {str(lv): aff.to_dict() for lv, aff in sorted(self.maps.items())},
            "weight_ranges": {
                str(lv): wr.to_dict()
                for lv, wr in sorted(self.weight_ranges.items())
            },
            **({"mip": frac_str(self.mip)} if self.mip is not None else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SampleSpec":
        coord = data["coord"]
        maps = {
            int(lv): Affine2D.from_dict(aff)
            for lv, aff in (data.get("maps") or {}).items()
        }
        ranges = {
            int(lv): WeightRange.from_pair(pair)
            for lv, pair in (data.get("weight_ranges") or {}).items()
        }
        mip = data.get("mip")
        return cls(
            sample_id=str(data["sample_id"]),
            texture_id=str(data["texture_id"]),
            coord=(coord[0], coord[1]),
            maps=maps,
            weight_ranges=ranges,
            mip=mip,
        )


@dataclass(frozen=True)
class FreeRect:
    """A candidate free rectangle the repair planner may write into."""

    free_id: str
    level: int
    rect: Rect

    def to_dict(self) -> dict[str, Any]:
        return {
            "free_id": self.free_id,
            "level": self.level,
            "rect": self.rect.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FreeRect":
        return cls(
            free_id=str(data.get("free_id", f"free-{data.get('level', 0)}-{data['rect']}")),
            level=int(data["level"]),
            rect=Rect.from_dict(data["rect"]),
        )


@dataclass(frozen=True)
class Owner:
    """Ownership record of one atlas cell."""

    texture_id: str
    tenant_id: str
    kind: str  # "rect" | "replica"

    def to_dict(self) -> dict[str, str]:
        return {"texture_id": self.texture_id, "tenant_id": self.tenant_id, "kind": self.kind}


class Layout:
    """A complete atlas layout snapshot with lookup helpers."""

    def __init__(
        self,
        levels: list[LevelSpec] | dict[int, LevelSpec],
        placements: list[Placement],
        samples: list[SampleSpec],
        free_rects: list[FreeRect] | None = None,
        replicas: list[ReplicaBand] | None = None,
        name: str = "scenario",
    ) -> None:
        if isinstance(levels, dict):
            self.levels: dict[int, LevelSpec] = dict(levels)
        else:
            self.levels = {lv.level: lv for lv in levels}
        self.placements = list(placements)
        self.samples = list(samples)
        self.free_rects = list(free_rects or [])
        self.replicas = list(replicas or [])
        self.name = name

    # -- lookups ----------------------------------------------------------

    def level(self, level: int) -> LevelSpec:
        if level not in self.levels:
            raise KeyError(f"atlas level {level!r} is not defined")
        return self.levels[level]

    def placement(self, texture_id: str, level: int) -> Placement | None:
        for p in self.placements:
            if p.texture_id == texture_id and p.level == level:
                return p
        return None

    def tenant_of(self, texture_id: str) -> str | None:
        for p in self.placements:
            if p.texture_id == texture_id:
                return p.tenant_id
        for r in self.replicas:
            if r.texture_id == texture_id:
                return r.tenant_id
        for s in self.samples:
            if s.texture_id == texture_id:
                # tenant is carried by placements; caller handles missing
                return None
        return None

    def finest_level(self) -> int:
        return min(self.levels)

    def ownership_grid(self) -> dict[int, dict[tuple[int, int], list[Owner]]]:
        """Build ``level -> cell -> owners`` from rects and replica bands."""
        grid: dict[int, dict[tuple[int, int], list[Owner]]] = {
            lv: {} for lv in self.levels
        }

        def add(level: int, rect: Rect, owner: Owner) -> None:
            if level not in grid:
                grid[level] = {}
            bucket = grid[level]
            for cell in rect.cells():
                bucket.setdefault(cell, []).append(owner)

        for p in self.placements:
            add(p.level, p.rect, Owner(p.texture_id, p.tenant_id, "rect"))
        for band in self.replicas:
            add(band.level, band.rect, Owner(band.texture_id, band.tenant_id, "replica"))
        return grid

    def input_issues(self) -> list[str]:
        """Static consistency checks (does not stop verification)."""
        issues: list[str] = []
        for p in self.placements:
            if p.level not in self.levels:
                issues.append(
                    f"placement {p.texture_id} has unknown level {p.level}"
                )
                continue
            spec = self.levels[p.level]
            r = p.rect
            if r.x < 0 or r.y < 0 or r.x1 > spec.width or r.y1 > spec.height:
                issues.append(
                    f"placement {p.texture_id} level {p.level} rect {r} outside "
                    f"atlas {spec.width}x{spec.height}"
                )
        texture_ids = {p.texture_id for p in self.placements}
        for s in self.samples:
            if s.texture_id not in texture_ids:
                issues.append(
                    f"sample {s.sample_id} references unknown texture "
                    f"{s.texture_id!r}"
                )
            for lv in s.participating_levels():
                if lv not in self.levels:
                    issues.append(
                        f"sample {s.sample_id} participates at unknown level {lv}"
                    )
                if lv not in s.maps:
                    issues.append(
                        f"sample {s.sample_id} has no affine map for level {lv}"
                    )
        for fr in self.free_rects:
            if fr.level not in self.levels:
                issues.append(f"free rect {fr.free_id} references unknown level {fr.level}")
                continue
            spec = self.levels[fr.level]
            r = fr.rect
            if r.x < 0 or r.y < 0 or r.x1 > spec.width or r.y1 > spec.height:
                issues.append(
                    f"free rect {fr.free_id} at level {fr.level} is outside atlas"
                )
        return issues

    # -- serialization ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "levels": [lv.to_dict() for lv in sorted(self.levels.values(), key=lambda x: x.level)],
            "edge_rules": _edge_rule_map(self.placements),
            "placements": [p.to_dict() for p in self.placements],
            "replicas": [b.to_dict() for b in self.replicas],
            "samples": [s.to_dict() for s in self.samples],
            "free_rects": [f.to_dict() for f in self.free_rects],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Layout":
        default_rules = data.get("edge_rules") or {}
        levels = [LevelSpec.from_dict(d) for d in data.get("levels", [])]
        placements = [
            Placement.from_dict(d, default_rules=default_rules)
            for d in data.get("placements", [])
        ]
        replicas = [ReplicaBand.from_dict(d) for d in data.get("replicas", [])]
        samples = [SampleSpec.from_dict(d) for d in data.get("samples", [])]
        free_rects = [FreeRect.from_dict(d) for d in data.get("free_rects", [])]
        return cls(
            levels=levels,
            placements=placements,
            samples=samples,
            free_rects=free_rects,
            replicas=replicas,
            name=str(data.get("name", "scenario")),
        )


def _edge_rule_map(placements: list[Placement]) -> dict[str, str]:
    """Collect per-texture edge rules when they are uniform across levels."""
    rules: dict[str, str] = {}
    for p in placements:
        prev = rules.get(p.texture_id)
        if prev is not None and prev != p.edge_rule:
            continue  # per-level overrides live on placements
        rules[p.texture_id] = p.edge_rule
    return rules


def load_layout(path: str | Path) -> Layout:
    """Load a scenario JSON file (rationals as ``"a/b"`` strings)."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return Layout.from_dict(data)


def dump_layout(layout: Layout, path: str | Path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(layout.to_dict(), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
