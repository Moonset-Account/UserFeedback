"""Shared helpers for the line_configurator test-suite.

This module is not named ``test_*.py`` so unittest discovery does not collect
it as a test module.
"""

from __future__ import annotations

import os
import sys
import random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (ROOT, TEST_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from line_configurator import (  # noqa: E402
    Band,
    Carrier,
    ConfigProblem,
    PowerTable,
    Solution,
)
from line_configurator.solver import (  # noqa: E402
    solve_bruteforce,
    solve_pareto,
    solve_sparse,
)


def assert_feasible(problem: ConfigProblem, sol: Solution) -> None:
    """Independently validate every constraint of a returned solution."""
    assert len(sol.levels) == problem.n
    power = 0
    band_power = [0] * len(problem.bands)
    for i, level in enumerate(sol.levels):
        carrier = problem.carriers[i]
        if carrier.masked:
            assert level == 0, f"masked carrier {i} must stay at tier 0"
        assert level in carrier.table, f"tier {level} not in table of carrier {i}"
        p = carrier.table.power(level)
        assert p >= 0
        power += p
        for bk in problem.carrier_band_membership[i]:
            band_power[bk] += p
    assert power <= problem.total_power + 1e-9, (
        f"total power {power} exceeds budget {problem.total_power}"
    )
    for k, band in enumerate(problem.bands):
        assert band_power[k] <= band.power_limit + 1e-9, (
            f"band {band.name} power {band_power[k]} exceeds {band.power_limit}"
        )
    for i, j in problem.active_edges:
        diff = abs(sol.levels[i] - sol.levels[j])
        assert diff <= problem.max_level_diff, (
            f"adjacent carriers {i},{j} differ by {diff} > {problem.max_level_diff}"
        )
    assert sol.bits == sum(sol.levels)
    # Report exact accumulated values for callers that want them.
    sol_power = sol.power
    assert abs(float(sol_power) - float(power)) <= 1e-9


def make_table(rng: random.Random, max_level: int, float_powers: bool = False) -> PowerTable:
    powers = [0]
    for _ in range(max_level):
        if rng.random() < 0.25:
            powers.append(powers[-1] + rng.randint(1, 8))
        else:
            powers.append(powers[-1] + rng.randint(0, 4))
    if float_powers:
        powers = [
            0.0 if b == 0 else round(p * rng.uniform(0.5, 2.0), 3)
            for b, p in enumerate(powers)
        ]
    return PowerTable(powers=powers)


def random_problem(
    rng: random.Random,
    n: int | None = None,
    *,
    float_powers: bool = False,
    with_bands: bool = True,
    with_masks: bool = True,
) -> ConfigProblem:
    n = n or rng.randint(1, 7)
    carriers = []
    for i in range(n):
        carriers.append(
            Carrier(
                frequency=float(1000 + i * rng.randint(1, 5)),
                table=make_table(rng, rng.randint(0, 4), float_powers),
                masked=with_masks and rng.random() < 0.18,
            )
        )
    bands = []
    if with_bands and n >= 2 and rng.random() < 0.85:
        nb = rng.randint(1, min(3, n))
        cuts = sorted(rng.sample(range(1, n), nb - 1)) if nb > 1 else []
        edges = [0] + cuts + [n]
        for k in range(nb):
            bands.append(
                Band(
                    name=f"band{k}",
                    power_limit=rng.randint(2, 60),
                    start=edges[k],
                    end=edges[k + 1],
                )
            )
    return ConfigProblem(
        carriers,
        total_power=rng.randint(0, 80),
        max_level_diff=rng.choice([0, 1, 2, 3, 5]),
        bands=bands,
    )


def all_backends_agree(problem: ConfigProblem) -> None:
    """Assert sparse/Pareto/Brute produce the same tie-break-winning vector."""
    brute = solve_bruteforce(problem, max_assignments=100_000)
    pareto = solve_pareto(problem)
    assert_feasible(problem, brute)
    assert_feasible(problem, pareto)
    assert pareto.levels == brute.levels, (
        f"Pareto {pareto.levels} != brute {brute.levels} for {problem}"
    )
    if all(isinstance(pw, int) for c in problem.carriers for pw in c.table.powers) \
            and isinstance(problem.total_power, int) \
            and all(isinstance(b.power_limit, int) for b in problem.bands):
        sparse = solve_sparse(problem)
        assert_feasible(problem, sparse)
        assert sparse.levels == brute.levels, (
            f"Sparse {sparse.levels} != brute {brute.levels} for {problem}"
        )


def dense_integer_oracle_no_bands(problem: ConfigProblem) -> tuple[int, int]:
    """Independent 1-D integer budget DP (only valid without bands/D-binding).

    Returns ``(max_bits, min_power_for_max_bits)`` ignoring adjacency; callers
    must ensure the adjacency cap is vacuous for every assignment.
    """
    assert not problem.bands
    budget = int(problem.total_power)
    dp = [-1] * (budget + 1)
    dp[0] = 0
    for carrier in problem.carriers:
        ndp = [-1] * (budget + 1)
        choices = (0,) if carrier.masked else carrier.table.levels
        for used in range(budget + 1):
            if dp[used] < 0:
                continue
            for level in choices:
                p = int(carrier.table.power(level))
                if used + p <= budget:
                    ndp[used + p] = max(ndp[used + p], dp[used] + level)
        dp = ndp
    max_bits = max(dp)
    min_power = min(p for p, v in enumerate(dp) if v == max_bits)
    return max_bits, min_power
