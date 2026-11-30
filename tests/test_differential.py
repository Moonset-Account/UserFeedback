"""Differential tests: fast solver vs. independent brute-force oracle."""

import random
import unittest

import evidence_locator as el
from evidence_locator import solver
from tests.reference import pair_ok


def random_case(rng):
    n_sensors = rng.randint(2, 3)
    names = [f"S{i}" for i in range(n_sensors)]
    sensors = []
    for name in names:
        a = rng.randint(-1, 1)
        b = rng.randint(0, 2)
        sensors.append((name, min(a, b), max(a, b)))
    n_pos = rng.randint(1, 3)
    positions = [f"P{i}" for i in range(n_pos)]
    durations = {}
    for p in positions:
        direct = {n: rng.randint(0, 12) for n in names}
        refl = {n: direct[n] + rng.randint(0, 6) for n in names}
        durations[p] = {"direct": direct, "reflection": refl}

    def pulse(label):
        missing = rng.choice(names) if rng.random() < 0.25 else None
        windows = {}
        for n in names:
            if n == missing:
                continue
            lo = rng.randint(0, 40)
            windows[n] = (lo, lo + rng.randint(0, 3))
        return {"windows": windows, "missing_sensor": missing, "label": label}

    return sensors, positions, durations, [pulse("A"), pulse("B")]


class DifferentialTests(unittest.TestCase):
    def test_random_cases_match_oracle(self):
        rng = random.Random(20261201)
        checked = 0
        for _ in range(250):
            sensors, positions, durations, pulses = random_case(rng)
            problem = el.build_problem(sensors, positions, durations, pulses)
            for pos_a in positions:
                for pos_b in positions:
                    fast = solver._find_witness(problem, pos_a, pos_b)
                    ref = pair_ok(problem, pos_a, pos_b)
                    self.assertEqual(
                        fast is not None, ref,
                        msg=(pos_a, pos_b, sensors, positions, durations, pulses),
                    )
                    if fast is not None:
                        el.verify_explanation(problem, fast)
                    checked += 1
        self.assertGreater(checked, 500)

    def test_alone_matches_oracle(self):
        from tests.reference import _alone_ok

        rng = random.Random(4242)
        for _ in range(120):
            sensors, positions, durations, pulses = random_case(rng)
            problem = el.build_problem(sensors, positions, durations, pulses)
            for side, pulse in (("A", problem.pulses[0]), ("B", problem.pulses[1])):
                for pos in positions:
                    fast = solver._find_witness_alone(problem, pulse, pos, side)
                    ref = _alone_ok(problem, pulse, pos)
                    self.assertEqual(
                        fast is not None, ref,
                        msg=(side, pos, sensors, positions, durations, pulses),
                    )
                    if fast is not None:
                        el.verify_explanation(problem, fast)

    def test_status_consistent_with_pair_matrix(self):
        rng = random.Random(777)
        for _ in range(100):
            sensors, positions, durations, pulses = random_case(rng)
            problem = el.build_problem(sensors, positions, durations, pulses)
            analysis = el.analyse(problem)
            feasible = {(p.position_a, p.position_b) for p in analysis.possible_pairs}
            same = any(pa == pb for pa, pb in feasible)
            cross = any(pa != pb for pa, pb in feasible)
            if not feasible:
                self.assertEqual(analysis.status, "contradictory")
            elif same and cross:
                self.assertEqual(analysis.status, "possible")
            elif same and not cross:
                self.assertEqual(analysis.status, "certain")
            else:
                self.assertEqual(analysis.status, "eliminated")


if __name__ == "__main__":
    unittest.main()
