"""Randomized differential testing of the two exact engines and an
independent seeded Monte Carlo check of the aggregation."""

import os
import random
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import call_eval as ce  # noqa: E402

ROLES = ("主责", "独立复核")
F = Fraction
SEED = 20261206

DELAY_CHOICES = [
    {"0": "1"},
    {"1": "1"},
    {"2": "1"},
    {"0": "1/2", "1": "1/2"},
    {"1": "1/3", "3": "2/3"},
    {"2": "1/2", "4": "1/2"},
    {"0": "1/4", "2": "3/4"},
]
PROB_CHOICES = ["1/2", "1/3", "1/4", "2/5", "1/10"]


def make_random_scenario(rng: random.Random):
    people = ["A", "B", "C", "D"]
    # Guarantee the role vocabulary is present in the pool.
    members = {
        "A": ["主责"],
        "B": ["独立复核"],
        "C": rng.choice([["主责"], ["主责", "独立复核"]]),
        "D": rng.choice([["独立复核"], ["主责", "独立复核"]]),
    }
    delays = {pid: dict(rng.choice(DELAY_CHOICES)) for pid in people}

    n_rounds = rng.randint(1, 4)
    rounds = []
    for i in range(n_rounds):
        name = f"r{i}"
        at = rng.choice([0, 0, 1, 2, 3, 4, 5, 6])
        contacts = rng.sample(people, rng.randint(1, 2))
        is_backup = i > 0 and rng.random() < 0.5
        if is_backup:
            watch = rng.sample(people, rng.randint(1, 2))
            backup_contact = rng.choice(people)
            rounds.append({
                "name": name, "at": at, "contacts": [backup_contact],
                "backup": {"watch": watch},
            })
        else:
            rounds.append({"name": name, "at": at, "contacts": contacts})

    switches = []
    for s in range(rng.randint(0, 2)):
        targets = []
        for _ in range(rng.randint(1, 3)):
            if rng.random() < 0.4:
                targets.append(["*", rng.choice(people)])
            else:
                rnd = rng.choice(rounds)
                if rnd["contacts"]:
                    targets.append([rnd["name"], rng.choice(rnd["contacts"])])
        switches.append({"id": f"S{s}", "fault_probability": rng.choice(PROB_CHOICES),
                         "affects": targets})

    plan = {"name": f"rand-{rng.randrange(1 << 30)}", "rounds": rounds}
    scn = ce.build_scenario(
        plan, members, delays, switches,
        horizon=10, required_roles=ROLES,
    )
    return scn


class TestRandomDifferential(unittest.TestCase):
    def test_dp_and_enumerate_agree_on_random_scenarios(self):
        rng = random.Random(SEED)
        for case in range(60):
            scn = make_random_scenario(rng)
            dp = ce.evaluate(scn, method="dp")
            en = ce.evaluate(scn, method="enumerate")
            self.assertEqual(
                dp.cumulative, en.cumulative,
                f"case {case} plan={scn.plan.name} rounds={scn.plan.rounds}",
            )
            self.assertEqual(dp.pmf, en.pmf, f"case {case} pmf mismatch")
            # Exact probability accounting.
            total = sum(dp.pmf.values(), F(0))
            self.assertEqual(total, F(1), f"case {case} mass {total}")
            prev = F(0)
            for t in range(11):
                cur = dp.cumulative[t]
                self.assertGreaterEqual(cur, prev)
                self.assertLessEqual(cur, F(1))
                prev = cur
            self.assertEqual(dp.cumulative[10] + dp.pmf["none"], F(1))


class TestMonteCarloCrossCheck(unittest.TestCase):
    def test_sampled_worlds_match_exact_demo_curves(self):
        rng = random.Random(SEED + 1)
        scn = ce.demo_spec().scenario("方案甲-并行早升级")
        exact = ce.evaluate(scn, method="dp")
        n_samples = 20000
        hits = {t: 0 for t in (1, 2, 3, 5, 10)}
        success_any = 0
        pids = scn.contacted_persons()
        for _ in range(n_samples):
            tripped = {
                sw.id: rng.random() < float(sw.fault_probability)
                for sw in scn.switches
            }
            delays = {}
            for pid in pids:
                dist = scn.delay_for(pid)
                r = rng.random()
                acc = 0.0
                chosen = dist.support()[-1]
                for minute, mass in dist.masses.items():
                    acc += float(mass)
                    if r <= acc:
                        chosen = minute
                        break
                delays[pid] = chosen
            minute = ce.simulate_world(scn, tripped, delays)
            if minute is not None:
                success_any += 1
                for t in hits:
                    if minute <= t:
                        hits[t] += 1
        for t, count in hits.items():
            empirical = count / n_samples
            exact_p = float(exact.cumulative[t])
            self.assertAlmostEqual(
                empirical, exact_p, delta=0.025,
                msg=f"t={t}: empirical={empirical:.4f} exact={exact_p:.4f}",
            )
        self.assertAlmostEqual(success_any / n_samples, float(exact.cumulative[10]),
                               delta=0.025)


if __name__ == "__main__":
    unittest.main(verbosity=2)
