"""Per-strip feasible placement tests (synthetic data, fully offline)."""

import unittest

from reel_audit import AuditError, FORWARD, REVERSE, ReelSpec, Strip
from reel_audit.placement import enumerate_candidates


def placements_for(strip: Strip, reel: ReelSpec):
    return enumerate_candidates((strip,), reel)[strip.strip_id]


def keys(placements):
    return {(p.orientation, p.start) for p in placements}


class BoundTests(unittest.TestCase):
    def test_span_longer_than_reel_has_no_candidates(self) -> None:
        reel = ReelSpec(length=4, modulus=2)
        strip = Strip(strip_id="long", span=5)
        self.assertEqual(placements_for(strip, reel), ())

    def test_full_span_pins_both_orientations(self) -> None:
        reel = ReelSpec(length=4, modulus=7)
        strip = Strip(strip_id="full", span=4)
        self.assertEqual(
            keys(placements_for(strip, reel)),
            {(FORWARD, 0), (REVERSE, 3)},
        )

    def test_single_cell_emits_one_orientation_only(self) -> None:
        reel = ReelSpec(length=5, modulus=10)
        strip = Strip(strip_id="cell", span=1)
        self.assertEqual(
            keys(placements_for(strip, reel)),
            {(FORWARD, s) for s in range(5)},
        )


class ModulusTests(unittest.TestCase):
    def test_reading_gives_residue_class_in_both_orientations(self) -> None:
        reel = ReelSpec(length=10, modulus=3)
        # code(p) = p % 3 == 0 at local position 0.
        strip = Strip(strip_id="r", span=3, readings={0: 0})
        # forward: start % 3 == 0, start <= 7  -> 0, 3, 6
        # reverse: start % 3 == 0, start >= 2  -> 3, 6, 9
        self.assertEqual(
            keys(placements_for(strip, reel)),
            {(FORWARD, 0), (FORWARD, 3), (FORWARD, 6),
             (REVERSE, 3), (REVERSE, 6), (REVERSE, 9)},
        )

    def test_two_unequally_spaced_readings_intersect_residues(self) -> None:
        reel = ReelSpec(length=12, modulus=5)
        # Local positions 1 and 4 (gap-like spacing): readings pin one residue.
        strip = Strip(strip_id="r", span=6, readings={1: 2, 4: 0})
        # forward: (s+1)%5=2 -> s%5=1 ; (s+4)%5=0 -> s%5=1 consistent.
        forward_starts = {
            p.start for p in placements_for(strip, reel) if p.orientation == FORWARD
        }
        self.assertEqual(forward_starts, {1, 6})
        # reverse: (s-1)%5=2 -> s%5=3 ; (s-4)%5=0 -> s%5=4 -> contradiction.
        reverse_starts = {
            p.start for p in placements_for(strip, reel) if p.orientation == REVERSE
        }
        self.assertEqual(reverse_starts, set())

    def test_conflicting_readings_leave_no_candidates(self) -> None:
        reel = ReelSpec(length=12, modulus=5)
        strip = Strip(strip_id="bad", span=6, readings={0: 2, 1: 2})
        # Forward would require s%5=2 and (s+1)%5=2 simultaneously.
        self.assertEqual(placements_for(strip, reel), ())

    def test_reading_outside_modulus_raises(self) -> None:
        reel = ReelSpec(length=10, modulus=3)
        strip = Strip(strip_id="r", span=2, readings={0: 3})
        with self.assertRaises(AuditError):
            placements_for(strip, reel)


class AnchorTests(unittest.TestCase):
    def test_anchor_pins_exact_start_per_orientation(self) -> None:
        reel = ReelSpec(length=10, modulus=10)
        strip = Strip(strip_id="a", span=3, anchors={1: 5})
        # forward: start = 5 - 1 = 4 ; reverse: start = 5 + 1 = 6
        self.assertEqual(
            keys(placements_for(strip, reel)),
            {(FORWARD, 4), (REVERSE, 6)},
        )

    def test_anchor_outside_reel_raises(self) -> None:
        reel = ReelSpec(length=6, modulus=10)
        strip = Strip(strip_id="a", span=2, anchors={0: 6})
        with self.assertRaises(AuditError):
            placements_for(strip, reel)

    def test_anchor_and_code_must_agree(self) -> None:
        reel = ReelSpec(length=10, modulus=3)
        consistent = Strip(
            strip_id="ok", span=2, anchors={0: 5}, readings={0: 2}
        )  # 5 % 3 == 2
        placements = placements_for(consistent, reel)
        self.assertEqual(keys(placements), {(FORWARD, 5), (REVERSE, 5)})

        contradictory = Strip(
            strip_id="no", span=2, anchors={0: 5}, readings={0: 1}
        )
        self.assertEqual(placements_for(contradictory, reel), ())

    def test_two_anchors_resolve_orientation_uniquely(self) -> None:
        reel = ReelSpec(length=12, modulus=10)
        # Built as forward start=3: local 0 -> frame 3, local 2 -> frame 5.
        strip = Strip(strip_id="a", span=4, anchors={0: 3, 2: 5})
        self.assertEqual(
            keys(placements_for(strip, reel)),
            {(FORWARD, 3)},
        )


if __name__ == "__main__":
    unittest.main()
