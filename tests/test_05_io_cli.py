"""JSON spec loading and CLI smoke tests (all files stay inside workspace)."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import call_eval as ce  # noqa: E402
from call_eval.cli import main as cli_main  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestSpecIO(unittest.TestCase):
    def test_demo_spec_roundtrip_through_json_file(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix="ce-io-") as tmp:
            spec_path = Path(tmp) / "spec.json"
            spec_path.write_text(json.dumps(ce.DEMO_SPEC, ensure_ascii=False), encoding="utf-8")
            spec = ce.load_spec(spec_path)
            self.assertEqual(set(spec.plans), {
                "方案甲-并行早升级", "方案乙-串行错峰"
            })
            self.assertEqual(spec.required_roles, ("主责", "独立复核"))
            res = ce.evaluate(spec.scenario("方案甲-并行早升级"), method="enumerate")
            self.assertEqual(res.cumulative[2], Fraction(51, 80))
            self.assertEqual(res.cumulative[10], Fraction(209, 240))

    def test_decimal_json_tokens_become_exact_fractions(self):
        raw = {
            "horizon": 3,
            "required_roles": ["primary", "reviewer"],
            "members": {"A": ["primary"], "B": ["reviewer"]},
            "delays": {"A": {"0": "1"}, "B": {"0": "1"}},
            "switches": [{"id": "S", "fault_probability": 0.5,
                          "affects": [["r1", "A"]]}],
            "rounds": [{"name": "r1", "at": 0, "contacts": ["A", "B"]}],
        }
        with tempfile.TemporaryDirectory(dir=ROOT, prefix="ce-io-") as tmp:
            path = Path(tmp) / "dec.json"
            # Write raw JSON with a bare decimal token.
            path.write_text(json.dumps(raw), encoding="utf-8")
            spec = ce.load_spec(path)
            self.assertEqual(spec.switches[0].fault_probability, Fraction(1, 2))
            res = ce.evaluate(spec.scenario())
            self.assertEqual(res.cumulative[0], Fraction(1, 2))

    def test_chinese_alias_keys(self):
        data = {
            "时间窗": 5,
            "目标角色": ["主责", "复核"],
            "members": {"甲": ["主责"], "乙": ["复核"]},
            "默认延迟": {"0": "1"},
            "switches": [{"id": "开", "故障概率": "1/2", "affects": ["r1"]}],
            "rounds": [{"name": "r1", "分钟": 0, "联系人": ["甲", "乙"]}],
        }
        spec = ce.spec_from_dict(data)
        self.assertEqual(spec.horizon, 5)
        self.assertEqual(spec.required_roles, ("主责", "复核"))
        self.assertEqual(spec.default_delay.masses, {0: Fraction(1)})
        self.assertEqual(spec.switches[0].fault_probability, Fraction(1, 2))
        res = ce.evaluate(spec.scenario())
        self.assertEqual(res.cumulative[5], Fraction(1, 2))

    def test_invalid_spec_raises(self):
        with self.assertRaises(ValueError):
            ce.spec_from_dict({"members": {}, "rounds": []})


class TestCLI(unittest.TestCase):
    def _write_demo(self) -> Path:
        tmp = tempfile.mkdtemp(dir=ROOT, prefix="ce-cli-")
        path = Path(tmp) / "spec.json"
        path.write_text(json.dumps(ce.DEMO_SPEC, ensure_ascii=False), encoding="utf-8")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        return path

    def test_demo_command(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["demo"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("合成演示", out)
        self.assertIn("方案甲-并行早升级", out)
        self.assertIn("209/240", out)

    def test_eval_command_json(self):
        path = self._write_demo()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["eval", str(path), "--plan", "方案乙-串行错峰", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["cumulative"]["3"], "19/80")
        self.assertEqual(payload["cumulative"]["10"], "209/240")

    def test_eval_all_plans_human_table(self):
        path = self._write_demo()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["eval", str(path)])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Plan: 方案甲-并行早升级", out)
        self.assertIn("Plan: 方案乙-串行错峰", out)

    def test_compare_command(self):
        path = self._write_demo()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main([
                "compare", str(path),
                "--a", "方案甲-并行早升级", "--b", "方案乙-串行错峰",
                "--method", "enumerate",
            ])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Comparison:", out)
        self.assertIn("winner=tie", out)

    def test_no_command_prints_help(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main([])
        self.assertEqual(rc, 0)
        self.assertIn("usage", buf.getvalue().lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
