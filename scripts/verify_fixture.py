"""Independent optimality witness for the frozen 24-carrier fixture.

Uses a plain integer-capacity knapsack DP (different algorithm from the
Pareto label DP) and a standalone constraint checker.  The fixture has no
bands and D=100 is vacuous (max possible adjacent diff is 10), so ignoring
adjacency in this oracle is sound.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from line_configurator.demo import build_counterexample, EXPECTED_EXACT_LEVELS
from line_configurator.solver import solve_exact
from line_configurator.greedy import greedy_run


def standalone_check(problem, levels):
    n = problem.n
    power = 0
    band = [0] * len(problem.bands)
    for i, lv in enumerate(levels):
        c = problem.carriers[i]
        if c.masked:
            assert lv == 0, "masked carrier must be 0"
        p = c.table.power(lv)
        power += p
        for bk in problem.carrier_band_membership[i]:
            band[bk] += p
    assert power <= problem.total_power, (power, problem.total_power)
    for k, b in enumerate(problem.bands):
        assert band[k] <= b.power_limit
    for i, j in problem.active_edges:
        assert abs(levels[i] - levels[j]) <= problem.max_level_diff
    return power, tuple(band)


def dense_int_oracle(problem):
    B = int(problem.total_power)
    # dp[p] = max bits attainable with exactly p power used
    dp = [-1] * (B + 1)
    dp[0] = 0
    for car in problem.carriers:
        ndp = [-1] * (B + 1)
        choices = (0,) if car.masked else car.table.levels
        for used in range(B + 1):
            if dp[used] < 0:
                continue
            for lv in choices:
                p = int(car.table.power(lv))
                if used + p <= B:
                    cand = dp[used] + lv
                    if cand > ndp[used + p]:
                        ndp[used + p] = cand
        dp = ndp
    max_bits = max(dp)
    min_power = min(p for p, v in enumerate(dp) if v == max_bits)
    return max_bits, min_power


if __name__ == "__main__":
    p = build_counterexample()
    ex = solve_exact(p)
    g = greedy_run(p).solution
    op, ob = standalone_check(p, ex.levels)
    gp, gb = standalone_check(p, g.levels)
    mb, mp = dense_int_oracle(p)
    print("problem:", p)
    print("exact:", ex.bits, ex.power, ex.levels)
    print("standalone exact power:", op, ob)
    print("greedy:", g.bits, g.power, g.levels)
    print("standalone greedy power:", gp, gb)
    print("dense integer oracle max_bits/min_power:", mb, mp)
    print("expected exact vec:", EXPECTED_EXACT_LEVELS)
    assert (mb, mp) == (ex.bits, ex.power) == (73, 394)
    assert ex.levels == EXPECTED_EXACT_LEVELS
    assert (g.bits, g.power) == (65, 389)
    print("ALL WITNESS ASSERTIONS PASSED")
