"""Whole-reel audit: global interpretations and continuity evidence.

Global constraints
------------------
Each strip contributes one :class:`Placement`.  Strips may overlap freely,
but at any shared reel position:

* two distinguishable fingerprints must be equal (the frames are the same
  physical frame, so an identical fingerprint also maps to one position);
* two known absolute frame numbers must be equal.

A frame identity is therefore position-unique inside any feasible
interpretation.  Continuity evidence is the intersection of the adjacent
identity pairs across *all* feasible interpretations: only frame adjacency
that survives every alternative reading is reported.
"""

from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from .errors import AuditError
from .models import (
    AuditReport,
    Evidence,
    Identity,
    Placement,
    ReelSpec,
    Strip,
)
from .placement import enumerate_candidates


class _SolutionIndex:
    """Accumulated reel-position / identity state during backtracking."""

    def __init__(self) -> None:
        self.pos_anchor: Dict[int, int] = {}
        self.pos_fingerprint: Dict[int, Any] = {}
        self.anchor_pos: Dict[int, int] = {}
        self.fingerprint_pos: Dict[Any, int] = {}

    def can_add(
        self,
        anchors: Mapping[int, int],
        fingerprints: Mapping[int, Any],
    ) -> bool:
        for position, frame_no in anchors.items():
            existing = self.pos_anchor.get(position)
            if existing is not None and existing != frame_no:
                return False
            other_pos = self.anchor_pos.get(frame_no)
            if other_pos is not None and other_pos != position:
                return False
        for position, fingerprint in fingerprints.items():
            existing = self.pos_fingerprint.get(position)
            if existing is not None and existing != fingerprint:
                return False
            other_pos = self.fingerprint_pos.get(fingerprint)
            if other_pos is not None and other_pos != position:
                return False
        return True

    def add(
        self,
        anchors: Mapping[int, int],
        fingerprints: Mapping[int, Any],
    ) -> None:
        for position, frame_no in anchors.items():
            self.pos_anchor[position] = frame_no
            self.anchor_pos[frame_no] = position
        for position, fingerprint in fingerprints.items():
            self.pos_fingerprint[position] = fingerprint
            self.fingerprint_pos[fingerprint] = position

    def copy(self) -> "_SolutionIndex":
        clone = _SolutionIndex()
        clone.pos_anchor = dict(self.pos_anchor)
        clone.pos_fingerprint = dict(self.pos_fingerprint)
        clone.anchor_pos = dict(self.anchor_pos)
        clone.fingerprint_pos = dict(self.fingerprint_pos)
        return clone


def _placement_features(
    strip: Strip, placement: Placement
) -> Tuple[Dict[int, int], Dict[int, Any]]:
    """Reel-position keyed anchors and fingerprints for one placement."""
    anchors = {
        placement.reel_position(local_pos): frame_no
        for local_pos, frame_no in strip.anchors.items()
    }
    fingerprints = {
        placement.reel_position(local_pos): fp
        for local_pos, fp in strip.fingerprints.items()
    }
    return anchors, fingerprints


def _search_solutions(
    ordered_strips: Tuple[Strip, ...],
    candidates: Mapping[str, Tuple[Placement, ...]],
) -> Tuple[Tuple[Placement, ...], ...]:
    """Depth-first enumeration with MRV ordering and pairwise pruning."""
    solutions: List[Tuple[Placement, ...]] = []

    def visit(
        index: int,
        chosen: Dict[str, Placement],
        state: _SolutionIndex,
    ) -> None:
        if index == len(ordered_strips):
            solutions.append(tuple(chosen[strip.strip_id] for strip in ordered_strips))
            return

        strip = ordered_strips[index]
        for placement in candidates[strip.strip_id]:
            anchors, fingerprints = _placement_features(strip, placement)
            if not state.can_add(anchors, fingerprints):
                continue
            # Branch on a copied snapshot so shared (equal value) entries from
            # sibling strips are never rolled back by mistake.
            next_state = state.copy()
            next_state.add(anchors, fingerprints)
            chosen[strip.strip_id] = placement
            visit(index + 1, chosen, next_state)
            del chosen[strip.strip_id]

    visit(0, {}, _SolutionIndex())
    return tuple(solutions)


def _adjacency_pairs(
    solution: Tuple[Placement, ...], strips_by_id: Mapping[str, Strip]
) -> Set[Tuple[Identity, int, Identity, int]]:
    """Identified adjacent frame pairs in one whole-reel interpretation."""
    position_identity: Dict[int, Identity] = {}
    for placement in solution:
        strip = strips_by_id[placement.strip_id]
        anchors, fingerprints = _placement_features(strip, placement)
        for position, frame_no in anchors.items():
            position_identity[position] = Identity.absolute(frame_no)
        for position, fingerprint in fingerprints.items():
            # Absolute frame numbers take precedence when both are present.
            position_identity.setdefault(position, Identity.fingerprint(fingerprint))

    identified = sorted(position_identity)
    pairs: Set[Tuple[Identity, int, Identity, int]] = set()
    for position, next_position in zip(identified, identified[1:]):
        if next_position != position + 1:
            continue
        pairs.add(
            (
                position_identity[position],
                position,
                position_identity[next_position],
                next_position,
            )
        )
    return pairs


def _build_evidence(
    solutions: Tuple[Tuple[Placement, ...], ...],
    strips_by_id: Mapping[str, Strip],
) -> Tuple[Evidence, ...]:
    if not solutions:
        return ()
    common: Optional[Set[Tuple[Identity, int, Identity, int]]] = None
    for solution in solutions:
        pairs = _adjacency_pairs(solution, strips_by_id)
        common = pairs if common is None else common & pairs
    assert common is not None
    evidence = [
        Evidence(
            identity_a=identity_a,
            position_a=position_a,
            identity_b=identity_b,
            position_b=position_b,
        )
        for identity_a, position_a, identity_b, position_b in common
    ]
    evidence.sort(key=lambda item: (item.position_a, item.identity_a, item.identity_b))
    return tuple(evidence)


def audit(
    reel: ReelSpec,
    strips: Tuple[Strip, ...],
) -> AuditReport:
    """Audit film strips against a finite reel.

    Parameters
    ----------
    reel:
        Reel length and cyclic-code modulus.
    strips:
        Scanned strips.  Strip ids must be unique.

    Returns
    -------
    AuditReport
        Per-strip feasible placements, every whole-reel interpretation and
        the continuity evidence common to all interpretations.
    """
    if not isinstance(reel, ReelSpec):
        raise AuditError("reel must be a ReelSpec instance")
    if not isinstance(strips, tuple):
        raise AuditError("strips must be supplied as a tuple of Strip")
    if not strips:
        raise AuditError("at least one strip is required")

    seen_ids: Set[str] = set()
    for strip in strips:
        if not isinstance(strip, Strip):
            raise AuditError("every strip must be a Strip instance")
        if strip.strip_id in seen_ids:
            raise AuditError(f"duplicate strip id: {strip.strip_id!r}")
        seen_ids.add(strip.strip_id)

    candidates = enumerate_candidates(strips, reel)

    # MRV: most constrained strip first keeps the search small.
    ordered_strips = tuple(
        sorted(strips, key=lambda strip: (len(candidates[strip.strip_id]), strip.strip_id))
    )
    raw_solutions = _search_solutions(ordered_strips, candidates)

    # Re-express solutions ordered by the caller's strip order.
    caller_order = {strip.strip_id: index for index, strip in enumerate(strips)}
    solutions = tuple(
        tuple(sorted(solution, key=lambda placement: caller_order[placement.strip_id]))
        for solution in raw_solutions
    )
    solutions = tuple(
        sorted(
            solutions,
            key=lambda solution: tuple(
                (placement.strip_id, placement.orientation, placement.start)
                for placement in solution
            ),
        )
    )

    strips_by_id = {strip.strip_id: strip for strip in strips}
    evidence = _build_evidence(solutions, strips_by_id)

    return AuditReport(
        feasible=bool(solutions),
        candidates={strip.strip_id: candidates[strip.strip_id] for strip in strips},
        solutions=solutions,
        evidence=evidence,
    )


__all__ = ["audit"]
