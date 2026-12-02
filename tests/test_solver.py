"""DPLL 求解器本身的单元测试（直接构造子句，不经过业务编码）。"""

from __future__ import annotations

import unittest

from supplychain.solver import NoSolution, Problem, dpll

from tests._helpers import base_input


class DpllDirectTest(unittest.TestCase):
    def test_empty_clauses_returns_assignment(self) -> None:
        # 没有任何子句：任意赋值都满足，返回包含 0 个变量的赋值
        result = dpll((), 0, {})
        self.assertEqual(result, {})

    def test_unit_clauses_forced(self) -> None:
        # x0 必须为真，x1 必须为假
        clauses = (frozenset({1}), frozenset({-2}))
        result = dpll(clauses, 2, {})
        self.assertIsNotNone(result)
        self.assertTrue(result[0])
        self.assertFalse(result[1])

    def test_conflicting_unit_clauses_unsat(self) -> None:
        clauses = (frozenset({1}), frozenset({-1}))
        self.assertIsNone(dpll(clauses, 1, {}))

    def test_pure_literal_satisfied(self) -> None:
        # x0 只以正文字出现，可取真满足全部子句
        clauses = (frozenset({1, 2}), frozenset({1, -2}))
        result = dpll(clauses, 2, {})
        self.assertIsNotNone(result)
        self.assertTrue(result[0])

    def test_exactly_one_encoding(self) -> None:
        # 三变量恰好选一：至少一子句 + 两两互斥
        clauses = [frozenset({1, 2, 3})]
        for i in range(1, 4):
            for j in range(i + 1, 4):
                clauses.append(frozenset({-i, -j}))
        result = dpll(tuple(clauses), 3, {})
        self.assertIsNotNone(result)
        self.assertEqual(sum(result.values()), 1)

    def test_problem_solve_raises_on_unsat(self) -> None:
        from supplychain import AuditModel

        data = base_input()
        data["forbidden_obligations"] = ["copyleft", "patent_grant"]
        model = AuditModel.from_dict(data)
        problem = Problem.build(model)
        with self.assertRaises(NoSolution):
            problem.solve()


if __name__ == "__main__":
    unittest.main()
