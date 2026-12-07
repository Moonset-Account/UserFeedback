"""Whole-reel audit tests: overlap, interleaving and evidence semantics.

All strips are generated from intended placements so that edge-code values are
guaranteed consistent with ``code(p) = p % modulus``; the audit must recover
the same placements and reject deliberately corrupted alternatives.
"""

import unittest
from typing import Any, Dict, Optional, Tuple

from reel_audit import (
    AuditError,
    FORWARD,
    Identity,
    REVERSE,
    Placement,
    ReelSpec,
    Strip,
    audit,
)


def make_strip(
    strip_id: str,
    span: int,
    *,
    orientation: int,
    start: int,
    modulus: int,
    reading_locals: Optional[Tuple[int, ...]] = None,
    anchor_locals: Optional[Dict[int, int]] = None,
    fingerprints: Optional[Dict[int, Any]] = None,
    gaps: Tuple[Tuple[int, int], ...] = (),
) -> Strip:
    """Build a strip whose clues match the intended (orientation, start)."""
    readings: Dict[int, int] = {}
    for local in reading_locals or ():
        reel_position = start + orientation * local
        readings[local] = reel_position % modulus
    anchors = dict(anchor_locals or {})
    return Strip(
        strip_id=strip_id,
        span=span,
        readings=readings,
        anchors=anchors,
        fingerprints=dict(fingerprints or {}),
        gaps=gaps,
    )


def single_placement(report, strip_id: str) -> Placement:
    candidates = report.candidates[strip_id]
    assert len(candidates) == 1
    return candidates[0]


class SmokeScenarioTest(unittest.TestCase):
    def test_end_to_end_mixed_strip_scenario(self) -> None:
        # Reel of 12 frames, edge counter modulus 5: code(p) = p % 5.
        reel = ReelSpec(length=12, modulus=5)

        # Reverse-scanned strip covering reel positions 8..4 (span 5),
        # with an internal missing cell at local position 2.
        reverse_strip = make_strip(
            "rev", span=5, orientation=REVERSE, start=8, modulus=5,
            reading_locals=(0, 1, 3, 4), gaps=((2, 3),),
            anchor_locals={4: 4},
            fingerprints={0: "p8", 1: "p7", 3: "p5", 4: "p4"},
        )
        # Forward strip overlapping at positions 5..8; it deliberately leaves
        # position 6 unprinted so the reverse strip's gap stays a real gap.
        forward_strip = make_strip(
            "fwd", span=4, orientation=FORWARD, start=5, modulus=5,
            reading_locals=(0, 2), anchor_locals={3: 8},
            fingerprints={0: "p5", 2: "p7", 3: "p8"},
        )
        report = audit(reel, (reverse_strip, forward_strip))

        self.assertTrue(report.feasible)
        self.assertEqual(
            single_placement(report, "rev"), Placement("rev", REVERSE, 8)
        )
        self.assertEqual(
            single_placement(report, "fwd"), Placement("fwd", FORWARD, 5)
        )
        # Only positions 4 (4->5) and 7 (7->8) start consecutive identified
        # pairs.  The gap cell at position 6 breaks both 5->6 and 6->7.
        adjacency_positions = {e.position_a for e in report.evidence}
        self.assertEqual(adjacency_positions, {4, 7})
        # The overlapping frames agree, so no fingerprint conflict is raised.
        self.assertTrue(all(
            evidence.position_b == evidence.position_a + 1
            for evidence in report.evidence
        ))


def single_placement(report, strip_id: str) -> Placement:
    candidates = report.candidates[strip_id]
    assert len(candidates) == 1
    return candidates[0]


class SingleSolutionTests(unittest.TestCase):
    def test_two_adjacent_forward_strips_recover_placement_and_evidence(self) -> None:
        reel = ReelSpec(length=10, modulus=4)
        first = make_strip(
            "A", span=4, orientation=FORWARD, start=0, modulus=4,
            reading_locals=(0, 2), anchor_locals={0: 0},
            fingerprints={1: "a1", 2: "a2", 3: "a3"},
        )
        second = make_strip(
            "B", span=4, orientation=FORWARD, start=4, modulus=4,
            reading_locals=(1, 3), anchor_locals={0: 4},
            fingerprints={0: "b0", 1: "b1", 2: "b2", 3: "b3"},
        )
        report = audit(reel, (first, second))

        self.assertTrue(report.feasible)
        self.assertEqual(len(report.solutions), 1)
        self.assertEqual(single_placement(report, "A"), Placement("A", FORWARD, 0))
        self.assertEqual(single_placement(report, "B"), Placement("B", FORWARD, 4))

        # Every consecutive identified pair is evidence; anchors at positions
        # 0 and 4 take precedence over fingerprint identities there.
        evidence = report.evidence
        self.assertEqual(len(evidence), 7)
        evidence_identities = {
            (e.identity_a, e.identity_b) for e in evidence
        }
        self.assertIn((Identity.absolute(0), Identity.fingerprint("a1")),
                      evidence_identities)
        self.assertIn((Identity.fingerprint("a3"), Identity.absolute(4)),
                      evidence_identities)
        # Position 4 is the anchor frame, so the next pair starts there.
        self.assertIn((Identity.absolute(4), Identity.fingerprint("b1")),
                      evidence_identities)
        for evidence_item in evidence:
            self.assertEqual(evidence_item.position_b, evidence_item.position_a + 1)

    def test_reverse_scan_is_recovered_via_cyclic_code(self) -> None:
        reel = ReelSpec(length=12, modulus=5)
        reverse_strip = make_strip(
            "R", span=5, orientation=REVERSE, start=8, modulus=5,
            reading_locals=(0, 2, 4),
            fingerprints={0: "r0", 1: "r1", 2: "r2", 3: "r3", 4: "r4"},
        )
        report = audit(reel, (reverse_strip,))
        self.assertTrue(report.feasible)
        self.assertEqual(single_placement(report, "R"), Placement("R", REVERSE, 8))
        # Local 0 sits at reel position 8; local 4 at reel position 4.
        placement = report.solutions[0][0]
        self.assertEqual(
            [placement.reel_position(i) for i in range(5)],
            [8, 7, 6, 5, 4],
        )
        # A single interpretation means all identified adjacency is evidence.
        self.assertEqual(len(report.evidence), 4)
        positions = [e.position_a for e in report.evidence]
        self.assertEqual(positions, [4, 5, 6, 7])

    def test_gap_cells_keep_their_physical_offset(self) -> None:
        reel = ReelSpec(length=10, modulus=6)
        # span 5 with an internal gap at local 2; two anchors pin the strip.
        strip = make_strip(
            "G", span=5, orientation=FORWARD, start=2, modulus=6,
            reading_locals=(0, 3), gaps=((2, 3),),
            anchor_locals={0: 2, 4: 6},
            fingerprints={0: "g0", 1: "g1", 3: "g3", 4: "g4"},
        )
        report = audit(reel, (strip,))
        placement = single_placement(report, "G")
        self.assertEqual(placement, Placement("G", FORWARD, 2))
        # The gap at local 2 still occupies reel position 4; positions 3 and
        # 5 are not adjacent, so no evidence pair may bridge them.
        adjacency_positions = {e.position_a for e in report.evidence}
        self.assertIn(2, adjacency_positions)  # abs(2)(2) -> g1(3)
        self.assertIn(5, adjacency_positions)  # g3(5) -> abs(6)(6)
        self.assertNotIn(3, adjacency_positions)
        self.assertNotIn(4, adjacency_positions)


class OverlapTests(unittest.TestCase):
    def _overlapping_pair(self, altered_fingerprint: Optional[str]):
        reel = ReelSpec(length=10, modulus=4)
        # Anchors pin both strips so their overlap is unavoidable.
        first = make_strip(
            "A", span=5, orientation=FORWARD, start=1, modulus=4,
            reading_locals=(0, 4), anchor_locals={0: 1},
            fingerprints={1: "shared-2", 2: "shared-3", 3: "only-a"},
        )
        second_fingerprints = {0: "shared-2", 1: "shared-3"}
        if altered_fingerprint is not None:
            second_fingerprints[1] = altered_fingerprint
        second = make_strip(
            "B", span=3, orientation=FORWARD, start=2, modulus=4,
            reading_locals=(0,), anchor_locals={0: 2, 2: 4},
            fingerprints=second_fingerprints,
        )
        return reel, first, second

    def test_matching_fingerprints_make_overlap_feasible(self) -> None:
        reel, first, second = self._overlapping_pair(None)
        report = audit(reel, (first, second))
        self.assertTrue(report.feasible)
        self.assertEqual(len(report.solutions), 1)
        self.assertEqual(single_placement(report, "A"), Placement("A", FORWARD, 1))
        self.assertEqual(single_placement(report, "B"), Placement("B", FORWARD, 2))
        # The shared frames contribute evidence across the join.  At reel
        # position 2 A's anchor (frame 2) takes precedence over the shared
        # fingerprint there; position 3 keeps its shared fingerprint identity.
        evidence_identities = {(e.identity_a, e.identity_b) for e in report.evidence}
        self.assertIn(
            (Identity.absolute(2), Identity.fingerprint("shared-3")),
            evidence_identities,
        )
        self.assertIn(
            (Identity.fingerprint("shared-3"), Identity.absolute(4)),
            evidence_identities,
        )

    def test_conflicting_fingerprints_make_every_interpretation_infeasible(self) -> None:
        reel, first, second = self._overlapping_pair("different-frame")
        report = audit(reel, (first, second))
        self.assertFalse(report.feasible)
        self.assertEqual(report.solutions, ())
        self.assertEqual(report.evidence, ())
        # Per-strip candidates still exist independently; the global pairing
        # is what fails.
        self.assertGreater(len(report.candidates["A"]), 0)
        self.assertGreater(len(report.candidates["B"]), 0)

    def test_conflicting_anchors_in_overlap_are_rejected(self) -> None:
        reel = ReelSpec(length=10, modulus=10)
        # Both strips are fully pinned to reel positions 4..6 (two/three
        # anchors remove orientation ambiguity, so the overlap is forced).
        first = Strip("A", span=3, anchors={0: 4, 2: 6})
        agreeing = Strip("B", span=3, anchors={0: 4, 1: 5, 2: 6})
        good_report = audit(reel, (first, agreeing))
        self.assertTrue(good_report.feasible)

        # The same physical placement but B mislabels reel position 5 as
        # frame 7, contradicting A's frame 5 there.
        conflicting = Strip("B", span=3, anchors={0: 4, 1: 7, 2: 6})
        bad_report = audit(reel, (first, conflicting))
        self.assertFalse(bad_report.feasible)
        self.assertEqual(bad_report.solutions, ())
        # The contradictory frame sequence is already impossible for B on its
        # own (no orientation keeps frames monotonic), so B has no candidate.
        self.assertEqual(bad_report.candidates["B"], ())

    def test_individually_valid_strips_can_still_conflict_globally(self) -> None:
        reel = ReelSpec(length=10, modulus=10)
        # A's anchor pins its fingerprint "alpha" to reel position 5.
        first = Strip(
            "A", span=2,
            anchors={0: 4, 1: 5}, fingerprints={0: "a0", 1: "alpha"},
        )
        # B is internally consistent and independently feasible, with its own
        # fingerprint "beta"; two anchors pin it to the same reel positions.
        conflicting = Strip(
            "B", span=2,
            anchors={0: 4, 1: 5}, fingerprints={0: "b0", 1: "beta"},
        )
        report = audit(reel, (first, conflicting))
        # Both strips have standalone candidates...
        self.assertEqual(len(report.candidates["A"]), 1)
        self.assertEqual(len(report.candidates["B"]), 1)
        # ...but at position 5 the distinguishable fingerprints differ, so no
        # whole-reel interpretation exists.
        self.assertFalse(report.feasible)
        self.assertEqual(report.solutions, ())

    def test_same_fingerprint_cannot_occupy_two_reel_positions(self) -> None:
        reel = ReelSpec(length=10, modulus=10)
        first = Strip("A", span=2, fingerprints={0: "dup"})
        second = Strip("B", span=2, fingerprints={0: "dup"})
        # No constraints other than the fingerprint: placements where the
        # duplicate lands on different positions are all rejected; only
        # placements aligning the two frames survive.
        report = audit(reel, (first, second))
        self.assertTrue(report.feasible)
        for solution in report.solutions:
            placement_a = next(p for p in solution if p.strip_id == "A")
            placement_b = next(p for p in solution if p.strip_id == "B")
            self.assertEqual(
                placement_a.reel_position(0), placement_b.reel_position(0)
            )


class InterleavingEvidenceTests(unittest.TestCase):
    def test_overlap_aligns_loose_strip_to_shared_fingerprint(self) -> None:
        reel = ReelSpec(length=10, modulus=10)
        # Backbone is fully pinned at reel positions 0..1.
        anchored = Strip("W", span=2, anchors={0: 0, 1: 1},
                         fingerprints={0: "w0", 1: "w1"})
        # The floater shares fingerprint "w0" with the backbone's first frame,
        # so it must align to reel position 0 in every interpretation.
        floater = Strip("X", span=1, fingerprints={0: "w0"})
        report = audit(reel, (anchored, floater))

        self.assertTrue(report.feasible)
        self.assertEqual(len(report.solutions), 1)
        placement_w = single_placement(report, "W")
        self.assertEqual(placement_w, Placement("W", FORWARD, 0))
        floater_candidates = {p.start for p in report.candidates["X"]}
        self.assertEqual(floater_candidates, set(range(10)))
        # Global overlap constraint collapses the floater's global placements.
        floater_global = {
            next(p for p in solution if p.strip_id == "X").start
            for solution in report.solutions
        }
        self.assertEqual(floater_global, {0})

        evidence_pairs = {(e.identity_a, e.identity_b) for e in report.evidence}
        # Absolute frame numbers win at both positions; the pair survives.
        self.assertEqual(
            evidence_pairs,
            {(Identity.absolute(0), Identity.absolute(1))},
        )
        evidence = report.evidence[0]
        self.assertEqual(evidence.position_a, 0)
        self.assertEqual(evidence.position_b, 1)

    def test_only_adjacency_identical_across_two_readings_is_evidence(self) -> None:
        reel = ReelSpec(length=10, modulus=10)
        # Pinned backbone frames at positions 0 and 1: their adjacency is
        # invariant no matter where the loose cell lands.
        backbone = Strip(
            "W", span=2, anchors={0: 0, 1: 1},
            fingerprints={0: "w0", 1: "w1"},
        )
        # Loose cell with a unique fingerprint: any reel position works on
        # its own, giving ten per-strip candidates; positions 0 and 1 are
        # blocked globally by the backbone's different fingerprints, leaving
        # eight whole-reel readings.
        floater = Strip("X", span=1, fingerprints={0: "loose"})
        report = audit(reel, (backbone, floater))

        self.assertTrue(report.feasible)
        self.assertEqual(len(report.solutions), 8)
        floater_positions = {
            next(p for p in solution if p.strip_id == "X").start
            for solution in report.solutions
        }
        self.assertEqual(floater_positions, set(range(2, 10)))
        evidence_pairs = {(e.identity_a, e.identity_b) for e in report.evidence}
        # The backbone pair holds in all ten readings; floater adjacency
        # differs between readings and must never appear as evidence.
        self.assertEqual(
            evidence_pairs,
            {(Identity.absolute(0), Identity.absolute(1))},
        )

    def test_ambiguous_adjacency_yields_no_evidence(self) -> None:
        reel = ReelSpec(length=6, modulus=10)
        # Two unidentified single-cell strips: many interpretations, nothing
        # identifiable can serve as continuity evidence.
        first = Strip("A", span=1)
        second = Strip("B", span=1)
        report = audit(reel, (first, second))
        self.assertTrue(report.feasible)
        self.assertGreater(len(report.solutions), 1)
        self.assertEqual(report.evidence, ())

    def test_three_strips_interleaving_keeps_only_invariant_pairs(self) -> None:
        reel = ReelSpec(length=8, modulus=8)
        # Fixed backbone: absolute frame 0 next to fingerprints "w" / "w2".
        backbone = Strip(
            "W", span=3,
            anchors={0: 0}, fingerprints={1: "w", 2: "w2"},
        )
        # Two loose fingerprinted cells that can each occupy several spots
        # without colliding; their own adjacency changes per reading.
        loose_a = Strip("X", span=1, fingerprints={0: "x"})
        loose_b = Strip("Y", span=1, fingerprints={0: "y"})
        report = audit(reel, (backbone, loose_a, loose_b))

        self.assertTrue(report.feasible)
        self.assertGreater(len(report.solutions), 2)
        evidence_pairs = {(e.identity_a, e.identity_b) for e in report.evidence}
        # Backbone internal adjacency is invariant; loose cells never are.
        self.assertIn((Identity.absolute(0), Identity.fingerprint("w")), evidence_pairs)
        self.assertIn((Identity.fingerprint("w"), Identity.fingerprint("w2")),
                      evidence_pairs)
        for identity_a, identity_b in evidence_pairs:
            self.assertNotIn(identity_a,
                             (Identity.fingerprint("x"), Identity.fingerprint("y")))
            self.assertNotIn(identity_b,
                             (Identity.fingerprint("x"), Identity.fingerprint("y")))


class BoundaryAndValidationTests(unittest.TestCase):
    def test_strip_covering_whole_reel_without_clues_has_two_placements(self) -> None:
        reel = ReelSpec(length=5, modulus=10)
        strip = Strip("S", span=5)
        report = audit(reel, (strip,))
        self.assertEqual(
            {(p.orientation, p.start) for p in report.candidates["S"]},
            {(FORWARD, 0), (REVERSE, 4)},
        )
        self.assertTrue(report.feasible)
        self.assertEqual(len(report.solutions), 2)
        # No identified frames at all -> no continuity evidence.
        self.assertEqual(report.evidence, ())

    def test_modulus_one_pins_nothing_but_still_audits(self) -> None:
        reel = ReelSpec(length=4, modulus=1)
        strip = Strip("S", span=2, readings={0: 0, 1: 0},
                      fingerprints={0: "a", 1: "b"})
        report = audit(reel, (strip,))
        self.assertTrue(report.feasible)
        # Residue classes collapse; both orientations remain feasible.
        orientations = {p.orientation for p in report.candidates["S"]}
        self.assertEqual(orientations, {FORWARD, REVERSE})

    def test_duplicate_strip_ids_rejected(self) -> None:
        reel = ReelSpec(length=5, modulus=3)
        with self.assertRaises(AuditError):
            audit(reel, (Strip("S", span=1), Strip("S", span=1)))

    def test_empty_strip_tuple_rejected(self) -> None:
        with self.assertRaises(AuditError):
            audit(ReelSpec(length=5, modulus=3), ())

    def test_wrong_reel_type_rejected(self) -> None:
        with self.assertRaises(AuditError):
            audit("not a reel", (Strip("S", span=1),))  # type: ignore[arg-type]

    def test_every_solution_respects_finite_reel_bounds(self) -> None:
        reel = ReelSpec(length=7, modulus=3)
        strip = make_strip(
            "S", span=3, orientation=FORWARD, start=2, modulus=3,
            reading_locals=(0, 2),
        )
        report = audit(reel, (strip,))
        for solution in report.solutions:
            for placement in solution:
                for local in range(3):
                    position = placement.reel_position(local)
                    self.assertGreaterEqual(position, 0)
                    self.assertLess(position, reel.length)


if __name__ == "__main__":
    unittest.main()
