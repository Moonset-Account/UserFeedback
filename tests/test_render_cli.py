"""报告渲染与命令行测试（全部本地临时文件，无网络）。"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from evidence_compare.cli import main as cli_main
from evidence_compare.factory import ambiguity_scenario, comprehensive_scenario
from evidence_compare.matcher import compare
from evidence_compare.render import render_html, render_markdown, report_to_json


def _silent_cli(argv):
    """运行进程内 CLI 并吞掉其 stdout/stderr（CLI 自身输出另有 subprocess 测试）。"""
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        rc = cli_main(argv)
    return rc, buf_out.getvalue(), buf_err.getvalue()


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.amb = compare(ambiguity_scenario())
        cls.ok = compare(comprehensive_scenario())

    def test_markdown_contains_verdict_landings_and_clickable_links(self):
        md = render_markdown(self.amb)
        self.assertIn("比对报告", md)
        self.assertIn("存在分歧", md)
        self.assertIn("D_AMB", md)
        self.assertIn("第2页·第1栏·框X1", md)
        self.assertIn("第3页·第2栏·框Y1", md)
        self.assertIn("notary-evidence://review?", md)
        self.assertIn("page=2", md)
        self.assertIn("box=Y1", md)
        # 两种候选都出现，且有可核对项。
        self.assertIn("候选落点 1", md)
        self.assertIn("候选落点 2", md)
        self.assertIn("逐字拼接", md)

    def test_markdown_infeasible_lists_diagnostics(self):
        from evidence_compare.factory import text_mismatch_scenario

        md = render_markdown(compare(text_mismatch_scenario()))
        self.assertIn("不存在满足全部约束", md)
        self.assertIn("不可行诊断", md)

    def test_html_is_self_contained_and_escaped_and_has_links(self):
        html_text = render_html(self.amb)
        self.assertIn("<!doctype html>", html_text.lower())
        self.assertIn("notary-evidence://review?", html_text)
        self.assertIn("page=2", html_text)
        self.assertIn("box=X1", html_text)
        self.assertIn("id='loc-amb-x'" if "id='loc-amb-x'" in html_text else 'id="loc-amb-x"', html_text)
        # 自包含：不引用外部资源。
        self.assertNotIn("http://", html_text.replace("notary-evidence://", ""))
        self.assertNotIn("https://", html_text)
        # 报告包含两种候选。
        self.assertIn("候选落点 1", html_text)
        self.assertIn("候选落点 2", html_text)

    def test_json_roundtrip(self):
        text = report_to_json(self.ok)
        data = json.loads(text)
        self.assertTrue(data["feasible"])
        self.assertEqual(data["summary"]["determined_count"], 4)
        for attr in data["determined"]:
            self.assertIn("review_url", attr["primary_locator"])


class CliTests(unittest.TestCase):
    def test_cli_compare_writes_reports_and_returns_zero(self):
        scenario = comprehensive_scenario()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            scenario_path = td / "scenario.json"
            scenario_path.write_text(
                json.dumps(scenario.to_dict(), ensure_ascii=False), encoding="utf-8"
            )
            json_path = td / "report.json"
            md_path = td / "report.md"
            html_path = td / "report.html"
            rc, _out, _err = _silent_cli(
                [
                    "compare",
                    str(scenario_path),
                    "--json", str(json_path),
                    "--markdown", str(md_path),
                    "--html", str(html_path),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(json_path.exists())
            self.assertTrue(md_path.exists())
            self.assertTrue(html_path.exists())
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertTrue(data["feasible"])
            self.assertIn("notary-evidence://", md_path.read_text(encoding="utf-8"))
            self.assertIn("notary-evidence://", html_path.read_text(encoding="utf-8"))

    def test_cli_infeasible_returns_one_and_printed_diagnostic(self):
        from evidence_compare.factory import text_mismatch_scenario

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text(
                json.dumps(text_mismatch_scenario().to_dict(), ensure_ascii=False),
                encoding="utf-8",
            )
            rc, out, _err = _silent_cli(["compare", str(p)])
            self.assertEqual(rc, 1)
            # 无输出参数时 CLI 直接打印 Markdown 报告，含不可行诊断。
            self.assertIn("不可行诊断", out)
            self.assertIn("D1", out)

    def test_cli_bad_input_returns_two(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "broken.json"
            p.write_text(json.dumps({"blocks": []}), encoding="utf-8")
            rc, _out, err = _silent_cli(["compare", str(p)])
            self.assertEqual(rc, 2)
            self.assertIn("输入错误", err)

    def test_cli_demo_subcommand(self):
        with tempfile.TemporaryDirectory() as td:
            rc, out, _err = _silent_cli(["demo", "--outdir", td])
            self.assertEqual(rc, 0)
            self.assertIn("feasible=True", out)
            out_dir = Path(td)
            for name in ("demo_scenario.json", "demo_report.json", "demo_report.md", "demo_report.html"):
                self.assertTrue((out_dir / name).exists(), name)

    def test_module_invocation_subprocess(self):
        # 以题面要求的运行方式之一验证 -m 入口可独立工作；输出到受管临时目录。
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(
                [sys.executable, "-m", "evidence_compare.cli", "demo", "--outdir", td],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("feasible=True", proc.stdout)
            self.assertTrue((Path(td) / "demo_report.html").exists())


if __name__ == "__main__":
    unittest.main()
