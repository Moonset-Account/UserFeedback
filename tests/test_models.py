"""Validation and data-model tests using synthetic in-memory data only."""

import unittest

from reel_audit import (
    AuditError,
    Evidence,
    FORWARD,
    Identity,
    Placement,
    REVERSE,
    ReelSpec,
    Strip,
)


class ReelSpecTests(unittest.TestCase):
    def test_valid(self) -> None:
        reel = ReelSpec(length=10, modulus=4)
        self.assertEqual(reel.length, 10)
        self.assertEqual(reel.modulus, 4)

    def test_rejects_non_positive(self) -> None:
        with self.assertRaises(AuditError):
            ReelSpec(length=0, modulus=4)
        with self.assertRaises(AuditError):
            ReelSpec(length=10, modulus=0)

    def test_rejects_bad_types(self) -> None:
        with self.assertRaises(AuditError):
            ReelSpec(length=True, modulus=4)  # type: ignore[arg-type]
        with self.assertRaises(AuditError):
            ReelSpec(length=10, modulus="4")  # type: ignore[arg-type]


class StripTests(unittest.TestCase):
    def test_normalizes_mappings_and_gaps(self) -> None:
        strip = Strip(
            strip_id="s",
            span=6,
            readings={3: 1, 0: 2},
            gaps=((4, 6),),
        )
        self.assertEqual(strip.gaps, ((4, 6),))
        self.assertEqual(list(strip.readings), [0, 3])

    def test_rejects_empty_id_and_span(self) -> None:
        with self.assertRaises(AuditError):
            Strip(strip_id="", span=3)
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=0)

    def test_rejects_bad_gaps(self) -> None:
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=3, gaps=((1, 1),))
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=3, gaps=((2, 4),))
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=5, gaps=((0, 3), (2, 4)))
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=5, gaps=((1, 2, 3),))  # type: ignore[arg-type]

    def test_rejects_positions_outside_span_or_inside_gap(self) -> None:
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=3, readings={3: 0})
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=5, gaps=((2, 4),), fingerprints={3: "f"})
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=5, gaps=((2, 4),), anchors={2: 1})

    def test_rejects_negative_values_and_bool(self) -> None:
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=3, readings={0: -1})
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=3, anchors={0: True})  # type: ignore[dict-item]

    def test_rejects_unhashable_fingerprint(self) -> None:
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=3, fingerprints={0: ["nested", "list"]})

    def test_rejects_non_mapping(self) -> None:
        with self.assertRaises(AuditError):
            Strip(strip_id="s", span=3, readings=((0, 1),))  # type: ignore[arg-type]


class IdentityTests(unittest.TestCase):
    def test_constructors_and_kinds(self) -> None:
        absolute = Identity.absolute(7)
        fingerprint = Identity.fingerprint("fp-1")
        self.assertTrue(absolute.is_absolute)
        self.assertTrue(fingerprint.is_fingerprint)
        self.assertEqual(absolute, Identity.absolute(7))
        self.assertNotEqual(absolute, fingerprint)

    def test_hashable_and_ordered(self) -> None:
        identities = {
            Identity.fingerprint("b"),
            Identity.absolute(1),
            Identity.absolute(0),
            Identity.fingerprint("a"),
        }
        self.assertEqual(len(identities), 4)
        ordered = sorted(identities)
        self.assertTrue(ordered[0].is_absolute)
        self.assertEqual(ordered[0].value, 0)


class PlacementTests(unittest.TestCase):
    def test_reel_position_both_orientations(self) -> None:
        forward = Placement("s", FORWARD, 2)
        reverse = Placement("s", REVERSE, 5)
        self.assertEqual(forward.reel_position(3), 5)
        self.assertEqual(reverse.reel_position(3), 2)
        self.assertEqual(forward.direction, "forward")
        self.assertEqual(reverse.direction, "reverse")

    def test_rejects_bad_orientation_and_start(self) -> None:
        with self.assertRaises(AuditError):
            Placement("s", 0, 1)  # type: ignore[arg-type]
        with self.assertRaises(AuditError):
            Placement("s", FORWARD, -1)


class EvidenceTests(unittest.TestCase):
    def test_rejects_non_consecutive_positions(self) -> None:
        with self.assertRaises(AuditError):
            Evidence(
                Identity.absolute(0), 0,
                Identity.absolute(2), 2,
            )

    def test_accepts_consecutive(self) -> None:
        evidence = Evidence(
            Identity.fingerprint("a"), 4,
            Identity.absolute(5), 5,
        )
        self.assertEqual(evidence.position_b, evidence.position_a + 1)


if __name__ == "__main__":
    unittest.main()
