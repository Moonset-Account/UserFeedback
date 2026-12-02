import json
import unittest
from pathlib import Path

from regression_orchestrator import plan_regression

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class ExampleArtifactTests(unittest.TestCase):
    def test_all_json_examples_plan_successfully(self):
        expectations = {
            "synthetic_workbench.json": 30,
            "residual_session_gap.json": 6,
            "fast_setup_choice.json": 3,
        }
        for filename, expected_duration in expectations.items():
            with self.subTest(filename=filename):
                payload = json.loads((EXAMPLES / filename).read_text(encoding="utf-8"))
                plan = plan_regression(payload)
                self.assertTrue(plan["feasible"], filename)
                self.assertTrue(plan["optimal"], filename)
                self.assertEqual(plan["total_duration"], expected_duration, filename)
                self.assertTrue(all(step["status"] == "success" for step in plan["sequence"]))

    def test_example_workbench_respects_twenty_step_bound(self):
        payload = json.loads(
            (EXAMPLES / "synthetic_workbench.json").read_text(encoding="utf-8")
        )
        for case in payload["cases"]:
            self.assertLessEqual(len(case["trajectory"]), 20)
        self.assertLessEqual(len(payload["cases"]), 12)


if __name__ == "__main__":
    unittest.main()
