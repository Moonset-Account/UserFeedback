"""有限整数域线性求解器的单元测试。

包含：手算用例、边界（单点域、负域、负系数、无解整除）、以及与
``itertools.product`` 全枚举的随机差分对拍，确保可行性判定与最小/最大
优化结果都有独立证据支撑。
"""

import itertools
import random
import unittest

from reverse_accounting.solver import LinearSystem, SolverError


def brute_solutions(domains, equations):
    """全枚举满足所有 (coeff, rhs) 等式的整数赋值。"""

    ranges = [range(lo, hi + 1) for lo, hi in domains]
    sols = []
    for combo in itertools.product(*ranges):
        if all(
            sum(c * combo[i] for i, c in coeff.items()) == rhs
            for coeff, rhs in equations
        ):
            sols.append(dict(enumerate(combo)))
    return sols


class SolverBasicTest(unittest.TestCase):
    def test_single_equation_feasible_and_witness(self):
        s = LinearSystem([(0, 10), (0, 10)])
        s.add_equation({0: 1, 1: 1}, 7, tag="sum")
        ok, witness, bad = s.check_feasible()
        self.assertTrue(ok)
        self.assertEqual(witness[0] + witness[1], 7)
        self.assertEqual(bad, [])

    def test_objective_extremes(self):
        s = LinearSystem([(0, 10), (0, 10)])
        s.add_equation({0: 1, 1: 1}, 7)
        mn, mx, wa, wb = s.optimize({0: 1, 1: -1})
        # x - y 在 x+y=7、x,y∈[0,10] 下范围 [-7, 7]
        self.assertEqual((mn, mx), (-7, 7))
        self.assertEqual(wa[0] - wa[1], -7)
        self.assertEqual(wb[0] - wb[1], 7)

    def test_non_divisible_single_variable_is_infeasible(self):
        s = LinearSystem([(0, 5)])
        s.add_equation({0: 2}, 3, tag="odd")
        ok, _w, bad = s.check_feasible()
        self.assertFalse(ok)
        self.assertEqual(bad, ["odd"])

    def test_zero_equals_nonzero_contradiction(self):
        s = LinearSystem([(0, 3)])
        s.add_equation({}, 1, tag="false")
        ok, _w, bad = s.check_feasible()
        self.assertFalse(ok)
        self.assertEqual(bad, ["false"])

    def test_negative_coefficient_pruning(self):
        s = LinearSystem([(0, 5), (0, 5)])
        s.add_equation({0: -1, 1: 1}, 2)  # y - x = 2
        ok, witness, _ = s.check_feasible()
        self.assertTrue(ok)
        self.assertEqual(witness[1] - witness[0], 2)
        mn, mx, _wa, _wb = s.optimize({0: 1, 1: 1})
        # x+y = 2x+2，x∈[0,3] => [2, 8]
        self.assertEqual((mn, mx), (2, 8))

    def test_negative_domains(self):
        s = LinearSystem([(-5, 5), (-5, 5)])
        s.add_equation({0: 2, 1: 3}, 4)
        mn, mx, wa, wb = s.optimize({0: -1, 1: 1})
        sols = brute_solutions(
            [(-5, 5), (-5, 5)], [({0: 2, 1: 3}, 4)]
        )
        vals = [-a[0] + a[1] for a in sols]
        self.assertEqual((mn, mx), (min(vals), max(vals)))
        self.assertEqual(-wa[0] + wa[1], mn)
        self.assertEqual(-wb[0] + wb[1], mx)

    def test_singleton_domains(self):
        s = LinearSystem([(3, 3), (4, 4)])
        s.add_equation({0: 1, 1: 1}, 7)
        ok, witness, _ = s.check_feasible()
        self.assertTrue(ok)
        self.assertEqual(witness, {0: 3, 1: 4})

    def test_empty_domain_rejected_upfront(self):
        with self.assertRaises(SolverError):
            LinearSystem([(5, 1)])

    def test_no_variables_system(self):
        s = LinearSystem([])
        ok, witness, _ = s.check_feasible()
        self.assertTrue(ok)
        self.assertEqual(witness, {})
        self.assertEqual(s.optimize({}), (0, 0, {}, {}))
        s.add_equation({}, 0)
        self.assertTrue(s.check_feasible()[0])
        s.add_equation({}, 2, tag="bad")
        self.assertFalse(s.check_feasible()[0])

    def test_witnesses_are_feasible_and_attain_extremes(self):
        s = LinearSystem([(1, 6), (-4, 4), (0, 5)])
        s.add_equation({0: 2, 1: -1, 2: 1}, 6)
        s.add_equation({0: 1, 2: 2}, 7)
        mn, mx, wa, wb = s.optimize({0: 3, 1: -2, 2: 1})
        for assign, val in ((wa, mn), (wb, mx)):
            self.assertEqual(2 * assign[0] - assign[1] + assign[2], 6)
            self.assertEqual(assign[0] + 2 * assign[2], 7)
            self.assertEqual(3 * assign[0] - 2 * assign[1] + assign[2], val)

    def test_constant_objective_shortcut_matches_search(self):
        # 目标是等式左端的整数倍 => 可行集上为常数。
        s = LinearSystem([(-3, 4), (-3, 4), (-3, 4)])
        s.add_equation({0: 1, 1: 1, 2: 1}, 5, tag="sum")
        mn, mx, wa, wb = s.optimize({0: 2, 1: 2, 2: 2})
        self.assertEqual((mn, mx), (10, 10))
        # 与独立暴力枚举核对。
        sols = brute_solutions(
            [(-3, 4), (-3, 4), (-3, 4)],
            [({0: 1, 1: 1, 2: 1}, 5)],
        )
        self.assertTrue(sols)
        values = {2 * (a[0] + a[1] + a[2]) for a in sols}
        self.assertEqual(values, {10})
        self.assertEqual(wa, wb)

    def test_shortcut_does_not_fire_for_free_objective(self):
        # 同一条约束下，目标不是左端倍数时端点应不同，走分支定界。
        s = LinearSystem([(0, 5), (0, 5)])
        s.add_equation({0: 1, 1: 1}, 5)
        mn, mx, _wa, _wb = s.optimize({0: 1, 1: -1})
        self.assertEqual((mn, mx), (-5, 5))
        self.assertIsNone(s._constant_objective_value({0: 1, 1: -1}))
        self.assertEqual(
            s._constant_objective_value({0: 3, 1: 3}), 15
        )


class SolverDifferentialTest(unittest.TestCase):
    """与全枚举暴力实现的随机差分对拍。"""

    def test_randomized_against_brute_force(self):
        rng = random.Random(20261130)
        feas_mismatch = opt_mismatch = 0
        trials = 250
        for _ in range(trials):
            n = rng.randint(1, 4)
            domains = [
                (rng.randint(-5, 2), rng.randint(3, 7)) for _ in range(n)
            ]
            system = LinearSystem(domains)
            equations = []
            for _ in range(rng.randint(0, 3)):
                coeff = {
                    i: c
                    for i, c in (
                        (i, rng.randint(-3, 3)) for i in range(n)
                    )
                    if c != 0
                }
                if not coeff:
                    continue
                rhs = rng.randint(-12, 12)
                system.add_equation(coeff, rhs)
                equations.append((coeff, rhs))

            brute = brute_solutions(domains, equations)
            ok, witness, _bad = system.check_feasible()
            self.assertEqual(ok, bool(brute))
            if ok != bool(brute):
                feas_mismatch += 1
                continue
            if not brute:
                continue
            for coeff, rhs in equations:
                self.assertEqual(
                    sum(c * witness[i] for i, c in coeff.items()), rhs
                )

            objective = {
                i: c
                for i, c in ((i, rng.randint(-3, 3)) for i in range(n))
                if c != 0
            }
            mn, mx, wa, wb = system.optimize(objective)
            values = [
                sum(c * combo[i] for i, c in objective.items())
                for combo in brute
            ]
            if (mn, mx) != (min(values), max(values)):
                opt_mismatch += 1
            self.assertEqual((mn, mx), (min(values), max(values)))
            self.assertEqual(
                sum(c * wa[i] for i, c in objective.items()), mn
            )
            self.assertEqual(
                sum(c * wb[i] for i, c in objective.items()), mx
            )
        self.assertEqual((feas_mismatch, opt_mismatch), (0, 0))


if __name__ == "__main__":
    unittest.main()
