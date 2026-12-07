"""Per-strip feasible placement enumeration.

A placement is described by orientation ``d`` (``FORWARD``/``REVERSE``) and
``start`` = reel position of local position 0.  Reel position of local
position ``i`` is ``start + d*i`` (with ``d = -1`` for a reverse scan).

The constraints below turn every clue into either an exact ``start`` value or
a modular residue class, so candidates are derived by set intersection rather
than brute force over the whole reel.
"""

from typing import Dict, List, Set, Tuple

from .errors import AuditError
from .models import FORWARD, REVERSE, Placement, ReelSpec, Strip


def _candidate_starts(strip: Strip, reel: ReelSpec, orientation: int) -> List[int]:
    """All feasible ``start`` values for one orientation."""
    m = reel.modulus
    length = reel.length
    n = strip.span

    # Bounds from keeping every local position inside the finite reel.
    if orientation == FORWARD:
        low, high = 0, length - n
    else:
        low, high = n - 1, length - 1
    if low > high:
        return []

    exact: Set[int] = set(range(low, high + 1))
    residue: Set[int] = set(range(m))

    # Known absolute frame numbers pin start exactly: start = frame - d*i.
    for local_pos, frame_no in strip.anchors.items():
        if not 0 <= frame_no < length:
            raise AuditError(
                f"anchor frame {frame_no} on strip {strip.strip_id!r} is outside "
                f"the reel (length {length})"
            )
        start_value = frame_no - orientation * local_pos
        exact &= {start_value}
        if not exact:
            return []

    # Cyclic edge code: reel_position % modulus == reading value, hence
    # (start + d*i) % m == reading  =>  start % m == reading - d*i (mod m).
    for local_pos, reading in strip.readings.items():
        if not 0 <= reading < m:
            raise AuditError(
                f"code reading {reading} on strip {strip.strip_id!r} must satisfy "
                f"0 <= value < modulus ({m})"
            )
        required_residue = (reading - orientation * local_pos) % m
        residue &= {required_residue}
        if not residue:
            return []

    starts = [
        start
        for start in sorted(exact)
        if low <= start <= high and start % m in residue
    ]
    return starts


def enumerate_candidates(
    strips: Tuple[Strip, ...], reel: ReelSpec
) -> Dict[str, Tuple[Placement, ...]]:
    """Return every feasible :class:`Placement` for each strip."""
    result: Dict[str, Tuple[Placement, ...]] = {}
    for strip in strips:
        placements: List[Placement] = []
        for orientation in (FORWARD, REVERSE):
            # A single-cell strip maps identically under both orientations;
            # keep one placement rather than duplicate geometric copies.
            if orientation == REVERSE and strip.span == 1:
                continue
            for start in _candidate_starts(strip, reel, orientation):
                placements.append(
                    Placement(
                        strip_id=strip.strip_id,
                        orientation=orientation,
                        start=start,
                    )
                )
        # De-duplicate while preserving a deterministic order.
        unique = tuple(dict.fromkeys(placements))
        result[strip.strip_id] = unique
    return result


__all__ = ["enumerate_candidates"]
