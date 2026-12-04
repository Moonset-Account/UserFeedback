"""Domain data model for the vector boundary publishing library.

The vocabulary follows the task statement (Chinese original):

* ``outer``    -- the closed integer-coordinate ring that is simplified and
                   published as the outer fence (发布的围栏);
* ``holes``    -- 禁入区内洞: closed inner rings of the forbidden zone that
                   must stay holes in the published map;
* ``passages`` -- 必须保留的公共通道: public corridor polylines whose two
                   ends must stay connected through public vector space;
* ``observations`` -- 有权公开的观测点: points that must never be swallowed
                   by the published solid fence;
* ``max_vertices`` -- 顶点预算: maximum number of vertices of the output
                   outer ring.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

Point = tuple[int, int]
Ring = tuple[Point, ...]


@dataclass(frozen=True)
class Passage:
    """A mandatory public passage.

    ``points`` is the surveyed corridor centre-line as an ordered integer
    polyline; ``points[0]`` and ``points[-1]`` are the two ends whose
    connectivity must be preserved.
    """

    points: tuple[Point, ...]
    name: str = "passage"

    def __init__(self, points: Sequence[Point], name: str = "passage"):
        pts = tuple((int(x), int(y)) for x, y in points)
        if len(pts) < 2:
            raise ValueError("a passage needs at least two points")
        if len(set(pts)) < 2:
            raise ValueError("a passage needs two distinct endpoints")
        object.__setattr__(self, "points", pts)
        object.__setattr__(self, "name", str(name))

    @property
    def start(self) -> Point:
        return self.points[0]

    @property
    def end(self) -> Point:
        return self.points[-1]


@dataclass(frozen=True)
class PassageReport:
    """Result of checking one passage against a candidate output ring."""

    name: str
    connected: bool
    segments_total: int
    segments_public: int
    crossed_by_fence: tuple[int, ...] = field(default_factory=tuple)
    covered_segments: tuple[int, ...] = field(default_factory=tuple)
    endpoint_in_solid: bool = False
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.connected and not self.crossed_by_fence and not self.covered_segments


@dataclass(frozen=True)
class Candidate:
    """One enumerated simplification candidate."""

    indices: tuple[int, ...]          # retained original outer indices, increasing
    ring: Ring                        # output outer ring points
    extra_area2: int                  # abs area2(output) - abs area2(original)
    legal: bool
    rejection_reasons: tuple[str, ...] = field(default_factory=tuple)
    passage_reports: tuple[PassageReport, ...] = field(default_factory=tuple)

    @property
    def vertex_count(self) -> int:
        return len(self.indices)


@dataclass(frozen=True)
class PublishResult:
    """The unique published version chosen by the exhaustive search."""

    outer: Ring
    outer_indices: tuple[int, ...]
    holes: tuple[Ring, ...]
    passages: tuple[Passage, ...]
    observations: tuple[Point, ...]
    max_vertices: int
    original_outer: Ring
    extra_area2: int
    extra_area: "object"             # fractions.Fraction (area units)
    candidates_evaluated: int
    legal_candidates: tuple[Candidate, ...]
    rejected_counts: dict[str, int]
    passage_reports: tuple[PassageReport, ...]
    tie_break_key: tuple[int, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def extra_area_float(self) -> float:
        return float(self.extra_area)

    def chosen_candidate(self) -> Candidate:
        for c in self.legal_candidates:
            if c.indices == self.outer_indices:
                return c
        raise KeyError(self.outer_indices)

    def summary(self) -> str:
        lines = [
            "Vector boundary publication result",
            f"  outer vertices      : {len(self.outer)} (budget {self.max_vertices})",
            f"  retained indices    : {list(self.outer_indices)}",
            f"  extra covered area  : {self.extra_area} (doubled-area units {self.extra_area2})",
            f"  holes retained      : {len(self.holes)}",
            f"  passages preserved  : {sum(p.ok for p in self.passage_reports)}/{len(self.passage_reports)}",
            f"  candidates evaluated: {self.candidates_evaluated}",
            f"  legal candidates    : {len(self.legal_candidates)}",
        ]
        if self.rejected_counts:
            lines.append("  rejection counts    : " + ", ".join(
                f"{k}={v}" for k, v in sorted(self.rejected_counts.items())))
        return "\n".join(lines)
