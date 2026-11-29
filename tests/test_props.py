"""Property-style and stress tests: the engine must agree with brute force
on small models, and must scale to non-trivial record sets."""

import itertools
import time
import unittest

from evidence_recon import Scale, Tare, check, evaluate_event, find_solution
from evidence_recon.build import build_model
from evidence_recon.solver import Constraint, is_feasible, value_range

from helpers import BoxPlan, exact_scale, scenario


class BruteForceAgreementTests(unittest.TestCase):
    """Compare the solver's answers with exhaustive enumeration on tiny sets."""

    def test_feasibility_matches_bruteforce(self):
        dom = {"x": ((0, 6),), "y": ((0, 6),)}
        cons_pool = [
            Constraint((("x", 1), ("y", 1)), 4, 5),
            Constraint((("x", 1), ("y", -1)), -2, 0),
            Constraint((("x", 1),), 1, 3),
        ]
        for r in range(1, len(cons_pool) + 1):
            for subset in itertools.combinations(cons_pool, r):
                brute = any(
                    all(c.lo <= sum(coef * {"x": x, "y": y}[n]
                                    for n, coef in c.terms) <= c.hi
                        for c in subset)
                    for x in range(7) for y in range(7)
                )
                self.assertEqual(is_feasible(dom, list(subset)), brute,
                                 msg=f"subset {subset}")

    def test_value_range_matches_bruteforce(self):
        dom = {"x": ((-2, 5), (8, 9)), "y": ((0, 4),)}
        cons = [Constraint((("x", 1), ("y", 1)), 3, 9)]
        xs = [v for lo, hi in dom["x"] for v in range(lo, hi + 1)]
        ys = list(range(0, 5))
        ok = [(x, y) for x in xs for y in ys if 3 <= x + y <= 9]
        self.assertTrue(ok)
        expr = {"x": 2, "y": -1}
        vals = [2 * x - y for x, y in ok]
        self.assertEqual(value_range(dom, cons, expr), (min(vals), max(vals)))


class ScalingTests(unittest.TestCase):
    def test_many_items_one_chain(self):
        # Twelve items, four disjoint out-and-back excursions, exact scale.
        items = [f"I{i}" for i in range(12)]
        masses = {f"I{i}": 5 + 4 * i for i in range(12)}
        scale = exact_scale()
        tare = Tare("T1", "BOX", mass=100)
        p = BoxPlan("BOX", "S1", tare, initial_members=tuple(items))
        p.weigh("W0", scale, masses)
        for j, it in enumerate(["I0", "I5", "I9"]):
            p.out(f"O{j}", it)
            p.weigh(f"WA{j}", scale, masses)
            p.back(f"B{j}", it)
            p.weigh(f"WB{j}", scale, masses)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        t0 = time.time()
        self.assertTrue(check(sc).feasible)
        v = evaluate_event(sc, "BOX", "I5", "O1", "B1")
        elapsed = time.time() - t0
        self.assertEqual(v.status, "IMPOSSIBLE")
        self.assertLess(elapsed, 5.0)

    def test_conflict_search_is_fast_enough(self):
        # A larger set with one injected contradiction.
        items = [f"I{i}" for i in range(10)]
        masses = {f"I{i}": 3 + 2 * i for i in range(10)}
        scale = exact_scale()
        tare = Tare("T1", "BOX", mass=50)
        p = BoxPlan("BOX", "S1", tare, initial_members=tuple(items))
        p.weigh("W0", scale, masses)
        for j in range(5):
            p.out(f"O{j}", f"I{j}")
            p.weigh(f"WA{j}", scale, masses)
            p.back(f"B{j}", f"I{j}")
            off = 40 if j == 4 else 0
            p.weigh(f"WB{j}", scale, masses, offset=off)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        t0 = time.time()
        rep = check(sc)
        elapsed = time.time() - t0
        self.assertFalse(rep.feasible)
        self.assertLess(elapsed, 10.0)
        self.assertTrue(rep.minimal_core)
        # Every member of the core is individually feasible.
        self.assertTrue(rep.core_individually_explainable)


class PrecisionInteractionTests(unittest.TestCase):
    def test_precision_plus_bias_keeps_event_decidable(self):
        # The shared scale bias cancels between the two readings, so only the
        # display precision widens the delta: precision 2 gives +/-1 residue
        # per reading, so a nominal 2-unit change spans [0, 4].
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 50, "B": 20}
        scale = Scale("S1", ((-1, 1),), 2)
        p = BoxPlan("BOX", "S1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses, bias=0)
        p.out("L1", "A")
        p.weigh("W1", scale, masses, bias=0)
        p.back("L2", "A")
        p.weigh("W2", scale, masses, bias=0, offset=2)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertTrue(check(sc).feasible)
        v = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, "POSSIBLE")
        self.assertEqual(v.delta_range, (0, 4))

    def test_delta_is_invariant_to_shared_scale_bias(self):
        # A single item leaving and returning into identical surroundings has
        # delta == R_in - R_before exactly: the tare, the other items and the
        # shared scale bias all cancel, whatever the bias allowance is.  A
        # clean return therefore pins delta to 0 even with a wide bias range.
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 50, "B": 20}
        scale = Scale("S1", ((-9, 9),), 1)  # wide bias allowance
        p = BoxPlan("BOX", "S1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses, bias=0)
        p.out("L1", "A")
        p.weigh("W1", scale, masses, bias=0)
        p.back("L2", "A")
        p.weigh("W2", scale, masses, bias=0)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertTrue(check(sc).feasible)
        v = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, "IMPOSSIBLE")
        self.assertEqual(v.delta_range, (0, 0))

    def test_real_change_survives_wide_bias_allowance(self):
        # Same setup but the return is 4 units heavy; because the bias cancels
        # the change is NECESSARY and exactly 4, not blurred by the allowance.
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 50, "B": 20}
        scale = Scale("S1", ((-9, 9),), 1)
        p = BoxPlan("BOX", "S1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses, bias=0)
        p.out("L1", "A")
        p.weigh("W1", scale, masses, bias=0)
        p.back("L2", "A")
        p.weigh("W2", scale, masses, bias=0, offset=4)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertFalse(check(sc).feasible)  # conserved model must fail
        v = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, "NECESSARY")
        self.assertEqual(v.delta_range, (4, 4))


if __name__ == "__main__":
    unittest.main()
