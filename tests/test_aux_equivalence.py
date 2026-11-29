"""The implied difference ("aux") constraints must never change the solution
set -- they only strengthen propagation.  This test cross-checks both models
on random small scenarios generated from true masses with optional offsets."""

import random
import unittest

from evidence_recon import Scale, Tare, check
from evidence_recon.build import build_model
from evidence_recon.solver import is_feasible

from helpers import BoxPlan, scenario


def _random_scenario(rng):
    scale = Scale("S1", ((rng.randint(-3, 0), rng.randint(0, 3)),), rng.choice([1, 1, 2]))
    tare_mass = rng.randint(0, 20)
    tare = Tare("T1", "BOX", mass=tare_mass)
    n_items = rng.randint(1, 4)
    items = [f"I{i}" for i in range(n_items)]
    masses = {it: rng.randint(1, 40) for it in items}
    p = BoxPlan("BOX", "S1", tare, initial_members=tuple(items))
    bias = 0
    p.weigh("W0", scale, masses, bias=bias)
    # a random number of out/in excursions
    for j in range(rng.randint(0, 3)):
        it = rng.choice(items)
        p.out(f"O{j}", it)
        p.weigh(f"WA{j}", scale, masses, bias=bias)
        p.back(f"B{j}", it)
        off = rng.choice([0, 0, 0, rng.randint(-5, 5)])
        p.weigh(f"WB{j}", scale, masses, bias=bias, offset=off)
    chain, _ = p.build()
    return scenario([scale], [tare], [chain])


class AuxConstraintEquivalenceTests(unittest.TestCase):
    def test_aux_never_changes_feasibility(self):
        rng = random.Random(20261130)
        for _ in range(200):
            sc = _random_scenario(rng)
            model = build_model(sc)
            without_aux = is_feasible(model.domains, list(model.constraints))
            with_aux = is_feasible(model.domains, model.all_constraints())
            self.assertEqual(
                without_aux, with_aux,
                msg="aux constraints changed the solution set",
            )
            self.assertEqual(check(sc).feasible, without_aux)

    def test_aux_never_changes_split_model(self):
        # In the split model an item has two masses; the implied-difference
        # construction must still be sound there.
        rng = random.Random(7)
        tested = 0
        for _ in range(120):
            sc = _random_scenario(rng)
            chain = sc.chains[0]
            for j in range(len(chain.legs) // 2):
                item = chain.legs[2 * j].item_id
                if chain.legs[2 * j].direction != "OUT":
                    continue
                in_idx = 2 * j + 1
                if in_idx >= len(chain.legs):
                    continue
                if chain.legs[in_idx].item_id != item:
                    continue
                split = build_model(sc, split=(item, 2 * j, in_idx))
                a = is_feasible(split.domains, list(split.constraints))
                b = is_feasible(split.domains, split.all_constraints())
                self.assertEqual(a, b, msg=f"split aux changed model for {item}")
                tested += 1
        self.assertGreater(tested, 0)


if __name__ == "__main__":
    unittest.main()
