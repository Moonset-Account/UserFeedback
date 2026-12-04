"""校验随仓库提供的 examples/ 合成数据文件与 CLI 规格解析一致。"""

import json
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from custody_acceptance.cli import run_specs, spec_to_kwargs  # noqa: E402
from custody_acceptance.audit import verify_acceptance  # noqa: E402

_EXAMPLES = os.path.join(_ROOT, "examples")


class TestShippedExampleData(unittest.TestCase):
    def test_example_input_json_matches_s3(self):
        with open(os.path.join(_EXAMPLES, "acceptance_input.example.json"),
                  encoding="utf-8") as f:
            spec = json.load(f)
        kwargs = spec_to_kwargs(spec)
        report = verify_acceptance(**kwargs)
        self.assertFalse(report.matches)
        self.assertEqual(report.minimum_discrepancy_size, 1)
        self.assertEqual(report.minimum_discrepancies[0].subset, ("甲",))
        self.assertEqual(
            report.minimum_discrepancies[0].coefficients.coefficients, (52, 50)
        )

    def test_synthetic_cases_json_six_scenarios(self):
        path = os.path.join(_EXAMPLES, "synthetic_cases.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 6)
        reports = run_specs(data)
        headlines = [
            (r.name, r.matches, r.minimum_discrepancy_size,
             r.counts["discrepancies"])
            for r in reports
        ]
        expected = [
            ("S1", True, None, 0),
            ("S2", False, 1, 3),
            ("S3", False, 1, 1),
            ("S4", False, 2, 1573),
            ("S5", True, None, 0),
            ("S6", False, 1, 13),
        ]
        for (name, matches, min_size, disc), (prefix, e_match, e_min, e_disc) in zip(
            headlines, expected
        ):
            self.assertTrue(name.startswith(prefix), name)
            self.assertEqual(matches, e_match, name)
            self.assertEqual(min_size, e_min, name)
            self.assertEqual(disc, e_disc, name)
        # 每个报告都能 JSON 序列化
        for r in reports:
            json.dumps(r.to_dict(), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
