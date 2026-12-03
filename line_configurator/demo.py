"""Canonical 24-carrier verification table demonstrating the greedy trap.

The fixture is a local synthetic *measured* table (no network data):

* carrier 0 is a "non-convex measured" carrier whose first tier costs a large
  activation power but whose further tiers are cheap (marginal power is not
  monotone);
* carriers 1..23 are ordinary carriers with smooth, convex marginal costs
  (cheap first bits, progressively dearer higher tiers).

Under the chosen total budget the tier-by-tier local-minimum-marginal greedy
spends the budget on ordinary increments and never crosses the special
carrier's expensive first tier, while the exact global optimizer funds the
activation and reaches a strictly larger total throughput.  The numbers are
frozen so the regression test in ``tests/test_counterexample.py`` can assert
the gap and the exact tie-break behavior.
"""

from __future__ import annotations

from dataclasses import dataclass

from .greedy import greedy_run
from .model import Carrier, ConfigProblem, PowerTable
from .solver import solve_exact

#: Number of ordinary carriers (plus the special carrier -> 24 total).
N_ORDINARY = 23
#: Special carrier: activation power for tier 0 -> 1 (a large fixed hurdle).
SPECIAL_ACTIVATION = 20
#: Marginal power of every further special tier (levels 2..10), cheap tail.
SPECIAL_TAIL_MARGINAL = 1
SPECIAL_MAX_LEVEL = 10
#: Marginal powers of the four tiers of each ordinary carrier (steep ladder).
ORDINARY_MARGINALS = (2, 5, 12, 30)
ORDINARY_MAX_LEVEL = len(ORDINARY_MARGINALS)
#: Total power budget of the canonical instance.
TOTAL_POWER = 400
#: Adjacent-tier difference cap (loose here: no assignment can differ by more
#: than 10, so the table non-convexity is the sole mechanism; dedicated tests
#: cover the adjacency coupling, masks and band boundaries).
MAX_LEVEL_DIFF = 100

#: Frozen expected outcome (regression assertions in tests/).
EXPECTED_EXACT_BITS = 73
EXPECTED_EXACT_POWER = 394
EXPECTED_GREEDY_BITS = 65
EXPECTED_GREEDY_POWER = 389
EXPECTED_GAP_BITS = EXPECTED_EXACT_BITS - EXPECTED_GREEDY_BITS
EXPECTED_EXACT_LEVELS = (10,) + (2,) * 6 + (3,) * 17
EXPECTED_GREEDY_LEVELS = (0,) + (3,) * 19 + (2,) * 4


def special_table(
    activation: int = SPECIAL_ACTIVATION,
    tail_marginal: int = SPECIAL_TAIL_MARGINAL,
    max_level: int = SPECIAL_MAX_LEVEL,
) -> PowerTable:
    powers = [0]
    for level in range(1, max_level + 1):
        if level == 1:
            powers.append(activation)
        else:
            powers.append(powers[-1] + tail_marginal)
    return PowerTable(powers=powers)


def ordinary_table(marginals: tuple[int, ...] = ORDINARY_MARGINALS) -> PowerTable:
    powers = [0]
    acc = 0
    for m in marginals:
        acc += m
        powers.append(acc)
    return PowerTable(powers=powers)


def build_counterexample(
    total_power: int = TOTAL_POWER,
    max_level_diff: int = MAX_LEVEL_DIFF,
    n_ordinary: int = N_ORDINARY,
) -> ConfigProblem:
    """Build the frozen 24-carrier greedy-vs-exact counterexample."""
    carriers = [
        Carrier(
            frequency=1_000.0,
            table=special_table(),
            name="special-nonconvex",
        )
    ]
    base = ordinary_table()
    for k in range(n_ordinary):
        carriers.append(
            Carrier(
                frequency=1_000.0 + (k + 1) * 10.0,
                table=base,
                name=f"ordinary-{k + 1:02d}",
            )
        )
    return ConfigProblem(
        carriers,
        total_power=total_power,
        max_level_diff=max_level_diff,
        name="canonical-24-carrier-greedy-trap",
    )


@dataclass(frozen=True)
class DemoSummary:
    n_carriers: int
    exact_bits: int
    exact_power: int
    exact_levels: tuple[int, ...]
    greedy_bits: int
    greedy_power: int
    greedy_levels: tuple[int, ...]
    greedy_steps: int
    gap_bits: int

    def as_text(self) -> str:
        lines = [
            "Line configurator — canonical 24-carrier verification",
            f"  carriers            : {self.n_carriers}",
            f"  exact optimum       : {self.exact_bits} bits/symbol, "
            f"power={self.exact_power}",
            f"  exact level vector  : {self.exact_levels}",
            f"  local greedy        : {self.greedy_bits} bits/symbol, "
            f"power={self.greedy_power} ({self.greedy_steps} increments)",
            f"  greedy level vector : {self.greedy_levels}",
            f"  throughput gap      : {self.gap_bits} bit(s)/symbol "
            "(greedy misses the global optimum)",
        ]
        return "\n".join(lines)


def demo_summary(problem: ConfigProblem | None = None) -> DemoSummary:
    problem = problem or build_counterexample()
    exact = solve_exact(problem)
    report = greedy_run(problem)
    g = report.solution
    return DemoSummary(
        n_carriers=problem.n,
        exact_bits=exact.bits,
        exact_power=int(exact.power),
        exact_levels=exact.levels,
        greedy_bits=g.bits,
        greedy_power=int(g.power),
        greedy_levels=g.levels,
        greedy_steps=report.n_steps,
        gap_bits=exact.bits - g.bits,
    )


if __name__ == "__main__":  # pragma: no cover
    print(demo_summary().as_text())
