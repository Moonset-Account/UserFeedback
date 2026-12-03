"""The naive tier-by-tier local greedy heuristic.

This is the algorithm the task statement warns about: start every carrier at
tier 0 and repeatedly apply the single next-tier increment with the smallest
*local* marginal power that keeps every constraint feasible.  It never
backtracks and never considers coordinated multi-carrier jumps, so on tables
with non-convex measured marginal costs (or when adjacency chains bundle
carriers) it can settle for a materially lower total throughput than the
global optimum.

The greedy is deliberately implemented independently of the exact DP so that
the test suite can use it as the comparison baseline for the 20+ carrier
counterexample.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import ConfigProblem, Solution


@dataclass(frozen=True)
class GreedyStep:
    """One accepted greedy increment."""

    step: int
    carrier: int
    from_level: int
    to_level: int
    marginal_power: object
    added_bits: int


@dataclass(frozen=True)
class GreedyReport:
    solution: Solution
    steps: tuple[GreedyStep, ...]

    @property
    def n_steps(self) -> int:
        return len(self.steps)


def _candidate_feasible(
    problem: ConfigProblem,
    levels: list[int],
    power: object,
    band_power: list[object],
    carrier: int,
    new_level: int,
    new_power: object,
    new_band: list[object],
) -> bool:
    if new_power > problem.total_power:
        return False
    for k, used in enumerate(new_band):
        if used > problem.bands[k].power_limit:
            return False
    d_max = problem.max_level_diff
    for nb in problem.neighbors[carrier]:
        if abs(new_level - levels[nb]) > d_max:
            return False
    return True


def greedy_run(problem: ConfigProblem) -> GreedyReport:
    """Run the local-cheapest-marginal tier-increment greedy."""
    n = problem.n
    nb = len(problem.bands)
    levels = [0] * n
    power: object = 0
    band_power: list[object] = [0] * nb
    steps: list[GreedyStep] = []

    while True:
        best_key = None
        best_candidate = None  # (carrier, cur, nxt, marginal, new_power, new_band)
        for i, carrier in enumerate(problem.carriers):
            if carrier.masked:
                continue
            table = carrier.table
            cur = levels[i]
            nxt = table.next_level(cur)
            if nxt is None:
                continue
            p_cur = table.power(cur)
            p_new = table.power(nxt)
            marginal = p_new - p_cur  # type: ignore[operator]
            candidate_power = power + marginal  # type: ignore[operator]
            candidate_band = list(band_power)
            for bk in problem.carrier_band_membership[i]:
                candidate_band[bk] = candidate_band[bk] + marginal  # type: ignore[operator]
            if not _candidate_feasible(
                problem, levels, power, band_power, i, nxt,
                candidate_power, candidate_band,
            ):
                continue
            # "Locally most power-saving": smallest marginal power.  Deterministic
            # tie break by carrier position then target tier.
            key = (marginal, i, nxt)
            if best_key is None or key < best_key:
                best_key = key
                best_candidate = (
                    i, cur, nxt, marginal, candidate_power, candidate_band
                )

        if best_candidate is None:
            break

        i, cur, nxt, marginal, new_power, new_band = best_candidate
        levels[i] = nxt
        power = new_power
        band_power = new_band
        steps.append(
            GreedyStep(
                step=len(steps) + 1,
                carrier=i,
                from_level=cur,
                to_level=nxt,
                marginal_power=marginal,
                added_bits=nxt - cur,
            )
        )

    solution = Solution(
        levels=tuple(levels),
        bits=sum(levels),
        power=power,
        band_powers=tuple(band_power),
        status="greedy-local-optimum",
        method="greedy-min-marginal-tier",
        notes=(
            f"{len(steps)} accepted increments; no further single-tier "
            "increment was feasible",
        ),
    )
    return GreedyReport(solution=solution, steps=tuple(steps))


def greedy_solve(problem: ConfigProblem) -> Solution:
    """Return only the greedy :class:`Solution`."""
    return greedy_run(problem).solution
