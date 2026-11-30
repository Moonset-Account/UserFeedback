"""Exact integer solver for the two-pulse evidence locator.

Model recap
-----------
Two pulses A and B are each explained by one candidate position and one integer
emission instant.  Every sensor ``k`` has a single unknown integer *fixed
acquisition offset* ``o_k`` that is identical for both sounds and bounded by
the sensor's declared range.  A pulse heard by sensor ``k`` along path ``q``
must satisfy the inclusive integer window::

    lo <= e + duration[position][q][k] + o_k <= hi

For a fixed position/path assignment the unknowns are ``x = e_A``, ``y = e_B``
and the per-sensor offsets.  Eliminating the offset of one sensor leaves::

    x in [p - hi, q - lo]          (A side alone, p/q = window - duration)
    y in [r - hi, s - lo]          (B side alone)
    x - y in [p - s, q - r]        (eliminating the shared offset o)

i.e. an axis-aligned box on ``(x, y)`` plus a strip on ``d = x - y``.
Intersecting such regions keeps the same shape.  Because intervals in one
dimension have Helly number two, the region is feasible exactly when the three
pairwise intersections are non-empty, so feasibility is a constant-time integer
test and a witness is recovered in one pass.  Path choice is per sensor and
per pulse; it is explored by a pruned backtracking search over sensors.

Everything is exact integer arithmetic: no floating point enters the solver.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .model import Problem, Pulse, Sensor

Status = str

CERTAIN: Status = "certain"
POSSIBLE: Status = "possible"
ELIMINATED: Status = "eliminated"
CONTRADICTORY: Status = "contradictory"

#: Internal region: box [xlo, xhi] x [ylo, yhi] and strip [dlo, dhi] on x - y.
#: ``None`` means an absent lower (or upper) bound.
Region = Tuple[
    Optional[int], Optional[int], Optional[int], Optional[int],
    Optional[int], Optional[int],
]

_UNBOUNDED: Region = (None, None, None, None, None, None)


# ---------------------------------------------------------------------------
# Interval helpers
# ---------------------------------------------------------------------------


def _max_lo(a: Optional[int], b: Optional[int]) -> Optional[int]:
    if a is None:
        return b
    if b is None:
        return a
    return a if a >= b else b


def _min_hi(a: Optional[int], b: Optional[int]) -> Optional[int]:
    if a is None:
        return b
    if b is None:
        return a
    return a if a <= b else b


def _clamp(pref: int, lo: Optional[int], hi: Optional[int]) -> int:
    value = pref
    if lo is not None and value < lo:
        value = lo
    if hi is not None and value > hi:
        value = hi
    return value


def _region_intersect(r1: Region, r2: Region) -> Optional[Region]:
    """Intersect two box+strip regions; ``None`` when a bound reverses."""
    xlo = _max_lo(r1[0], r2[0])
    xhi = _min_hi(r1[1], r2[1])
    ylo = _max_lo(r1[2], r2[2])
    yhi = _min_hi(r1[3], r2[3])
    dlo = _max_lo(r1[4], r2[4])
    dhi = _min_hi(r1[5], r2[5])
    if xlo is not None and xhi is not None and xlo > xhi:
        return None
    if ylo is not None and yhi is not None and ylo > yhi:
        return None
    if dlo is not None and dhi is not None and dlo > dhi:
        return None
    return (xlo, xhi, ylo, yhi, dlo, dhi)


def _region_nonempty(region: Region) -> bool:
    """True when the box/strip region contains at least one integer point."""
    xlo, xhi, ylo, yhi, dlo, dhi = region
    if xlo is not None and xhi is not None and xlo > xhi:
        return False
    if ylo is not None and yhi is not None and ylo > yhi:
        return False
    if dlo is not None and dhi is not None and dlo > dhi:
        return False
    # Achievable differences x - y over the integer box.
    diff_lo = None if (xlo is None or yhi is None) else xlo - yhi
    diff_hi = None if (xhi is None or ylo is None) else xhi - ylo
    lo = _max_lo(dlo, diff_lo)
    hi = _min_hi(dhi, diff_hi)
    return not (lo is not None and hi is not None and lo > hi)


def _select_point(region: Region) -> Tuple[int, int]:
    """Return an integer ``(x, y)`` inside the region (assumed non-empty)."""
    xlo, xhi, ylo, yhi, dlo, dhi = region
    diff_lo = None if (xlo is None or yhi is None) else xlo - yhi
    diff_hi = None if (xhi is None or ylo is None) else xhi - ylo
    d = _clamp(0, _max_lo(dlo, diff_lo), _min_hi(dhi, diff_hi))
    # With d = x - y fixed, x must lie in the x box and satisfy y = x - d in
    # the y box, i.e. x in [ylo + d, yhi + d].
    x_lo = _max_lo(xlo, None if ylo is None else ylo + d)
    x_hi = _min_hi(xhi, None if yhi is None else yhi + d)
    x = _clamp(0, x_lo, x_hi)
    return x, x - d


# ---------------------------------------------------------------------------
# Per-sensor constraint construction
# ---------------------------------------------------------------------------


def _side_terms(
    problem: Problem, pulse: Pulse, position: str, path: str, sensor: str
) -> Optional[Tuple[int, int]]:
    """``(p, q)`` with ``p <= e + o <= q`` for this pulse, or ``None`` if dropped."""
    window = pulse.windows.get(sensor)
    if window is None:
        return None
    duration = problem.durations[position][path][sensor]
    return (window[0] - duration, window[1] - duration)


def _sensor_region(
    a_terms: Optional[Tuple[int, int]],
    b_terms: Optional[Tuple[int, int]],
    offset_lo: Optional[int],
    offset_hi: Optional[int],
) -> Region:
    """Box+strip region from one sensor under one path assignment."""
    if a_terms is None and b_terms is None:
        return _UNBOUNDED

    def lower(value: int) -> Optional[int]:
        return None if offset_hi is None else value - offset_hi

    def upper(value: int) -> Optional[int]:
        return None if offset_lo is None else value - offset_lo

    xlo = xhi = ylo = yhi = None
    dlo = dhi = None
    if a_terms is not None:
        p, q = a_terms
        xlo, xhi = lower(p), upper(q)
    if b_terms is not None:
        r, s = b_terms
        ylo, yhi = lower(r), upper(s)
    if a_terms is not None and b_terms is not None:
        p, q = a_terms
        r, s = b_terms
        dlo, dhi = p - s, q - r
    return (xlo, xhi, ylo, yhi, dlo, dhi)


def _offset_interval(
    offset_lo: Optional[int],
    offset_hi: Optional[int],
    x: int,
    y: int,
    a_terms: Optional[Tuple[int, int]],
    b_terms: Optional[Tuple[int, int]],
) -> Optional[int]:
    """Pick one integer offset consistent with the fixed ``x``/``y`` and terms."""
    lo = offset_lo
    hi = offset_hi
    if a_terms is not None:
        p, q = a_terms
        lo = _max_lo(lo, p - x)
        hi = _min_hi(hi, q - x)
    if b_terms is not None:
        r, s = b_terms
        lo = _max_lo(lo, r - y)
        hi = _min_hi(hi, s - y)
    if lo is not None and hi is not None and lo > hi:
        return None
    return _clamp(0, lo, hi)


# ---------------------------------------------------------------------------
# Public explanation object + independent auditor
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Explanation:
    """A concrete, independently re-checkable channel explanation.

    ``positions``   side ("A"/"B") -> candidate position
    ``emission``    side -> shared integer emission instant of that pulse
    ``offsets``     sensor -> the one fixed acquisition offset shared by both
    ``paths``       side -> sensor -> path name (``direct`` / ``reflection``)
    ``missing``     side -> name of the dropped channel, or ``None``
    """

    positions: Mapping[str, str]
    emission: Mapping[str, int]
    offsets: Mapping[str, int]
    paths: Mapping[str, Mapping[str, str]]
    missing: Mapping[str, Optional[str]]

    def as_dict(self) -> Dict[str, object]:
        return {
            "positions": dict(self.positions),
            "emission": dict(sorted(self.emission.items())),
            "offsets": dict(sorted(self.offsets.items())),
            "paths": {s: dict(sorted(m.items())) for s, m in self.paths.items()},
            "missing": dict(self.missing),
        }


def verify_explanation(problem: Problem, explanation: Explanation) -> None:
    """Raise ``ValueError`` unless the explanation satisfies every constraint.

    Every arrival is recomputed from raw durations, the shared offsets and the
    emission instants; nothing is taken on trust from the search.
    """
    if set(explanation.offsets) != set(problem.sensor_names):
        raise ValueError("explanation must give exactly one offset per sensor")
    by_name = {s.name: s for s in problem.sensors}
    for sensor, offset in explanation.offsets.items():
        if not isinstance(offset, int) or isinstance(offset, bool):
            raise ValueError(f"offset for {sensor!r} must be an int")
        if not by_name[sensor].admits(offset):
            raise ValueError(
                f"offset {offset} for {sensor!r} outside {by_name[sensor].offset_range}"
            )
    # ``offsets`` is keyed only by sensor, so a single value is automatically
    # shared by both pulses: the dict cannot express two different offsets for
    # the same sensor.  This is the shared-offset rule made structural.

    for side, index in (("A", 0), ("B", 1)):
        if side not in explanation.positions:
            continue
        pulse = problem.pulses[index]
        position = explanation.positions[side]
        if position not in problem.position_names:
            raise ValueError(f"side {side}: unknown position {position!r}")
        if side not in explanation.emission:
            raise ValueError(f"side {side}: missing emission instant")
        emission = explanation.emission[side]

        heard = set(pulse.windows)
        paths = explanation.paths[side]
        if set(paths) != heard:
            raise ValueError(
                f"side {side}: paths {sorted(paths)} must cover exactly the "
                f"heard sensors {sorted(heard)}"
            )
        if explanation.missing.get(side) != pulse.missing_sensor:
            raise ValueError(f"side {side}: missing-sensor declaration mismatch")

        for sensor in heard:
            path = paths[sensor]
            if path not in problem.paths_for(position):
                raise ValueError(f"side {side}: path {path!r} invalid at {position!r}")
            arrival = (
                emission
                + problem.durations[position][path][sensor]
                + explanation.offsets[sensor]
            )
            lo, hi = pulse.windows[sensor]
            if not lo <= arrival <= hi:
                raise ValueError(
                    f"side {side}/{sensor}: arrival {arrival} outside [{lo}, {hi}]"
                )


def _explanation_ok(problem: Problem, explanation: Explanation) -> bool:
    try:
        verify_explanation(problem, explanation)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def _find_witness(
    problem: Problem,
    position_a: str,
    position_b: Optional[str] = None,
) -> Optional[Explanation]:
    """Find one explanation of pulse A, and of pulse B when ``position_b`` is set.

    With ``position_b is None`` only pulse A is localised; the returned
    explanation carries no ``"B"`` entries.  The search first tries to keep
    every offset at its most natural value (0 when admissible) so witnesses are
    stable, then falls back to the full declared ranges.
    """
    witness = _search_witness(
        problem, position_a, position_b, prefer_zero_offsets=True
    )
    if witness is not None:
        return witness
    return _search_witness(
        problem, position_a, position_b, prefer_zero_offsets=False
    )


def _effective_range(
    sensor: Sensor, prefer_zero_offsets: bool
) -> Tuple[Optional[int], Optional[int]]:
    """Offset range used during the witness search."""
    lo, hi = sensor.offset_lo, sensor.offset_hi
    if prefer_zero_offsets and sensor.admits(0):
        return (0, 0)
    return (lo, hi)


def _search_witness(
    problem: Problem,
    position_a: str,
    position_b: Optional[str],
    prefer_zero_offsets: bool,
) -> Optional[Explanation]:
    pulse_a = problem.pulses[0]
    pulse_b = problem.pulses[1] if position_b is not None else None
    sensors = problem.sensors
    paths_a = problem.paths_for(position_a)
    paths_b = problem.paths_for(position_b) if position_b is not None else ()
    ranges = {s.name: _effective_range(s, prefer_zero_offsets) for s in sensors}

    chosen_a: Dict[str, str] = {}
    chosen_b: Dict[str, str] = {}

    def recurse(index: int, region: Region) -> Optional[Region]:
        if not _region_nonempty(region):
            return None
        if index == len(sensors):
            return region
        sensor = sensors[index]
        off_lo, off_hi = ranges[sensor.name]
        options_a: Sequence[Optional[str]] = (
            paths_a if sensor.name in pulse_a.windows else (None,)
        )
        options_b: Sequence[Optional[str]]
        if pulse_b is not None and sensor.name in pulse_b.windows:
            options_b = paths_b
        else:
            options_b = (None,)

        for pa in options_a:
            a_terms = (
                _side_terms(problem, pulse_a, position_a, pa, sensor.name)
                if pa is not None else None
            )
            for pb in options_b:
                b_terms = (
                    _side_terms(problem, pulse_b, position_b, pb, sensor.name)
                    if (pulse_b is not None and position_b is not None
                        and pb is not None) else None
                )
                merged = _region_intersect(
                    region, _sensor_region(a_terms, b_terms, off_lo, off_hi)
                )
                if merged is None:
                    continue
                _set_or_pop(chosen_a, sensor.name, pa)
                _set_or_pop(chosen_b, sensor.name, pb)
                found = recurse(index + 1, merged)
                if found is not None:
                    return found
                _set_or_pop(chosen_a, sensor.name, None)
                _set_or_pop(chosen_b, sensor.name, None)
        return None

    region = recurse(0, _UNBOUNDED)
    if region is None:
        return None
    x, y = _select_point(region)

    offsets: Dict[str, int] = {}
    for sensor in sensors:
        off_lo, off_hi = ranges[sensor.name]
        a_path = chosen_a.get(sensor.name)
        b_path = chosen_b.get(sensor.name)
        a_terms = (
            _side_terms(problem, pulse_a, position_a, a_path, sensor.name)
            if a_path is not None else None
        )
        b_terms = (
            _side_terms(problem, pulse_b, position_b, b_path, sensor.name)
            if (pulse_b is not None and position_b is not None
                and b_path is not None) else None
        )
        offset = _offset_interval(off_lo, off_hi, x, y, a_terms, b_terms)
        if offset is None:
            return None
        offsets[sensor.name] = offset

    emission: Dict[str, int] = {"A": x}
    paths: Dict[str, Dict[str, str]] = {"A": dict(chosen_a)}
    missing: Dict[str, Optional[str]] = {"A": pulse_a.missing_sensor}
    positions: Dict[str, str] = {"A": position_a}
    if pulse_b is not None and position_b is not None:
        emission["B"] = y
        paths["B"] = dict(chosen_b)
        missing["B"] = pulse_b.missing_sensor
        positions["B"] = position_b

    explanation = Explanation(
        positions=positions,
        emission=emission,
        offsets=offsets,
        paths=paths,
        missing=missing,
    )
    return explanation if _explanation_ok(problem, explanation) else None


def _set_or_pop(table: Dict[str, str], key: str, value: Optional[str]) -> None:
    if value is None:
        table.pop(key, None)
    else:
        table[key] = value


# ---------------------------------------------------------------------------
# Verdicts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PairVerdict:
    """Feasibility of one ordered pair of candidate positions."""

    position_a: str
    position_b: str
    feasible: bool
    same_origin: bool
    explanation: Optional[Explanation]

    def as_dict(self) -> Dict[str, object]:
        return {
            "positions": [self.position_a, self.position_b],
            "same_origin": self.same_origin,
            "feasible": self.feasible,
            "explanation": self.explanation.as_dict() if self.explanation else None,
        }


@dataclass(frozen=True)
class Analysis:
    """Full same-origin analysis of a two-pulse record."""

    status: Status
    reason: str
    same_origin_positions: Tuple[str, ...]
    pairs: Tuple[PairVerdict, ...]
    alone_positions: Mapping[str, Tuple[str, ...]]
    alone_explanations: Mapping[str, Mapping[str, Explanation]]
    only_when_joint: bool
    common_regions: Tuple[str, ...]

    @property
    def possible_pairs(self) -> Tuple[PairVerdict, ...]:
        return tuple(p for p in self.pairs if p.feasible)

    def as_dict(self) -> Dict[str, object]:
        return {
            "same_origin": self.status,
            "reason": self.reason,
            "same_origin_positions": list(self.same_origin_positions),
            "alone_positions": {k: list(v) for k, v in self.alone_positions.items()},
            "only_when_joint": self.only_when_joint,
            "common_regions": list(self.common_regions),
            "feasible_pairs": [p.as_dict() for p in self.possible_pairs],
        }


def analyse(problem: Problem) -> Analysis:
    """Evaluate every ordered position pair and classify same-origin status.

    ``contradictory``  no ordered pair explains both pulses;
    ``certain``        every admissible explanation co-locates the two pulses
                       (no cross-position pair is feasible);
    ``eliminated``     no shared position works, yet a cross-position pair does;
    ``possible``       both a shared position and a cross-position pair work.
    """
    positions = problem.position_names
    pulse_a, pulse_b = problem.pulses

    # Per-pulse localisation first: it both feeds the report and lets us say
    # *why* the joint record is contradictory when it is.
    alone_positions: Dict[str, Tuple[str, ...]] = {}
    alone_explanations: Dict[str, Dict[str, Explanation]] = {}
    for side, pulse in (("A", pulse_a), ("B", pulse_b)):
        found: Dict[str, Explanation] = {}
        for pos in positions:
            witness = _find_witness_alone(problem, pulse, pos, side)
            if witness is not None:
                found[pos] = witness
        alone_positions[side] = tuple(found)
        alone_explanations[side] = found

    pairs: List[PairVerdict] = []
    feasible: Dict[Tuple[str, str], Explanation] = {}
    for pos_a in positions:
        for pos_b in positions:
            witness = _find_witness(problem, pos_a, pos_b)
            if witness is not None:
                feasible[(pos_a, pos_b)] = witness
            pairs.append(
                PairVerdict(
                    position_a=pos_a,
                    position_b=pos_b,
                    feasible=witness is not None,
                    same_origin=(pos_a == pos_b),
                    explanation=witness,
                )
            )

    same_positions = tuple(p for p in positions if (p, p) in feasible)
    cross_exists = any(pa != pb for (pa, pb) in feasible)

    if not feasible:
        status = CONTRADICTORY
        reason = _contradiction_reason(alone_positions)
    elif not cross_exists:
        status = CERTAIN
        reason = (
            "every admissible explanation co-locates the two pulses; shared "
            f"positions: {list(same_positions)}"
        )
    elif not same_positions:
        status = ELIMINATED
        reason = (
            "no single position explains both pulses, although cross-position "
            "explanations exist; a shared origin is ruled out"
        )
    else:
        status = POSSIBLE
        reason = (
            "a shared origin and cross-position explanations are both admissible"
        )

    region_of = {p.name: p.region for p in problem.positions}
    common_regions = _common_regions(
        (alone_positions["A"], alone_positions["B"]), region_of
    )
    # The signature scenario: each pulse alone localises into a shared region,
    # yet jointly the two cannot originate from one position.
    only_when_joint = status == ELIMINATED and bool(common_regions)

    return Analysis(
        status=status,
        reason=reason,
        same_origin_positions=same_positions,
        pairs=tuple(pairs),
        alone_positions=alone_positions,
        alone_explanations=alone_explanations,
        only_when_joint=only_when_joint,
        common_regions=common_regions,
    )


def _contradiction_reason(
    alone_positions: Mapping[str, Tuple[str, ...]]
) -> str:
    """Explain which pulse is itself uncompromisable, when that is the cause."""
    unexplained = [
        side
        for side in ("A", "B")
        if not alone_positions.get(side)
    ]
    if unexplained:
        return (
            f"pulse(s) {unexplained} cannot be explained at any candidate "
            "position, so the record is self-contradictory before any "
            "same-origin question arises"
        )
    return (
        "each pulse is explainable alone, but no ordered position pair explains "
        "them together under one shared offset per sensor; the record is "
        "self-contradictory"
    )


def _find_witness_alone(
    problem: Problem, pulse: Pulse, position: str, side: str
) -> Optional[Explanation]:
    """Explain a single pulse at ``position``; offsets free within their ranges."""
    for prefer_zero in (True, False):
        witness = _search_witness_alone(
            problem, pulse, position, side, prefer_zero
        )
        if witness is not None:
            return witness
    return None


def _search_witness_alone(
    problem: Problem,
    pulse: Pulse,
    position: str,
    side: str,
    prefer_zero_offsets: bool,
) -> Optional[Explanation]:
    sensors = problem.sensors
    paths_all = problem.paths_for(position)
    ranges = {s.name: _effective_range(s, prefer_zero_offsets) for s in sensors}
    chosen: Dict[str, str] = {}

    def recurse(index: int, region: Region) -> Optional[Region]:
        if not _region_nonempty(region):
            return None
        if index == len(sensors):
            return region
        sensor = sensors[index]
        off_lo, off_hi = ranges[sensor.name]
        options: Sequence[Optional[str]] = (
            paths_all if sensor.name in pulse.windows else (None,)
        )
        for path in options:
            terms = (
                _side_terms(problem, pulse, position, path, sensor.name)
                if path is not None else None
            )
            merged = _region_intersect(
                region, _sensor_region(terms, None, off_lo, off_hi)
            )
            if merged is None:
                continue
            _set_or_pop(chosen, sensor.name, path)
            found = recurse(index + 1, merged)
            if found is not None:
                return found
            chosen.pop(sensor.name, None)
        return None

    region = recurse(0, _UNBOUNDED)
    if region is None:
        return None
    x, _ = _select_point(region)

    offsets: Dict[str, int] = {}
    for sensor in sensors:
        off_lo, off_hi = ranges[sensor.name]
        path = chosen.get(sensor.name)
        terms = (
            _side_terms(problem, pulse, position, path, sensor.name)
            if path is not None else None
        )
        offset = _offset_interval(off_lo, off_hi, x, 0, terms, None)
        if offset is None:
            return None
        offsets[sensor.name] = offset

    explanation = Explanation(
        positions={side: position},
        emission={side: x},
        offsets=offsets,
        paths={side: dict(chosen)},
        missing={side: pulse.missing_sensor},
    )
    return explanation if _explanation_ok(problem, explanation) else None


def _common_regions(
    position_lists: Sequence[Sequence[str]],
    region_of: Mapping[str, Optional[str]],
) -> Tuple[str, ...]:
    region_sets: List[set] = []
    for positions in position_lists:
        region_sets.append({region_of[p] for p in positions if region_of.get(p)})
    if not region_sets:
        return ()
    common = set(region_sets[0])
    for other in region_sets[1:]:
        common &= other
    return tuple(sorted(common))
