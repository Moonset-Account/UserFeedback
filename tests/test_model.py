import _bootstrap  # noqa: F401  # 导入即修正 sys.path
import unittest

from printer_match.model import (
    DistanceConstraint,
    Marker,
    PrintEvent,
    PrintSession,
    ReceiptEvidence,
)


class PrintEventTest(unittest.TestCase):
    def test_valid_event_allows_negative_steps(self):
        event = PrintEvent(line=3, steps=-120)
        self.assertEqual(event.line, 3)
        self.assertEqual(event.steps, -120)

    def test_rejects_non_positive_line(self):
        with self.assertRaises(ValueError):
            PrintEvent(line=0, steps=10)

    def test_rejects_bool_pseudo_int(self):
        with self.assertRaises(TypeError):
            PrintEvent(line=True, steps=10)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            PrintEvent(line=1, steps=False)  # type: ignore[arg-type]


class PrintSessionTest(unittest.TestCase):
    def test_line_to_steps_and_backfeed(self):
        normal = PrintSession(
            "S",
            (
                PrintEvent(1, 10),
                PrintEvent(2, 20),
                PrintEvent(3, 30),
            ),
        )
        self.assertEqual(normal.line_to_steps, {1: 10, 2: 20, 3: 30})
        self.assertFalse(normal.has_backfeed())

        backfeed = PrintSession(
            "S",
            (
                PrintEvent(1, 10),
                PrintEvent(2, 40),
                PrintEvent(3, 25),  # 回退：累计步数下降
            ),
        )
        self.assertTrue(backfeed.has_backfeed())

    def test_rejects_duplicate_or_unsorted_lines(self):
        with self.assertRaises(ValueError):
            PrintSession(
                "S",
                (PrintEvent(1, 10), PrintEvent(1, 20)),
            )
        with self.assertRaises(ValueError):
            PrintSession(
                "S",
                (PrintEvent(2, 10), PrintEvent(1, 20)),
            )

    def test_rejects_empty_session(self):
        with self.assertRaises(ValueError):
            PrintSession("S", ())


class EvidenceTest(unittest.TestCase):
    def _markers(self):
        return (Marker("M0"), Marker("M1"))

    def test_valid_evidence(self):
        evidence = ReceiptEvidence(
            markers=self._markers(),
            constraints=(DistanceConstraint(0, 1, 5.0),),
            step_min=0.05,
            step_max=0.2,
        )
        self.assertEqual(evidence.required_indices, (0, 1))

    def test_rejects_bad_constraint_order_and_non_positive_distance(self):
        with self.assertRaises(ValueError):
            DistanceConstraint(1, 0, 5.0)
        with self.assertRaises(ValueError):
            DistanceConstraint(0, 1, 0.0)

    def test_rejects_constraint_out_of_range(self):
        with self.assertRaises(ValueError):
            ReceiptEvidence(
                markers=self._markers(),
                constraints=(DistanceConstraint(0, 2, 5.0),),
                step_min=0.05,
                step_max=0.2,
            )

    def test_rejects_inverted_or_non_positive_step_range(self):
        with self.assertRaises(ValueError):
            ReceiptEvidence(
                markers=self._markers(),
                constraints=(DistanceConstraint(0, 1, 5.0),),
                step_min=0.3,
                step_max=0.2,
            )
        with self.assertRaises(ValueError):
            ReceiptEvidence(
                markers=self._markers(),
                constraints=(DistanceConstraint(0, 1, 5.0),),
                step_min=0.0,
                step_max=0.2,
            )

    def test_rejects_duplicate_marker_and_empty_constraints(self):
        with self.assertRaises(ValueError):
            ReceiptEvidence(
                markers=(Marker("M"), Marker("M")),
                constraints=(DistanceConstraint(0, 1, 5.0),),
                step_min=0.1,
                step_max=0.2,
            )
        with self.assertRaises(ValueError):
            ReceiptEvidence(
                markers=self._markers(),
                constraints=(),
                step_min=0.1,
                step_max=0.2,
            )


if __name__ == "__main__":
    unittest.main()
