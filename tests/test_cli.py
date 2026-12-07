"""命令行入口测试（通过 main(argv) 调用，不启动子进程、不联网）。"""

import contextlib
import io
import json
import unittest

from noise_table.cli import main


class TestCli(unittest.TestCase):
    def run_cli(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_rare_case_json(self):
        spec_json = json.dumps({
            "counts": [1, 6],
            "max_depth": 3,
            "tolerances": "0",
        })
        rc, out, err = self.run_cli(["--spec-json", spec_json])
        self.assertEqual(rc, 0, msg=err)
        payload = json.loads(out)
        self.assertEqual(payload["cost"], "2")
        self.assertEqual(payload["probabilities"], ["1/7", "6/7"])
        self.assertTrue(payload["uses_retry"])
        self.assertTrue(payload["acceptance_report"]["accepted"])
        self.assertEqual(payload["method"], "exact-profile-dp")

    def test_exact_flag_with_simulation(self):
        spec_json = json.dumps({
            "targets": ["1/3", "2/3"],
            "max_depth": 2,
            "tolerances": "0",
        })
        rc, out, err = self.run_cli(
            ["--spec-json", spec_json, "--exact", "--simulate", "--samples", "20000"]
        )
        self.assertEqual(rc, 0, msg=err)
        payload = json.loads(out)
        self.assertEqual(payload["cost"], "2")
        sim = payload["acceptance_report"]["simulation"]
        self.assertTrue(sim["checks"]["frequency_all_ok"])
        self.assertTrue(sim["checks"]["cost_ok"])

    def test_infeasible_returns_code_2(self):
        spec_json = json.dumps({
            "targets": ["1/100000", "99999/100000"],
            "max_depth": 3,
            "tolerances": "1e-12",
        })
        rc, out, err = self.run_cli(["--spec-json", spec_json])
        self.assertEqual(rc, 2)
        self.assertIn("feasible", out + err)

    def test_missing_spec_argument(self):
        with self.assertRaises(SystemExit):
            main([])


if __name__ == "__main__":
    unittest.main()
