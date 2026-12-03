"""Canonical end-to-end demonstration of the task scenario.

Scenario (from the problem statement):

* table ``t(id INTEGER PRIMARY KEY, x INTEGER NULL)`` with domain ``x in [-10, 100]``;
* table-level ``CHECK (x >= 0)`` — rows with ``x IS NULL`` are still legal
  because ``x >= 0`` evaluates to UNKNOWN;
* query ``x IS NULL OR x = :p`` with ``:p`` bound in ``[-5, 10]``;
* partial indexes:
    - ``idx_x_nonneg`` on predicate ``x >= 0``  (cost 10),
    - ``idx_x_null``    on predicate ``x IS NULL`` (cost 3),
    - ``idx_x_positive`` on predicate ``x > 0``  (cost 5, boundary gap at 0);
* full table scan cost 100.

The planner must reject ``{idx_x_nonneg}`` (NULL rows absent) and
``{idx_x_positive, idx_x_null}`` (row ``x = 0`` falls through the ``x > 0``
gap), and select ``{idx_x_nonneg, idx_x_null}`` (cost 13).  The selected
plan is then executed on a concrete synthetic table and compared with a
full-table query for every binding in the parameter range.

Run with:  ``python3 -m access_path_planner``
"""

from __future__ import annotations

from dataclasses import dataclass

from .execution import ConcreteTable, VerificationReport, iter_bindings
from .expressions import render
from .model import (
    Column,
    IndexSpec,
    Parameter,
    Plan,
    PlannerConfig,
    PlanResult,
)
from .planner import Planner


def canonical_config() -> PlannerConfig:
    return PlannerConfig(
        columns=[
            Column("id", 1, 1000, nullable=False),
            Column("x", -10, 100, nullable=True),
        ],
        primary_key="id",
        checks=["x >= 0"],
        query="x IS NULL OR x = :p",
        parameters=[Parameter("p", -5, 10)],
        indexes=[
            IndexSpec("idx_x_nonneg", "x >= 0", 10.0),
            IndexSpec("idx_x_null", "x IS NULL", 3.0),
            IndexSpec("idx_x_positive", "x > 0", 5.0),
        ],
        table_scan_cost=100.0,
    )


def canonical_table(config: PlannerConfig) -> ConcreteTable:
    """Hand-crafted legal table covering NULL, the 0 boundary and range ends."""
    rows = [
        {"id": 1, "x": None},   # NULL under CHECK (x>=0): legal, missed by x>=0 index
        {"id": 2, "x": 0},      # CHECK boundary; missed by the x > 0 index
        {"id": 3, "x": 1},      # first positive integer
        {"id": 4, "x": 7},
        {"id": 5, "x": 42},
        {"id": 6, "x": 100},    # domain hi
    ]
    return ConcreteTable(config, rows, validate_checks=True)


@dataclass
class DemoOutcome:
    config: PlannerConfig
    result: PlanResult
    table: ConcreteTable
    best_verification: VerificationReport
    null_combo_witness: object
    gap_combo_witness: object
    gap_mismatch: object


def run_demo(verbose: bool = True) -> DemoOutcome:
    config = canonical_config()
    result = Planner(config).plan()
    table = canonical_table(config)

    null_witness = result.witness_for(("idx_x_nonneg",))
    gap_witness = result.witness_for(("idx_x_positive", "idx_x_null"))

    bindings = list(iter_bindings(config))
    best_verification = table.verify(result.best, bindings=bindings)

    # Concrete evidence that the specified bad combo really drops a row:
    # execute {idx_x_positive, idx_x_null} at the boundary binding p = 0.
    gap_plan = Plan(
        kind="index_merge",
        index_names=("idx_x_positive", "idx_x_null"),
        cost=8.0,
    )
    gap_binding = {"p": 0}
    gap_execution = table.execute(gap_plan, gap_binding)
    gap_expected = table.full_scan_pks(gap_binding)
    gap_mismatch = {
        "binding": gap_binding,
        "full_scan_pks": gap_expected,
        "combo_pks": gap_execution.matched_pks,
        "missing_pks": [pk for pk in gap_expected if pk not in set(gap_execution.matched_pks)],
    }

    outcome = DemoOutcome(
        config=config,
        result=result,
        table=table,
        best_verification=best_verification,
        null_combo_witness=null_witness,
        gap_combo_witness=gap_witness,
        gap_mismatch=gap_mismatch,
    )

    if verbose:
        print(format_demo(outcome))

    if not best_verification.ok:
        raise RuntimeError("selected plan failed row-by-row verification")
    if gap_mismatch["missing_pks"] != [2]:
        raise RuntimeError("canonical gap demonstration did not show the id=2 miss")
    return outcome


def _truth_label(witness: object) -> str:
    assert witness is not None
    return witness.summary()


def format_demo(outcome: DemoOutcome) -> str:
    config = outcome.config
    result = outcome.result
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append("Access-path planner demo: partial indexes + 3VL + CHECK semantics")
    lines.append("=" * 78)
    lines.append(f"columns: {[(c.name, c.lo, c.hi, c.nullable) for c in config.columns]}")
    lines.append(f"CHECKs : {[render(c) for c in config.checks]}")
    lines.append(f"query  : {render(config.query)}")
    lines.append(
        "params : "
        + ", ".join(f":{p.name} in [{p.lo}, {p.hi}]" for p in config.parameters)
    )
    lines.append(
        "indexes: "
        + ", ".join(f"{i.name}({render(i.predicate)}, cost={i.scan_cost:g})"
                    for i in config.indexes)
    )
    lines.append(f"full scan cost: {config.table_scan_cost:g}")
    lines.append("")

    lines.append("All candidate plans (complete = no missing row for any binding):")
    lines.append(f"  {'plan':<48}{'cost':>8}  complete / witness")
    ordered = result.ranked()
    for report in ordered:
        if report.kind == "full_scan":
            witness_text = "-"
        elif report.complete:
            witness_text = "yes (no counterexample)"
        else:
            w = report.witness
            witness_text = "NO -> " + (w.summary() if w else "?")
        lines.append(
            f"  {report.label:<48}{report.cost:>8.1f}  "
            f"{'COMPLETE' if report.complete else 'INCOMPLETE'} {witness_text}"
        )
    lines.append("")
    lines.append(f"SELECTED: {result.best.label}  (cost={result.best.cost:g})")
    lines.append("")

    lines.append("Evidence for specified unavailable combinations:")
    lines.append("  [idx_x_nonneg] alone:")
    lines.append(f"    {_truth_label(outcome.null_combo_witness)}")
    lines.append("  [idx_x_positive, idx_x_null]:")
    lines.append(f"    {_truth_label(outcome.gap_combo_witness)}")
    lines.append("")

    lines.append(f"Concrete table ({len(outcome.table)} rows):")
    for row in outcome.table.rows:
        lines.append(f"    {row}")
    lines.append("")

    lines.append("Row-by-row check of SELECTED plan vs full table, every binding:")
    for check in outcome.best_verification.checks:
        mark = "OK " if check.ok else "BAD"
        lines.append(
            f"  [{mark}] binding={check.binding} full_scan={check.expected_pks} "
            f"plan={check.actual_pks}"
        )
    lines.append("")
    gm = outcome.gap_mismatch
    lines.append("Concrete proof that the rejected boundary combo drops a row:")
    lines.append(
        f"  combo {('idx_x_positive', 'idx_x_null')} at {gm['binding']}: "
        f"full_scan={gm['full_scan_pks']} combo={gm['combo_pks']} "
        f"missing_pks={gm['missing_pks']}"
    )
    lines.append("=" * 78)
    return "\n".join(lines)


def main() -> None:
    run_demo(verbose=True)


if __name__ == "__main__":
    main()
