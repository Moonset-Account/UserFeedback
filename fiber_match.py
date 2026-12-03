"""Compare transmitted-light paper scans by their fibre-intersection patterns.

Answers the forensic question "could these two scans come from the same sheet?"
by registering the typed intersection points of one scan onto the other under
the scanner's symmetry group (page flip, quarter turns, integer translation),
with a coordinate tolerance, one-to-one, type preserving.

Only the Python 3.11 standard library is used.

Conventions
-----------
* Coordinates are integers.  Rectangles are axis-aligned and closed
  (inclusive edges), so boundary points count as inside.
* A point is *visible* in a scan when it lies in at least one scan window (or
  anywhere, if no window was supplied) and in no fold-occlusion rectangle.
  Points outside the windows and inside occlusions are neither registered nor
  used as evidence that their counterpart is missing.
* A *placement* is ``mirror? -> quarter turn -> integer translation``.  One
  placement is applied to every visible point of the first scan and matched
  one-to-one against visible points of the second scan with equal type.
* Coordinates are integral on both sides, so every translation that can put
  any pair within tolerance is ``(b - a) + offset`` for an integral offset
  inside the tolerance disk.  Enumerating those candidates is exhaustive.

Result policy
-------------
The highest achievable pair count is reported, together with every distinct
placement that attains it.  If two or more placements tie at the highest count
and meet the evidence threshold, the outcome is ambiguous and no single pairing
is preferred.  A unique winner is only a *certain* match when it also explains
every point visible in both scans; unmatched points projected outside the other
scan's windows or into its fold occlusions are excused.  A high-scoring local
agreement that leaves visible area unexplained is reported as a *partial*
match, never as certain.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass
from enum import Enum
from typing import Hashable, Iterable, Mapping, Sequence


# ---------------------------------------------------------------------------
# Input model
# ---------------------------------------------------------------------------

def _as_point(value: "Point | Sequence") -> "Point":
    if isinstance(value, Point):
        return value
    try:
        x, y, kind = value
    except (TypeError, ValueError) as exc:
        raise TypeError("a point must be Point(x, y, kind) or a 3-item sequence") from exc
    return Point(x, y, kind)


def _as_rect(value: "Rect | Sequence") -> "Rect":
    if isinstance(value, Rect):
        return value
    try:
        x_min, y_min, x_max, y_max = value
    except (TypeError, ValueError) as exc:
        raise TypeError("a rectangle must be Rect(x_min, y_min, x_max, y_max) or a 4-item sequence") from exc
    return Rect(x_min, y_min, x_max, y_max)


@dataclass(frozen=True)
class Point:
    """A typed fibre intersection at integer scan coordinates."""

    x: int
    y: int
    kind: Hashable

    def __post_init__(self) -> None:
        for name in ("x", "y"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"Point.{name} must be an int")
        hash(self.kind)  # raises TypeError for unhashable kinds

    @property
    def type(self) -> Hashable:
        """Alias for :attr:`kind`."""

        return self.kind


@dataclass(frozen=True)
class Rect:
    """Closed axis-aligned rectangle, inclusive on all four edges."""

    x_min: int
    y_min: int
    x_max: int
    y_max: int

    def __post_init__(self) -> None:
        for name in ("x_min", "y_min", "x_max", "y_max"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"Rect.{name} must be an int")
        if self.x_min > self.x_max or self.y_min > self.y_max:
            raise ValueError("rectangle minimum must not exceed maximum")

    def contains(self, x: float, y: float) -> bool:
        return self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max

    def expand(self, amount: int) -> "Rect":
        if amount < 0:
            raise ValueError("amount must be non-negative")
        return Rect(
            self.x_min - amount,
            self.y_min - amount,
            self.x_max + amount,
            self.y_max + amount,
        )

    @classmethod
    def from_xywh(cls, x: int, y: int, width: int, height: int) -> "Rect":
        if width < 0 or height < 0:
            raise ValueError("width and height must be non-negative")
        return cls(x, y, x + width, y + height)

    @property
    def width(self) -> int:
        return self.x_max - self.x_min

    @property
    def height(self) -> int:
        return self.y_max - self.y_min


@dataclass(frozen=True)
class Scan:
    """Points observed in one scan plus its scan windows and fold occlusions.

    ``points`` may hold :class:`Point` objects or ``(x, y, kind)`` sequences.
    ``windows`` / ``blocked`` may hold :class:`Rect` objects or
    ``(x_min, y_min, x_max, y_max)`` sequences.

    An empty ``windows`` sequence means the whole plane is visible.  A fold
    occlusion takes precedence over a window.
    """

    points: Sequence[Point] = ()
    windows: Sequence[Rect] = ()
    blocked: Sequence[Rect] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "points", tuple(_as_point(p) for p in self.points))
        object.__setattr__(self, "windows", tuple(_as_rect(r) for r in self.windows))
        object.__setattr__(self, "blocked", tuple(_as_rect(r) for r in self.blocked))

    def is_visible(self, x: float, y: float) -> bool:
        """Whether a coordinate is observable in this scan."""

        if any(rect.contains(x, y) for rect in self.blocked):
            return False
        if not self.windows:
            return True
        return any(rect.contains(x, y) for rect in self.windows)

    def visible_indices(self) -> tuple[int, ...]:
        """Original indices of the observable points of this scan."""

        return tuple(
            index
            for index, point in enumerate(self.points)
            if self.is_visible(point.x, point.y)
        )

    def visible_points(self) -> tuple[Point, ...]:
        return tuple(self.points[index] for index in self.visible_indices())


# ---------------------------------------------------------------------------
# Symmetry group
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Transform:
    """Mirror? then quarter turn, then integer translation.

    ``quarter_turns`` is normalised modulo 4 and turns counter-clockwise::

        mirror (if enabled): (x, y) -> (-x, y)
        turn 0: (x, y) -> ( x,  y)
        turn 1: (x, y) -> ( y, -x)
        turn 2: (x, y) -> (-x, -y)
        turn 3: (x, y) -> (-y,  x)

    then ``(x, y) -> (x + dx, y + dy)``.
    """

    mirrored: bool = False
    quarter_turns: int = 0
    dx: int = 0
    dy: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.mirrored, bool):
            raise TypeError("Transform.mirrored must be a bool")
        for name in ("quarter_turns", "dx", "dy"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"Transform.{name} must be an int")
        object.__setattr__(self, "quarter_turns", self.quarter_turns % 4)

    def linear(self, x: int, y: int) -> tuple[int, int]:
        if self.mirrored:
            x = -x
        turn = self.quarter_turns
        if turn == 0:
            return x, y
        if turn == 1:
            return y, -x
        if turn == 2:
            return -x, -y
        return -y, x

    def apply_xy(self, x: int, y: int) -> tuple[int, int]:
        lx, ly = self.linear(x, y)
        return lx + self.dx, ly + self.dy

    def apply(self, point: Point) -> tuple[int, int]:
        return self.apply_xy(point.x, point.y)

    def inverse_linear(self, x: int, y: int) -> tuple[int, int]:
        turn = self.quarter_turns
        if turn == 0:
            rx, ry = x, y
        elif turn == 1:
            rx, ry = -y, x
        elif turn == 2:
            rx, ry = -x, -y
        else:
            rx, ry = y, -x
        if self.mirrored:
            rx = -rx
        return rx, ry

    def inverse_xy(self, x: int, y: int) -> tuple[int, int]:
        rx, ry = self.inverse_linear(x - self.dx, y - self.dy)
        return rx, ry

    def inverse(self, point: Point) -> tuple[int, int]:
        return self.inverse_xy(point.x, point.y)

    def key(self) -> tuple[int, int, int, int]:
        return (int(self.mirrored), self.quarter_turns, self.dx, self.dy)


def orientations() -> Iterable[Transform]:
    """Yield the eight linear placements (identity translation)."""

    for mirrored in (False, True):
        for quarter_turns in range(4):
            yield Transform(mirrored=mirrored, quarter_turns=quarter_turns)


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MatchConfig:
    """Matching policy.

    Args:
        tolerance: maximum coordinate error (>= 0).
        metric: ``"euclidean"`` (default) or ``"chebyshev"`` (both coordinate
            differences at most ``tolerance``).
        evidence_threshold: minimum pair count for a placement to count as
            evidence.  Anything below yields ``NO_MATCH``.
        max_translation: optional bound ``max(|dx|, |dy|) <= max_translation``.
        translation_box: optional exact inclusive box for ``(dx, dy)``.
        require_global_consistency: when true (default) a unique high-scoring
            placement is only certain if it explains every point visible in
            both scans.  Default ``True``.
        max_unexplained: number of genuinely visible-but-unmatched points
            tolerated by the global check.  Default zero.
    """

    tolerance: float = 1.0
    metric: str = "euclidean"
    evidence_threshold: int = 3
    max_translation: int | None = None
    translation_box: Rect | None = None
    require_global_consistency: bool = True
    max_unexplained: int = 0

    def __post_init__(self) -> None:
        try:
            tolerance = float(self.tolerance)
        except (TypeError, ValueError) as exc:
            raise TypeError("tolerance must be a number") from exc
        if not math.isfinite(tolerance) or tolerance < 0:
            raise ValueError("tolerance must be finite and non-negative")
        object.__setattr__(self, "tolerance", tolerance)

        if self.metric not in ("euclidean", "chebyshev"):
            raise ValueError("metric must be 'euclidean' or 'chebyshev'")
        if not isinstance(self.evidence_threshold, int) or isinstance(
            self.evidence_threshold, bool
        ):
            raise TypeError("evidence_threshold must be an int")
        if self.evidence_threshold < 1:
            raise ValueError("evidence_threshold must be at least 1")
        if self.max_translation is not None and (
            not isinstance(self.max_translation, int)
            or isinstance(self.max_translation, bool)
            or self.max_translation < 0
        ):
            raise ValueError("max_translation must be a non-negative int or None")
        if isinstance(self.max_unexplained, bool) or not isinstance(
            self.max_unexplained, int
        ):
            raise TypeError("max_unexplained must be an int")
        if self.max_unexplained < 0:
            raise ValueError("max_unexplained must be non-negative")
        if self.translation_box is not None and not isinstance(
            self.translation_box, Rect
        ):
            raise TypeError("translation_box must be a Rect or None")


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


class MatchStatus(str, Enum):
    """Forensic outcome.

    ``CERTAIN``   one unique highest placement met the threshold and explained
                  every point visible in both scans.
    ``AMBIGUOUS`` two or more distinct highest placements met the threshold;
                  all are kept, none is preferred.
    ``PARTIAL``   one highest placement met the threshold but left genuinely
                  visible points unexplained (for example local patches agree
                  under incompatible transforms).
    ``NO_MATCH``  even the highest count was below the evidence threshold.
    """

    CERTAIN = "certain_match"
    AMBIGUOUS = "ambiguous_match"
    PARTIAL = "partial_match"
    NO_MATCH = "no_match"


@dataclass(frozen=True)
class PointPair:
    """One accepted, type-preserving correspondence.

    Indices refer to the original ``Scan.points`` sequences.
    """

    a_index: int
    b_index: int
    a: Point
    b: Point
    distance: float


@dataclass(frozen=True)
class Placement:
    """One transform and its maximum one-to-one registration."""

    transform: Transform
    count: int
    pairs: tuple[PointPair, ...]
    unexplained_a: tuple[int, ...] = ()
    unexplained_b: tuple[int, ...] = ()
    globally_consistent: bool = False

    @property
    def unexplained(self) -> tuple[int, ...]:
        """Original indices of visible points this placement leaves unexplained."""

        return self.unexplained_a + self.unexplained_b


@dataclass(frozen=True)
class MatchResult:
    """Highest registration count and every placement attaining it.

    Use ``result.best_count`` for the number, ``result.placements`` for the
    evidence-grade placements, and ``result.status`` for the verdict.
    ``result.best_pairings`` is only populated for a unique top placement and
    only when that placement is globally consistent, so callers cannot
    accidentally treat a local or ambiguous agreement as a page-level match.
    """

    best_count: int
    placements: tuple[Placement, ...]
    status: MatchStatus
    evidence_threshold: int

    @property
    def is_certain(self) -> bool:
        return self.status is MatchStatus.CERTAIN

    @property
    def is_ambiguous(self) -> bool:
        return self.status is MatchStatus.AMBIGUOUS

    @property
    def best_pairings(self) -> tuple[PointPair, ...] | None:
        """Pairings of the sole, globally consistent top placement."""

        if self.status is not MatchStatus.CERTAIN or len(self.placements) != 1:
            return None
        return self.placements[0].pairs


# ---------------------------------------------------------------------------
# Distance and candidate generation
# ---------------------------------------------------------------------------


def _within(dx: float, dy: float, tolerance: float, metric: str) -> bool:
    if metric == "euclidean":
        return dx * dx + dy * dy <= tolerance * tolerance
    return max(abs(dx), abs(dy)) <= tolerance


def _distance(dx: float, dy: float, metric: str) -> float:
    if metric == "euclidean":
        return math.sqrt(dx * dx + dy * dy)
    return float(max(abs(dx), abs(dy)))


def _offset_grid(tolerance: float, metric: str) -> tuple[tuple[int, int], ...]:
    """All integral offsets within tolerance of the origin."""

    limit = int(math.floor(tolerance))
    return tuple(
        (ox, oy)
        for ox in range(-limit, limit + 1)
        for oy in range(-limit, limit + 1)
        if _within(ox, oy, tolerance, metric)
    )


def _translation_allowed(dx: int, dy: int, config: MatchConfig) -> bool:
    if config.max_translation is not None and max(abs(dx), abs(dy)) > config.max_translation:
        return False
    if config.translation_box is not None and not config.translation_box.contains(dx, dy):
        return False
    return True


# ---------------------------------------------------------------------------
# Bipartite matching
# ---------------------------------------------------------------------------


def _hopcroft_karp(
    adjacency: Sequence[Sequence[int]], n_left: int, n_right: int
) -> tuple[list[int], list[int]]:
    """Maximum matching; unmatched vertices hold -1.  Deterministic."""

    left_match = [-1] * n_left
    right_match = [-1] * n_right
    level = [-1] * n_left

    def bfs() -> bool:
        queue = deque()
        for u in range(n_left):
            if left_match[u] == -1:
                level[u] = 0
                queue.append(u)
            else:
                level[u] = -1
        reachable_end = False
        while queue:
            u = queue.popleft()
            for v in adjacency[u]:
                other = right_match[v]
                if other == -1:
                    reachable_end = True
                elif level[other] == -1:
                    level[other] = level[u] + 1
                    queue.append(other)
        return reachable_end

    def dfs(u: int) -> bool:
        for v in adjacency[u]:
            other = right_match[v]
            if other == -1 or (level[other] == level[u] + 1 and dfs(other)):
                left_match[u] = v
                right_match[v] = u
                return True
        level[u] = -1
        return False

    while bfs():
        for u in range(n_left):
            if left_match[u] == -1 and dfs(u):
                pass
    return left_match, right_match


# ---------------------------------------------------------------------------
# Search internals
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Observed:
    point: Point
    original_index: int


def _observed(scan: Scan) -> tuple[_Observed, ...]:
    return tuple(
        _Observed(scan.points[index], index) for index in scan.visible_indices()
    )


def _build_adjacency(
    oriented: Sequence[tuple[int, int, Hashable]],
    b_points: Sequence[Point],
    b_lookup: Mapping[tuple[int, int, Hashable], Sequence[int]],
    dx: int,
    dy: int,
    offsets: Sequence[tuple[int, int]],
) -> tuple[list[list[int]], dict, dict]:
    adjacency: list[list[int]] = []
    active_a: dict[Hashable, int] = defaultdict(int)
    active_b: dict[Hashable, int] = defaultdict(int)
    seen_b: set[int] = set()

    for ax, ay, kind in oriented:
        tx, ty = ax + dx, ay + dy
        neighbours: list[int] = []
        for ox, oy in offsets:
            found = b_lookup.get((tx + ox, ty + oy, kind))
            if found:
                neighbours.extend(found)
        neighbours.sort()
        adjacency.append(neighbours)
        if neighbours:
            active_a[kind] += 1
            for index in neighbours:
                if index not in seen_b:
                    seen_b.add(index)
                    active_b[b_points[index].kind] += 1
    return adjacency, active_a, active_b


def _type_upper_bound(active_a: Mapping, active_b: Mapping) -> int:
    return sum(
        min(count, active_b.get(kind, 0)) for kind, count in active_a.items()
    )


def _consistency(
    transform: Transform,
    observed_a: Sequence[_Observed],
    observed_b: Sequence[_Observed],
    scan_b: Scan,
    scan_a: Scan,
    left_match: Sequence[int],
    right_match: Sequence[int],
    config: MatchConfig,
) -> tuple[tuple[int, ...], tuple[int, ...], bool]:
    """Check whether the placement explains every point visible in both scans."""

    matched_a = {index for index, value in enumerate(left_match) if value != -1}
    matched_b = {index for index, value in enumerate(right_match) if value != -1}

    unexplained_a: list[int] = []
    for index, item in enumerate(observed_a):
        if index in matched_a:
            continue
        wx, wy = transform.apply(item.point)
        if scan_b.is_visible(wx, wy):
            unexplained_a.append(item.original_index)

    unexplained_b: list[int] = []
    for index, item in enumerate(observed_b):
        if index in matched_b:
            continue
        wx, wy = transform.inverse(item.point)
        if scan_a.is_visible(wx, wy):
            unexplained_b.append(item.original_index)

    consistent = (
        len(unexplained_a) + len(unexplained_b) <= config.max_unexplained
    )
    return tuple(unexplained_a), tuple(unexplained_b), consistent


class _Collector:
    """Keep every placement that ties for the highest count.

    Ambiguity is about *different evidence*, and two kinds of difference are
    distinguished:

    * A different linear orientation (mirror / quarter turn) is always a
      different placement, even when it happens to yield the same pairs -- a
      flipped page and an unflipped page are different physical hypotheses and
      both must be reported.
    * Translations within the tolerance that yield the *same* set of
      correspondences carry identical evidence; they are merged, keeping the
      translation with the smallest total residual error.  Which integer
      translation is "the" one is not identifiable more finely than the
      stated tolerance.
    """

    def __init__(self) -> None:
        self.best = 0
        self._entries: dict[tuple, Placement] = {}

    @staticmethod
    def _signature(placement: Placement) -> tuple:
        transform = placement.transform
        pairs = frozenset((p.a_index, p.b_index) for p in placement.pairs)
        return (transform.mirrored, transform.quarter_turns, pairs)

    def offer(self, placement: Placement) -> None:
        if placement.count < self.best:
            return
        signature = self._signature(placement)
        if placement.count > self.best:
            self.best = placement.count
            self._entries = {signature: placement}
            return
        incumbent = self._entries.get(signature)
        if incumbent is None:
            self._entries[signature] = placement
            return
        if self._rank(placement) < self._rank(incumbent):
            self._entries[signature] = placement

    @staticmethod
    def _rank(placement: Placement) -> tuple:
        return (
            round(sum(pair.distance for pair in placement.pairs), 9),
            placement.transform.key(),
        )

    def ordered(self) -> tuple[Placement, ...]:
        return tuple(
            sorted(self._entries.values(), key=lambda p: p.transform.key())
        )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def compare_scans(
    scan_a: Scan | Sequence,
    scan_b: Scan | Sequence,
    config: MatchConfig | None = None,
) -> MatchResult:
    """Register ``scan_a`` onto ``scan_b`` under the scanner symmetry group.

    ``scan_a``/``scan_b`` may be :class:`Scan` objects or plain sequences of
    points (``Scan`` is constructed from them).  The same transform is applied
    to every visible point of ``scan_a``; matching is one-to-one, type
    preserving, and within ``config.tolerance``.

    Returns the highest pair count, every distinct placement attaining it,
    the status, and (only for a unique, globally consistent winner) the
    pairings.  Mirrored and quarter-turned placements are all searched, as are
    all integer translations admitted by the configured bounds.

    The search is exhaustive for the stated model.  Complexity is roughly
    ``O(8 * nA * nB * |offsets|)`` for candidate generation plus a maximum
    matching per candidate; keep tolerance and point counts moderate.

    Ambiguity is decided only among the highest count.  When the unique winner
    is not globally consistent the status is ``PARTIAL``: local windows may
    each fit while no one transform explains the whole sheet, and that must not
    be reported as a certain match.
    """

    if config is None:
        config = MatchConfig()
    scan_a = scan_a if isinstance(scan_a, Scan) else Scan(scan_a)
    scan_b = scan_b if isinstance(scan_b, Scan) else Scan(scan_b)

    observed_a = _observed(scan_a)
    observed_b = _observed(scan_b)
    if not observed_a or not observed_b:
        return MatchResult(0, (), MatchStatus.NO_MATCH, config.evidence_threshold)

    b_points = tuple(item.point for item in observed_b)
    b_lookup: dict[tuple[int, int, Hashable], list[int]] = defaultdict(list)
    for index, item in enumerate(observed_b):
        b_lookup[(item.point.x, item.point.y, item.point.kind)].append(index)
    frozen_lookup = {key: tuple(value) for key, value in b_lookup.items()}

    offsets = _offset_grid(config.tolerance, config.metric)
    collector = _Collector()
    threshold = config.evidence_threshold

    for orientation in orientations():
        oriented = tuple(
            (*orientation.linear(item.point.x, item.point.y), item.point.kind)
            for item in observed_a
        )

        votes: dict[tuple[int, int], int] = {}
        for ax, ay, a_kind in oriented:
            for bx, by, b_kind in (
                (point.x, point.y, point.kind) for point in b_points
            ):
                if a_kind != b_kind:
                    continue
                base_x, base_y = bx - ax, by - ay
                for ox, oy in offsets:
                    tx, ty = base_x + ox, base_y + oy
                    if _translation_allowed(tx, ty, config):
                        votes[(tx, ty)] = votes.get((tx, ty), 0) + 1

        if not votes:
            continue

        candidates = sorted(votes.items(), key=lambda item: (-item[1], item[0]))

        for (tx, ty), vote_count in candidates:
            # The number of pairwise-compatible edges bounds any matching, so
            # once votes fall to the incumbent count no later candidate can win.
            if vote_count < collector.best:
                break

            adjacency, active_a, active_b = _build_adjacency(
                oriented, b_points, frozen_lookup, tx, ty, offsets
            )
            if _type_upper_bound(active_a, active_b) < collector.best:
                continue

            left_match, right_match = _hopcroft_karp(
                adjacency, len(oriented), len(b_points)
            )
            count = sum(1 for value in left_match if value != -1)
            if count < collector.best:
                continue

            transform = Transform(
                mirrored=orientation.mirrored,
                quarter_turns=orientation.quarter_turns,
                dx=tx,
                dy=ty,
            )
            pairs = tuple(
                PointPair(
                    a_index=observed_a[left].original_index,
                    b_index=observed_b[right].original_index,
                    a=observed_a[left].point,
                    b=b_points[right],
                    distance=_distance(
                        b_points[right].x - transform.apply(observed_a[left].point)[0],
                        b_points[right].y - transform.apply(observed_a[left].point)[1],
                        config.metric,
                    ),
                )
                for left, right in enumerate(left_match)
                if right != -1
            )

            unexplained_a, unexplained_b, consistent = _consistency(
                transform,
                observed_a,
                observed_b,
                scan_b,
                scan_a,
                left_match,
                right_match,
                config,
            )
            collector.offer(
                Placement(
                    transform=transform,
                    count=count,
                    pairs=pairs,
                    unexplained_a=unexplained_a,
                    unexplained_b=unexplained_b,
                    globally_consistent=consistent,
                )
            )

    best = collector.best
    placements = collector.ordered()

    if best < threshold:
        status = MatchStatus.NO_MATCH
    elif len(placements) > 1:
        status = MatchStatus.AMBIGUOUS
    elif not config.require_global_consistency or placements[0].globally_consistent:
        status = MatchStatus.CERTAIN
    else:
        status = MatchStatus.PARTIAL

    return MatchResult(best, placements, status, threshold)


def compare(
    points_a: Sequence,
    points_b: Sequence,
    *,
    windows_a: Sequence = (),
    blocked_a: Sequence = (),
    windows_b: Sequence = (),
    blocked_b: Sequence = (),
    config: MatchConfig | None = None,
) -> MatchResult:
    """Convenience wrapper around :func:`compare_scans` with raw inputs."""

    return compare_scans(
        Scan(points_a, windows_a, blocked_a),
        Scan(points_b, windows_b, blocked_b),
        config,
    )


__all__ = [
    "Point",
    "Rect",
    "Scan",
    "Transform",
    "MatchConfig",
    "MatchStatus",
    "PointPair",
    "Placement",
    "MatchResult",
    "compare",
    "compare_scans",
    "orientations",
]
