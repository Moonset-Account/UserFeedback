"""High-level facade, strategy comparison and JSON/CLI entry points."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .greedy import GreedyReport, greedy_run, greedy_solve
from .model import Band, Carrier, ConfigProblem, PowerTable, Solution
from .solver import solve_exact


@dataclass(frozen=True)
class Comparison:
    """Result of running both the exact and greedy strategies."""

    problem: ConfigProblem
    exact: Solution
    greedy: Solution
    greedy_report: GreedyReport | None = None

    @property
    def gap_bits(self) -> int:
        """Bits lost by the greedy heuristic (``exact.bits - greedy.bits``)."""
        return self.exact.bits - self.greedy.bits

    @property
    def greedy_is_optimal(self) -> bool:
        return self.greedy.levels == self.exact.levels and self.greedy.bits == self.exact.bits


class LineConfigurator:
    """Stateful line configurator with table replacement and recomputation.

    Typical usage::

        cfg = LineConfigurator(problem)
        result = cfg.solve()
        cfg.replace_table(3, new_table)      # replace one carrier's table
        result = cfg.solve()                 # recompute from scratch
        cfg.replace_table_segment(7, 2, [..])  # replace measured rows
        result = cfg.solve()

    Every ``solve`` runs the exact optimizer on the current problem, so
    replacing any measured table segment and recomputing always reflects the
    latest data.
    """

    def __init__(self, problem: ConfigProblem) -> None:
        if not isinstance(problem, ConfigProblem):
            raise TypeError("LineConfigurator expects a ConfigProblem")
        self._problem = problem
        self._last_solution: Solution | None = None
        self._last_comparison: Comparison | None = None

    @property
    def problem(self) -> ConfigProblem:
        return self._problem

    @property
    def last_solution(self) -> Solution | None:
        return self._last_solution

    # ---- table mutation (returns self for fluent chaining) ------------
    def replace_table(
        self, position: int, table: PowerTable | Sequence[Any]
    ) -> "LineConfigurator":
        """Replace the full measured table of one carrier (by frequency order)."""
        self._problem = self._problem.with_table(position, table)
        self._invalidate()
        return self

    def replace_tables(
        self, replacements: Mapping[int, PowerTable | Sequence[Any]]
    ) -> "LineConfigurator":
        """Replace several carriers' measured tables by position."""
        self._problem = self._problem.with_tables(replacements)
        self._invalidate()
        return self

    def replace_table_segment(
        self, position: int, start_level: int, new_powers: Sequence[Any]
    ) -> "LineConfigurator":
        """Replace a contiguous segment of one carrier's measured table."""
        self._problem = self._problem.replace_table_segment(
            position, start_level, new_powers
        )
        self._invalidate()
        return self

    def set_problem(self, problem: ConfigProblem) -> "LineConfigurator":
        self._problem = problem
        self._invalidate()
        return self

    def _invalidate(self) -> None:
        self._last_solution = None
        self._last_comparison = None

    # ---- solving --------------------------------------------------------
    def solve(self) -> Solution:
        """Run the exact optimizer on the current problem."""
        self._last_solution = solve_exact(self._problem)
        return self._last_solution

    def solve_greedy(self) -> Solution:
        return greedy_solve(self._problem)

    def compare(self, *, include_steps: bool = True) -> Comparison:
        """Run exact and greedy and report the throughput gap."""
        exact = self.solve()
        report = greedy_run(self._problem) if include_steps else None
        greedy = report.solution if report is not None else greedy_solve(self._problem)
        self._last_comparison = Comparison(
            problem=self._problem,
            exact=exact,
            greedy=greedy,
            greedy_report=report,
        )
        return self._last_comparison


def solve(problem: ConfigProblem) -> Solution:
    """Exact optimal configuration (convenience functional API)."""
    return solve_exact(problem)


def compare_strategies(problem: ConfigProblem) -> Comparison:
    """Run both solvers and return a :class:`Comparison`."""
    return LineConfigurator(problem).compare()


# ---------------------------------------------------------------------------
# JSON / dict public API
# ---------------------------------------------------------------------------

def configure_payload(payload: Mapping[str, Any], *, with_greedy: bool = True) -> dict[str, Any]:
    """JSON-in / JSON-out configuration entry point.

    Accepts the same schema as :meth:`ConfigProblem.to_dict` (plus optional
    ``"with_greedy"``) and returns the exact solution dict, optionally with
    the greedy baseline and gap.
    """
    problem = ConfigProblem.from_dict(payload)
    result = solve_exact(problem)
    out: dict[str, Any] = {"problem": problem.to_dict(), "solution": result.as_dict()}
    if with_greedy or payload.get("with_greedy", False):
        report = greedy_run(problem)
        out["greedy"] = report.solution.as_dict()
        out["greedy_steps"] = [
            {
                "step": s.step,
                "carrier": s.carrier,
                "from_level": s.from_level,
                "to_level": s.to_level,
                "marginal_power": s.marginal_power
                if isinstance(s.marginal_power, int)
                else float(s.marginal_power),
                "added_bits": s.added_bits,
            }
            for s in report.steps
        ]
        out["gap_bits"] = result.bits - report.solution.bits
    return out


def load_problem(path: str) -> ConfigProblem:
    with open(path, "r", encoding="utf-8") as fh:
        return ConfigProblem.from_dict(json.load(fh))


def dump_solution(solution: Solution, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(solution.as_dict(), fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="line_configurator",
        description="Exact sub-carrier line configurator (bit maximization under "
        "total/band power and adjacent-tier-difference constraints).",
    )
    parser.add_argument("input", nargs="?", help="path to problem JSON (default: stdin)")
    parser.add_argument(
        "-i", "--input", dest="input_path",
        help="path to problem JSON (alternative to the positional argument)",
    )
    parser.add_argument("-o", "--output", help="write solution JSON to this path")
    parser.add_argument(
        "--greedy", action="store_true", help="also run the local greedy baseline"
    )
    parser.add_argument(
        "--demo", action="store_true",
        help="run the built-in 24-carrier counterexample and print the comparison",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.demo:
        from .demo import build_counterexample, demo_summary

        problem = build_counterexample()
        summary = demo_summary(problem)
        print(summary.as_text())
        return 0

    input_path = args.input_path or args.input
    if input_path:
        with open(input_path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    else:
        payload = json.load(sys.stdin)

    payload.setdefault("with_greedy", args.greedy)
    result = configure_payload(payload, with_greedy=args.greedy)
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        # The output artifact is the solution record itself; the full report
        # (including the greedy baseline) is printed to stdout.
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(result["solution"], fh, ensure_ascii=False, indent=2, default=str)
            fh.write("\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
