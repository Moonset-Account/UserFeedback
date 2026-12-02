"""单表统计可行性、显式零、矛盾统计与“指明哪侧”的测试。"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cardjoin import (  # noqa: E402
    InfeasibleStatsError,
    analyze_join,
    check_table,
    enumerate_instances,
)
import fixtures  # noqa: E402
import oracle  # noqa: E402


class TestFeasibleEnumeration(unittest.TestCase):
    def test_unique_forced_instance(self):
        req = fixtures.exact_three_col_request()
        left_report = check_table(req.left)
        right_report = check_table(req.right)
        self.assertTrue(left_report.feasible)
        self.assertTrue(right_report.feasible)
        self.assertEqual(left_report.solution_count, 1)
        self.assertEqual(right_report.solution_count, 1)
        self.assertEqual(left_report.instances[0].multiplicities, (1, 1, 1))
        self.assertEqual(right_report.instances[0].multiplicities, (1, 1, 1))

    def test_unconstrained_composition_count(self):
        req = fixtures.ambiguous_mirror_request(n=4)
        instances = enumerate_instances(req.left)
        # C(4+2-1, 2-1) = 5
        self.assertEqual(len(instances), 5)
        vectors = {inst.multiplicities for inst in instances}
        self.assertEqual(
            vectors,
            {(0, 4), (1, 3), (2, 2), (3, 1), (4, 0)},
        )

    def test_explicit_zero_forces_pattern_multiplicity_zero(self):
        # N=3, K=3；显式零 (a=A,b=x) 只匹配第 0 个组合 -> m0=0
        from cardjoin import Column, Marginal, TableStats

        table = TableStats(
            name="zero_L",
            total_rows=3,
            columns=(Column("a", ("A", "B")), Column("b", ("x", "y"))),
            allowed_rows=(("A", "x"), ("A", "y"), ("B", "x")),
            marginals=(Marginal(("a", "b"), ("A", "x"), 0),),
        )
        report = check_table(table)
        self.assertTrue(report.feasible)
        for inst in report.instances:
            self.assertEqual(inst.multiplicities[0], 0)
            self.assertEqual(sum(inst.multiplicities), 3)
        # 独立预言机同样只给出 m0=0 的向量
        self.assertEqual(
            oracle.feasible_vectors(table),
            [vec for vec in oracle.compositions(3, 3) if vec[0] == 0
             and oracle.satisfies(table, vec)],
        )

    def test_zero_count_on_absent_key_is_trivially_satisfiable(self):
        table = fixtures.empty_match_infeasible_table()
        # 把那条“匹配为空且 count=1”改成显式零 -> 可行
        from cardjoin import Marginal, TableStats

        fixed = TableStats(
            name="zero_absent",
            total_rows=3,
            columns=table.columns,
            allowed_rows=table.allowed_rows,
            marginals=(Marginal(("a", "b"), ("C", "y"), 0),),
        )
        self.assertTrue(check_table(fixed).feasible)


class TestInfeasibleDiagnosis(unittest.TestCase):
    def test_triangular_contradiction_is_infeasible_and_core_found(self):
        table = fixtures.triangular_infeasible_table("bad")
        report = check_table(table)
        self.assertFalse(report.feasible)
        self.assertEqual(report.solution_count, 0)
        # 删除式 MUS 应保留全部三条互相冲突的单列频数
        core_keys = {m.key for m in report.unsat_core}
        self.assertEqual(
            core_keys,
            {("A",), ("X",), ("Z",)},
        )
        joined = " ".join(report.messages)
        self.assertIn("冲突", joined)

    def test_analyze_names_left_side(self):
        req = fixtures.contradiction_request("left")
        with self.assertRaises(InfeasibleStatsError) as ctx:
            analyze_join(req)
        self.assertEqual(ctx.exception.side, "left")
        self.assertFalse(ctx.exception.report.feasible)
        # 独立预言机同样判定左不可行、右可行
        verdict = oracle.oracle_analyze(req)
        self.assertFalse(verdict["left_feasible"])
        self.assertTrue(verdict["right_feasible"])

    def test_analyze_names_right_side(self):
        req = fixtures.contradiction_request("right")
        with self.assertRaises(InfeasibleStatsError) as ctx:
            analyze_join(req)
        self.assertEqual(ctx.exception.side, "right")
        verdict = oracle.oracle_analyze(req)
        self.assertTrue(verdict["left_feasible"])
        self.assertFalse(verdict["right_feasible"])

    def test_each_marginal_reasonable_but_no_shared_instance(self):
        # 频数键值都在域内、count=1<=N=3，但没有任何允许整行匹配该双列键
        table = fixtures.empty_match_infeasible_table()
        report = check_table(table)
        self.assertFalse(report.feasible)
        self.assertTrue(any("没有任何匹配行" in msg for msg in report.messages))
        with self.assertRaises(InfeasibleStatsError) as ctx:
            analyze_join(fixtures.contradiction_request("left"))  # 另一个场景
        self.assertEqual(ctx.exception.side, "left")

    def test_count_exceeding_total_is_infeasible(self):
        from cardjoin import Column, Marginal, TableStats

        table = TableStats(
            name="too_many",
            total_rows=2,
            columns=(Column("a", ("A", "B")),),
            allowed_rows=(("A",), ("B",)),
            marginals=(Marginal(("a",), ("A",), 5),),  # 单看是整数频数但超过 N
        )
        report = check_table(table)
        self.assertFalse(report.feasible)
        self.assertTrue(any("总行数只有 2" in msg for msg in report.messages))


if __name__ == "__main__":
    unittest.main(verbosity=2)
