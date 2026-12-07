import unittest

from fusion import solver


class SolveTest(unittest.TestCase):
    def assertVecAlmostEqual(self, got, want, places=7):
        self.assertEqual(len(got), len(want))
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places=places)

    def test_leaf_level_observations_fit_exactly(self):
        rows = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        x = solver.solve(rows, [0.5, 0.3, 0.2], [1.0, 1.0, 1.0], 3)
        self.assertVecAlmostEqual(x, [0.5, 0.3, 0.2])

    def test_weights_shift_the_optimum(self):
        # min 3*(xa-0.8)^2 + 1*(xa-0.2)^2  ->  xa = (3*0.8 + 0.2)/4 = 0.65
        rows = [[1, 0], [1, 0]]
        x = solver.solve(rows, [0.8, 0.2], [3.0, 1.0], 2)
        self.assertVecAlmostEqual(x, [0.65, 0.35])

    def test_parent_observation_only_pins_subtree_sum(self):
        rows = [[1, 1, 0], [0, 0, 1]]
        x = solver.solve(rows, [0.6, 0.4], [1.0, 1.0], 3)
        self.assertAlmostEqual(x[0] + x[1], 0.6, places=7)
        self.assertAlmostEqual(x[2], 0.4, places=7)

    def test_unreported_class_is_not_a_zero_observation(self):
        # Only "a: 0.5" observed.  If the unreported classes were treated as
        # zero observations the solver would drive xb, xc to 0; instead they
        # stay free and share the remaining 0.5.
        x = solver.solve([[1, 0, 0]], [0.5], [1.0], 3)
        self.assertAlmostEqual(x[0], 0.5, places=7)
        self.assertAlmostEqual(x[1] + x[2], 0.5, places=7)

    def test_mixed_granularity_two_models(self):
        # model 1 (leaf level): a .5, b .3, c .2
        # model 2 (parent level): {a,b} .9, c .1
        # exact hand-derived optimum: (37/70, 23/70, 1/7)
        rows = [
            [1, 0, 0],
            [0, 1, 0],
            [0, 0, 1],
            [1, 1, 0],
            [0, 0, 1],
        ]
        x = solver.solve(rows, [0.5, 0.3, 0.2, 0.9, 0.1], [1.0] * 5, 3)
        self.assertVecAlmostEqual(x, [37 / 70, 23 / 70, 1 / 7])

    def test_non_negativity_binding(self):
        # Unconstrained equality solution would be (1.2, -0.2).
        x = solver.solve([[1, 0], [0, 1]], [1.2, -0.2], [1.0, 1.0], 2)
        self.assertVecAlmostEqual(x, [1.0, 0.0])

    def test_no_observations_gives_feasible_point(self):
        x = solver.solve([], [], [], 3)
        self.assertAlmostEqual(sum(x), 1.0, places=9)
        self.assertTrue(all(v >= 0.0 for v in x))

    def test_single_leaf(self):
        self.assertEqual(solver.solve([], [], [], 1), [1.0])


class RangesTest(unittest.TestCase):
    def test_unique_solution_has_point_ranges(self):
        rows = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        w = [1.0, 1.0, 1.0]
        x = solver.solve(rows, [0.5, 0.3, 0.2], w, 3)
        rng = solver.ranges(rows, [0.5, 0.3, 0.2], w, x, 3)
        for (lo, hi), v in zip(rng, [0.5, 0.3, 0.2]):
            self.assertAlmostEqual(lo, v, places=6)
            self.assertAlmostEqual(hi, v, places=6)

    def test_parent_observation_leaves_split_free(self):
        rows = [[1, 1, 0], [0, 0, 1]]
        t = [0.6, 0.4]
        w = [1.0, 1.0]
        x = solver.solve(rows, t, w, 3)
        rng = solver.ranges(rows, t, w, x, 3)
        self.assertAlmostEqual(rng[0][0], 0.0, places=6)
        self.assertAlmostEqual(rng[0][1], 0.6, places=6)
        self.assertAlmostEqual(rng[1][0], 0.0, places=6)
        self.assertAlmostEqual(rng[1][1], 0.6, places=6)
        self.assertAlmostEqual(rng[2][0], 0.4, places=6)
        self.assertAlmostEqual(rng[2][1], 0.4, places=6)

    def test_unreported_class_range_reaches_remaining_mass(self):
        rows = [[1, 0, 0]]
        t = [0.5]
        w = [1.0]
        x = solver.solve(rows, t, w, 3)
        rng = solver.ranges(rows, t, w, x, 3)
        self.assertAlmostEqual(rng[0][0], 0.5, places=6)
        self.assertAlmostEqual(rng[0][1], 0.5, places=6)
        # Missing classes range over the whole remaining mass, not pinned to 0.
        self.assertAlmostEqual(rng[1][0], 0.0, places=6)
        self.assertAlmostEqual(rng[1][1], 0.5, places=6)
        self.assertAlmostEqual(rng[2][0], 0.0, places=6)
        self.assertAlmostEqual(rng[2][1], 0.5, places=6)

    def test_no_observations_full_simplex_range(self):
        x = solver.solve([], [], [], 3)
        rng = solver.ranges([], [], [], x, 3)
        for lo, hi in rng:
            self.assertAlmostEqual(lo, 0.0, places=6)
            self.assertAlmostEqual(hi, 1.0, places=6)

    def test_mixed_granularity_is_unique(self):
        rows = [
            [1, 0, 0],
            [0, 1, 0],
            [0, 0, 1],
            [1, 1, 0],
            [0, 0, 1],
        ]
        t = [0.5, 0.3, 0.2, 0.9, 0.1]
        w = [1.0] * 5
        x = solver.solve(rows, t, w, 3)
        rng = solver.ranges(rows, t, w, x, 3)
        for (lo, hi), v in zip(rng, [37 / 70, 23 / 70, 1 / 7]):
            self.assertAlmostEqual(lo, v, places=6)
            self.assertAlmostEqual(hi, v, places=6)


if __name__ == "__main__":
    unittest.main()
