import unittest
from pathlib import Path

from bootstrap_verifier.api import verify_task
from bootstrap_verifier.loader import load_task

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class ShippedExampleTests(unittest.TestCase):
    def test_polymorphic_pass_example(self):
        report = verify_task(load_task(EXAMPLES / "polymorphic_pass.json"))
        self.assertEqual(report.verdict, "PASS")
        self.assertTrue(report.passed)
        self.assertEqual(report.divergences, [])
        self.assertEqual(len(report.seed_reports), 2)
        for seed in report.seed_reports:
            self.assertTrue(seed.stable)
            self.assertTrue(seed.internal_polymorphic_cycle)
            self.assertEqual(seed.cycle.interval, (0, 2))
        self.assertEqual(
            report.common_public["pkg"],
            b'{"payload":"same-public-artifact"}',
        )

    def test_temporary_divergence_example(self):
        report = verify_task(load_task(EXAMPLES / "temporary_divergence.json"))
        self.assertEqual(report.verdict, "FAIL")
        self.assertFalse(report.passed)
        self.assertEqual(len(report.divergences), 1)
        divergence = report.divergences[0]
        self.assertEqual(divergence.generation, 2)
        self.assertEqual(divergence.equal_interval_half_open, (0, 2))
        self.assertEqual(divergence.artifact_id, "pkg")
        self.assertEqual(divergence.cycle_a.interval, (2, 3))
        self.assertEqual(divergence.cycle_b.interval, (2, 3))
        self.assertFalse(divergence.eventually_reconverged)


if __name__ == "__main__":
    unittest.main()
