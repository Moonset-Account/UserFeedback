"""CLI 端到端、状态上限（未穷举如实标注）与十条变更穷举核验。"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from isolation_acceptance import parse_plan, verify_plan
from isolation_acceptance.cli import format_text_report
from isolation_acceptance.engine import explain_sequence

from helpers import batch, make_plan, step

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def _run_cli(*extra_args: str) -> subprocess.CompletedProcess:
    # -I 隔离模式忽略 PYTHONPATH；直接以脚本方式运行，CLI 内部会把工作区根
    # 注入 sys.path 以定位本地 isolation_acceptance 包。
    cli_script = ROOT / "isolation_acceptance" / "cli.py"
    return subprocess.run(
        [sys.executable, "-I", str(cli_script), *extra_args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


class CliTests(unittest.TestCase):
    def test_cli_satisfied_plan_exit_zero(self):
        fixture = FIXTURES / "safe_plan.json"
        proc = _run_cli(str(fixture))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "satisfied")
        self.assertTrue(payload["exhausted"])

    def test_cli_anomaly_plan_exit_one_and_phases(self):
        fixture = FIXTURES / "anomaly_plan.json"
        proc = _run_cli(str(fixture), "--phases")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "anomaly")
        self.assertTrue(payload["anomaly"]["affected_constraints"])
        # 分阶段重放：初始无违反，最终阶段有违反。
        phases = payload["phase_replay"]
        self.assertEqual(phases[0]["violations"], [])
        self.assertTrue(phases[-1]["violations"])

    def test_cli_invalid_plan_exit_two(self):
        fixture = FIXTURES / "invalid_plan.json"
        proc = _run_cli(str(fixture))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("输入计划不合法", proc.stderr)


class StateCapTests(unittest.TestCase):
    def test_text_report_contains_anomaly_and_constraint(self):
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B"), ("B", "C")],
            constraints=[("iso-c-a", "forbid", "C", "A")],
            batches=[batch("b1", [step("s1", "enable", "C", "A")])],
        )
        result = verify_plan(parse_plan(data))
        report = format_text_report(result, parse_plan(data))
        self.assertIn("验收结论: anomaly", report)
        self.assertIn("iso-c-a", report)
        self.assertIn("最短异常序列", report)

    def test_state_cap_marks_inconclusive_without_false_satisfied(self):
        # 两步同批计划本身安全，但把状态上限定为 1：连首个后继状态都无法登记，
        # 必须如实返回 inconclusive，而不是 satisfied。
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[("iso-b-a", "forbid", "B", "A")],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "disable", "A", "B"),
                        step("s2", "enable", "B", "A"),
                    ],
                )
            ],
        )
        result = verify_plan(parse_plan(data), state_cap=1)
        self.assertEqual(result.status, "inconclusive")
        self.assertFalse(result.exhausted)
        self.assertTrue(any(s.cap_reached for s in result.scenarios))

    def test_explain_sequence_replays_edges_and_violations(self):
        # 初始 A->B->C，隔离 C->A 成立（C 无出边）；s1 启用 C->A 破坏隔离。
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B"), ("B", "C")],
            constraints=[("iso-c-a", "forbid", "C", "A")],
            batches=[batch("b1", [step("s1", "enable", "C", "A")])],
        )
        plan = parse_plan(data)
        result = verify_plan(plan)
        self.assertEqual(result.status, "anomaly")
        phases = explain_sequence(plan, result.anomaly.sequence)
        self.assertEqual(len(phases), 3)  # 初始 + 派发 + 完成
        self.assertEqual(
            phases[-1]["active_edges"],
            [["A", "B"], ["B", "C"], ["C", "A"]],
        )
        self.assertEqual(phases[-1]["violations"][0]["id"], "iso-c-a")
        # 派发事件不改动边：第 1 阶段（派发后）边集合与初始一致且无违反。
        self.assertEqual(phases[1]["active_edges"], phases[0]["active_edges"])
        self.assertEqual(phases[1]["violations"], [])


class TenStepExhaustiveTests(unittest.TestCase):
    def test_ten_steps_chain_is_fully_exhausted(self):
        # 十条以内变更穷举核验：10 个步骤，每批一个、严格回执链。
        # 初始主干链 Z0->Z1->...->Z9->T 保证弱连通与 allow Z0->T；
        # 每个步骤启用一条 Zi->T 的汇入边（Z9->T 已存在，故 s9 改为 Z9->T 之外
        # 的新汇点边不可行——这里让 s9 启用 Z8->T，其余 s_i 启用 Zi->T）。
        # T 无任何出边，隔离 T->Z0 在任意阶段恒成立，且不改变主干连通。
        zones = ["T", "Z0", "Z1", "Z2", "Z3", "Z4", "Z5", "Z6", "Z7", "Z8", "Z9"]
        edges = [(f"Z{i}", f"Z{i + 1}") for i in range(9)] + [("Z9", "T")]

        batches = []
        for i in range(9):
            sid = f"s{i}"
            batches.append(
                batch(
                    f"b{i}",
                    [step(sid, "enable", f"Z{i}", "T")],
                    requires=[f"s{i - 1}"] if i > 0 else None,
                )
            )
        # s9 操作一条独立边 Z9->Z0（主干之外的新回边之外的安全边）：
        # 选 Z9->Z8 方向不会给 T 增加出边，隔离 T->Z0 仍恒成立。
        batches.append(
            batch(
                "b9",
                [step("s9", "enable", "Z9", "Z8")],
                requires=["s8"],
            )
        )
        data = make_plan(
            zones=zones,
            edges=edges,
            constraints=[
                ("allow-z0-t", "allow", "Z0", "T"),
                ("iso-t-z0", "forbid", "T", "Z0"),
            ],
            batches=batches,
        )
        plan = parse_plan(data)
        self.assertEqual(plan.step_count, 10)
        result = verify_plan(plan)
        self.assertEqual(result.status, "satisfied")
        self.assertTrue(result.exhausted)
        # 11 个场景（success + 10 个单步失败）全部穷举。
        self.assertEqual(len(result.scenarios), 11)
        self.assertTrue(all(not s.cap_reached for s in result.scenarios))
        # 严格链下成功路径只有唯一线性化：每批派发+完成，共 20 个事件。
        success = next(s for s in result.scenarios if s.scenario == "success")
        self.assertEqual(len(success.representative_path), 20)
        # 单步失败场景：失败步骤无成功回执，其后批次（本计划无）不再派发。
        failure_late = next(s for s in result.scenarios if s.scenario == "failure:s9")
        # s0..s8 正常完成（9 步 × 2 事件 = 18）+ b9 派发 + FAIL：共 20 个事件，无 OK:s9。
        self.assertEqual(len(failure_late.representative_path), 20)
        self.assertIn("D:b9", failure_late.representative_path)
        self.assertIn("FAIL:s9", failure_late.representative_path)
        self.assertNotIn("OK:s9", failure_late.representative_path)

        # 更早的失败（s5）：s6..s9 的批次全部缺回执，路径明显更短。
        failure_mid = next(s for s in result.scenarios if s.scenario == "failure:s5")
        self.assertLess(len(failure_mid.representative_path), 20)
        self.assertNotIn("D:b6", failure_mid.representative_path)


if __name__ == "__main__":
    unittest.main()
