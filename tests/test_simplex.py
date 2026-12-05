"""通用有理单纯形求解器的功能测试（合成小 LP，全离线）。"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capacity.simplex import UnboundedError, solve_tableau  # noqa: E402


def F(value) -> Fraction:
    return Fraction(value)


class SimplexBasicTests(unittest.TestCase):
    def test_single_constraint_share_budget(self):
        # max x + y s.t. x + y <= 1；退化下任选角点，目标恒为 1。
        result = solve_tableau(
            A=[[F(1), F(1)]],
            b=[F(1)],
            c=[F(1), F(1)],
        )
        self.assertEqual(result.objective, F(1))
        self.assertEqual(sum(result.x), F(1))
        for rc in result.reduced_costs:
            self.assertGreaterEqual(rc, 0)

    def test_two_constraints_vertex(self):
        # max 3x + 2y; x + y <= 4, 2x + y <= 5 -> x=1, y=3, z=9。
        result = solve_tableau(
            A=[[F(1), F(1)], [F(2), F(1)]],
            b=[F(4), F(5)],
            c=[F(3), F(2)],
        )
        self.assertEqual(result.x, (F(1), F(3)))
        self.assertEqual(result.objective, F(9))
        # 松弛变量检验数即对偶变量：y1=1, y2=1。
        self.assertEqual(result.reduced_costs[2], F(1))
        self.assertEqual(result.reduced_costs[3], F(1))

    def test_rational_coefficients_exact(self):
        # max 1/2 x + 1/3 y; 1/4 x + 1/6 y <= 1/2 -> x=2, z=1。
        result = solve_tableau(
            A=[[F("1/4"), F("1/6")]],
            b=[F("1/2")],
            c=[F("1/2"), F("1/3")],
        )
        self.assertEqual(result.objective, F(1))
        self.assertEqual(result.x[0], F(2))
        self.assertEqual(result.x[1], F(0))
        self.assertIsInstance(result.objective, Fraction)

    def test_multiple_pivots_interleaving_constraints(self):
        # max 5x + 4y + 3z
        #   x + y + z <= 10
        #   x + 2y + z <= 15
        #   2x + y + 3z <= 20
        # 手工核验角点 (x,y,z)=(10,0,0)：目标 50，三个约束余量 0/5/0。
        result = solve_tableau(
            A=[
                [F(1), F(1), F(1)],
                [F(1), F(2), F(1)],
                [F(2), F(1), F(3)],
            ],
            b=[F(10), F(15), F(20)],
            c=[F(5), F(4), F(3)],
        )
        x, y, z = result.x
        self.assertLessEqual(x + y + z, F(10))
        self.assertLessEqual(x + 2 * y + z, F(15))
        self.assertLessEqual(2 * x + y + 3 * z, F(20))
        self.assertEqual((x, y, z), (F(10), F(0), F(0)))
        self.assertEqual(result.objective, F(50))
        self.assertTrue(all(rc >= 0 for rc in result.reduced_costs))

    def test_unbounded_raises(self):
        # max x + y s.t. 0*x + y <= 1：x 无约束可无限增大。
        with self.assertRaises(UnboundedError):
            solve_tableau(
                A=[[F(0), F(1)]],
                b=[F(1)],
                c=[F(1), F(1)],
            )

    def test_degenerate_bland_terminates(self):
        # 右端含 0 的退化问题，Bland 规则必须有限终止且结果可行。
        result = solve_tableau(
            A=[[F(1), F(0)], [F(1), F(1)]],
            b=[F(0), F(1)],
            c=[F(1), F(1)],
        )
        x, y = result.x
        self.assertLessEqual(x, F(0))
        self.assertLessEqual(x + y, F(1))
        self.assertEqual(result.objective, y)  # x 被压到 0
        self.assertEqual(result.objective, F(1))
        self.assertTrue(all(rc >= 0 for rc in result.reduced_costs))

    def test_negative_rhs_rejected(self):
        with self.assertRaises(ValueError):
            solve_tableau(A=[[F(1)]], b=[F(-1)], c=[F(1)])

    def test_basis_covers_all_rows(self):
        result = solve_tableau(
            A=[[F(2), F(1)], [F(1), F(2)]],
            b=[F(4), F(4)],
            c=[F(1), F(1)],
        )
        self.assertEqual(len(result.basis), 2)
        self.assertEqual(len(set(result.basis)), 2)
        self.assertEqual(result.objective, F("8/3"))


if __name__ == "__main__":
    unittest.main()
