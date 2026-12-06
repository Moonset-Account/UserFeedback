"""输入归一化、JSON 往返、CLI 与演示脚本的端到端测试。"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from projector_verify import (  # noqa: E402
    Case,
    CaseFormatError,
    PeriodRange,
    Segment,
    load_case,
)
from projector_verify.cli import main as cli_main  # noqa: E402
from projector_verify.model import case_from_dict, dump_case  # noqa: E402

EXAMPLE = ROOT / "examples" / "case_alias.json"
DEMO = ROOT / "scripts" / "run_demo.py"


class InputNormalizationTests(unittest.TestCase):
    def test_flexible_keys_and_chinese_labels(self):
        data = {
            "name": "中文案件",
            "period_range": [10, 20],
            "segments": [
                {
                    "name": "段一",
                    "rows": [
                        {"时间": 1, "明暗": "亮"},  # 未知键应报错而非静默
                    ],
                }
            ],
        }
        with self.assertRaises(CaseFormatError):
            case_from_dict(data)

        data = {
            "period_range": {"lo": 10, "hi": 20},  # 不支持的 dict 区间
            "segments": [],
        }
        with self.assertRaises(CaseFormatError):
            case_from_dict(data)

        good = {
            "period_range": [10, 20],
            "segments": [
                {
                    "name": "段一",
                    "rows": [
                        {"t": 8, "y": "亮"},
                        {"time_us": 9, "bright": "暗"},
                        {"timestamp": 10, "label": 1},
                        {"time": 11, "observation": 0, "occluded": "遮挡"},
                    ],
                }
            ],
            "calibration": {
                "name": "标定片",
                "rows": [
                    {"time_us": 8, "bright": True},
                    {"time_us": 9, "bright": False},
                ],
            },
        }
        case = case_from_dict(good)
        self.assertEqual(case.period_range.lo, 10)
        self.assertEqual(case.period_range.hi, 20)
        seg = case.segments[0]
        self.assertEqual([r.time_us for r in seg.rows], [8, 9, 10, 11])
        self.assertEqual([r.bright for r in seg.rows], [True, False, True, False])
        self.assertEqual(seg.rows[3].occluded, True)
        self.assertIsNotNone(case.calibration)

    def test_json_round_trip_and_example_file(self):
        case = load_case(EXAMPLE)
        self.assertEqual(case.name, "example_period_alias")
        self.assertEqual((case.period_range.lo, case.period_range.hi), (8, 24))
        self.assertEqual(case.beat_bounds.lo, 1)
        self.assertEqual(case.beat_bounds.hi, 12)
        self.assertEqual(len(case.datasets()), 3)
        # 示例 clip_a 有 1 行遮挡
        self.assertEqual(case.segments[0].count_occluded(), 1)
        self.assertEqual(case.segments[0].count_judged(), 5)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "roundtrip.json"
            dump_case(case, out)
            reloaded = load_case(out)
            self.assertEqual(
                [s.name for s in reloaded.datasets()],
                [s.name for s in case.datasets()],
            )
            self.assertEqual(
                [[r.to_dict() for r in s.rows] for s in reloaded.datasets()],
                [[r.to_dict() for r in s.rows] for s in case.datasets()],
            )

    def test_missing_file_is_format_error(self):
        with self.assertRaises(CaseFormatError):
            load_case(ROOT / "does_not_exist.json")

    def test_default_beat_bounds_json_round_trip(self):
        """默认拍数范围序列化为 [1, null]，重载后 hi=None 且可正常校验。"""
        from projector_verify import verify_case

        case = Case(
            name="default_beats",
            period_range=PeriodRange(9, 12),
            segments=[Segment.from_arrays(
                "s", [8, 9, 10, 11, 12],
                [True, True, True, False, False])],
        )
        self.assertIsNone(case.beat_bounds.hi)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "default_beats.json"
            dump_case(case, path)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["beat_range"], [1, None])
            reloaded = load_case(path)
            self.assertIsNone(reloaded.beat_bounds.hi)
            self.assertEqual(
                {(c.period, c.beats) for c in verify_case(reloaded).candidates},
                {(c.period, c.beats) for c in verify_case(case).candidates},
            )


class CliTests(unittest.TestCase):
    def test_verify_json_main(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["verify", str(EXAMPLE), "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["schema"], "projector-verify/1")
        self.assertGreater(payload["candidate_count"], 0)
        ids = {c["candidate_id"] for c in payload["candidates"]}
        self.assertIn("P10-K3", ids)
        self.assertIn("P20-K3", ids)
        self.assertEqual(payload["verdict"]["status"], "explained_ambiguous")
        group = payload["equivalence_groups"][0]
        self.assertIn(10, group["periods_us"])
        self.assertIn(20, group["periods_us"])

    def test_verify_text_main_and_out_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.txt"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_main([
                    "verify", str(EXAMPLE), "--out", str(out),
                ])
            self.assertEqual(rc, 0)
            text = buf.getvalue()
            self.assertIn("判定状态: explained_ambiguous", text)
            self.assertIn("P10-K3", text)  # 前 15 个候选包含它
            self.assertTrue(out.exists())
            self.assertIn("候选共", out.read_text(encoding="utf-8"))

    def test_inspect_json_main_with_phase_override(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main([
                "inspect", str(EXAMPLE), "--candidate", "P10-K3", "--json",
            ])
        self.assertEqual(rc, 0)
        view = json.loads(buf.getvalue())
        self.assertEqual(view["candidate"]["candidate_id"], "P10-K3")
        self.assertEqual(len(view["segments"]), 3)
        for seg in view["segments"]:
            self.assertEqual(seg["feasible_phases"], [8])
            self.assertEqual(seg["selected_phase"], 8)
            judged = [r for r in seg["rows"] if not r["occluded"]]
            self.assertTrue(judged)
            self.assertTrue(all(r["match"] is True for r in judged))

        # 非法相位覆盖 -> 退出码 2
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc_bad = cli_main([
                "inspect", str(EXAMPLE), "--candidate", "P10-K3",
                "--phase", "clip_a=7", "--json",
            ])
        self.assertEqual(rc_bad, 2)
        self.assertIn("不在候选", err.getvalue())

    def test_cli_subprocess_module_entry(self):
        proc = subprocess.run(
            [sys.executable, "-m", "projector_verify.cli",
             "verify", str(EXAMPLE), "--json"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIn("P20-K3", {c["candidate_id"] for c in payload["candidates"]})

    def test_demo_script_subprocess(self):
        proc = subprocess.run(
            [sys.executable, str(DEMO)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout[-2000:])
        self.assertIn("全部演示场景断言通过", proc.stdout)
        self.assertIn("PASS", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
