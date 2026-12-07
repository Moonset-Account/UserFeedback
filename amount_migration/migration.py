"""Migration facade: validate old-table inputs, solve and explain conflicts."""

from __future__ import annotations

from typing import Dict, List, Sequence, Set, Tuple

from .model import (
    LEVELS,
    LEDGER_KEY,
    ConflictConstraint,
    DetailResult,
    DetailRow,
    GroupTotal,
    LevelConfig,
    MigrationResult,
    MidpointRule,
    RecomputedTotal,
)
from .solver import Solver

__all__ = [
    "migrate",
    "DetailRow",
    "LevelConfig",
    "GroupTotal",
    "MigrationResult",
    "DetailResult",
    "RecomputedTotal",
    "ConflictConstraint",
    "MidpointRule",
    "LEDGER_KEY",
]


def _validate(
    rows: Sequence[DetailRow],
    level_configs: Dict[str, LevelConfig],
    totals: Sequence[GroupTotal],
) -> None:
    if tuple(level_configs.keys()) != LEVELS:
        raise ValueError(
            f"level_configs must contain exactly the levels {LEVELS}, "
            f"got {tuple(level_configs.keys())}"
        )
    for level, cfg in level_configs.items():
        if not isinstance(cfg.scale, int) or cfg.scale <= 0:
            raise ValueError(f"scale of level {level!r} must be a positive integer")
        MidpointRule(cfg.rule)  # raises on unknown rule

    seen_ids: Set[int] = set()
    for row in rows:
        if not isinstance(row, DetailRow):
            raise ValueError("every row must be a DetailRow")
        if row.row_id in seen_ids:
            raise ValueError(f"duplicate row_id: {row.row_id}")
        seen_ids.add(row.row_id)
        for name, value in (
            ("reference", row.reference),
            ("candidate_low", row.candidate_low),
            ("candidate_high", row.candidate_high),
        ):
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"row {row.row_id}: {name} must be non-negative int")
        if row.candidate_low > row.candidate_high:
            raise ValueError(f"row {row.row_id}: empty candidate range")
        if not row.candidate_low <= row.reference <= row.candidate_high:
            raise ValueError(
                f"row {row.row_id}: reference {row.reference} outside candidate "
                f"range [{row.candidate_low}, {row.candidate_high}]"
            )

    seen_totals: Set[Tuple[str, str]] = set()
    for total in totals:
        if total.level not in LEVELS:
            raise ValueError(f"unknown level in total: {total.level!r}")
        if (total.level, total.key) in seen_totals:
            raise ValueError(
                f"duplicate total for level={total.level!r} key={total.key!r}"
            )
        seen_totals.add((total.level, total.key))
        if not isinstance(total.recorded, int) or total.recorded < 0:
            raise ValueError("recorded totals must be non-negative integers")
        scale = level_configs[total.level].scale
        if total.recorded % scale != 0:
            raise ValueError(
                f"total ({total.level!r}, {total.key!r})={total.recorded} is "
                f"not a multiple of scale {scale}"
            )

    # Referenced group keys must match rows; with no rows every key is
    # unknown and can only be reported through an infeasibility explanation.
    if rows:
        known = {
            "category": {row.category for row in rows},
            "month": {row.month for row in rows},
            "ledger": {LEDGER_KEY},
        }
        for total in totals:
            if total.key not in known[total.level]:
                raise ValueError(
                    f"total references unknown group {total.key!r} on level "
                    f"{total.level!r}"
                )
    ledger_keys = [t.key for t in totals if t.level == "ledger"]
    if ledger_keys and ledger_keys != [LEDGER_KEY]:
        raise ValueError(
            f"the ledger level may only use the single key {LEDGER_KEY!r}"
        )


def _recompute(
    assignment: Dict[int, int],
    rows: Sequence[DetailRow],
    level_configs: Dict[str, LevelConfig],
    totals: Sequence[GroupTotal],
) -> Tuple[RecomputedTotal, ...]:
    row_by_id = {row.row_id: row for row in rows}
    buckets: Dict[Tuple[str, str], List[int]] = {}
    for row in rows:
        for gk in (
            ("category", row.category),
            ("month", row.month),
            ("ledger", LEDGER_KEY),
        ):
            buckets.setdefault(gk, []).append(row.row_id)

    recorded_index = {(t.level, t.key): t.recorded for t in totals}
    out: List[RecomputedTotal] = []
    for level in LEVELS:
        cfg = level_configs[level]
        for (lv, key), members in sorted(buckets.items()):
            if lv != level or (level, key) not in recorded_index:
                continue
            raw_sum = sum(assignment[rid] for rid in members)
            out.append(
                RecomputedTotal(
                    level=level,
                    key=key,
                    raw_sum=raw_sum,
                    recorded=recorded_index[(level, key)],
                    scale=cfg.scale,
                    rule=cfg.rule,
                )
            )
    return tuple(out)


def _all_constraints(
    rows: Sequence[DetailRow], totals: Sequence[GroupTotal]
) -> List[Tuple[str, object]]:
    """Ordered constraint universe used by the deletion filter."""
    constraints: List[Tuple[str, object]] = [
        ("range", row.row_id) for row in sorted(rows, key=lambda r: r.row_id)
    ]
    constraints.extend(
        ("total", (t.level, t.key))
        for t in sorted(totals, key=lambda t: (LEVELS.index(t.level), t.key))
    )
    return constraints


def _explain_conflicts(
    rows: Sequence[DetailRow],
    level_configs: Dict[str, LevelConfig],
    totals: Sequence[GroupTotal],
) -> Tuple[ConflictConstraint, ...]:
    """Deletion-filter MUS of the joint constraint set.

    Start from the full constraint universe and iterate over a snapshot of
    the currently active constraints.  For each candidate, suspend it while
    keeping every other active constraint; if the remainder is still
    infeasible, the candidate is redundant for *this* contradiction and is
    permanently removed, otherwise it is indispensable and stays.  Because
    every feasibility test runs against the current active set, the surviving
    set is self-minimal: removing any single surviving constraint makes the
    rest feasible.
    """
    active = _all_constraints(rows, totals)
    for candidate in list(active):
        if candidate not in active:
            continue
        suspended = {candidate}
        disabled_ranges = {
            payload for kind, payload in suspended if kind == "range"
        }
        kept_totals = [
            t
            for t in totals
            if ("total", (t.level, t.key)) in active
            and ("total", (t.level, t.key)) not in suspended
        ]
        solver = Solver(rows, level_configs, kept_totals, disabled_ranges)
        if not solver.feasible():
            active = [c for c in active if c != candidate]
    return _describe_mus(active, rows, totals)


def _describe_mus(
    mus: Sequence[Tuple[str, object]],
    rows: Sequence[DetailRow],
    totals: Sequence[GroupTotal],
) -> Tuple[ConflictConstraint, ...]:
    row_by_id = {row.row_id: row for row in rows}
    total_index = {(t.level, t.key): t for t in totals}
    out: List[ConflictConstraint] = []
    for kind, payload in mus:
        if kind == "range":
            row = row_by_id[payload]
            out.append(
                ConflictConstraint(
                    kind="candidate_range",
                    row_id=row.row_id,
                    level=None,
                    key=None,
                    low=row.candidate_low,
                    high=row.candidate_high,
                    recorded=None,
                    description=(
                        f"row {row.row_id} candidate range "
                        f"[{row.candidate_low}, {row.candidate_high}] "
                        f"(reference {row.reference})"
                    ),
                )
            )
        else:
            total = total_index[payload]
            out.append(
                ConflictConstraint(
                    kind="group_total",
                    row_id=None,
                    level=total.level,
                    key=total.key,
                    low=None,
                    high=None,
                    recorded=total.recorded,
                    description=(
                        f"{total.level} group {total.key!r} recorded total "
                        f"{total.recorded}"
                    ),
                )
            )
    return tuple(out)


def migrate(
    rows: Sequence[DetailRow],
    level_configs: Dict[str, LevelConfig],
    totals: Sequence[GroupTotal],
    node_budget: int = 10**9,
) -> MigrationResult:
    """Migrate layered old-table totals into integer minimum-unit details.

    Steps: validate inputs; minimize the total absolute deviation from the
    per-row reference values subject to every candidate range and layered
    rounding constraint; among all optima pick the assignment lexicographically
    smallest by original ``row_id`` order; recompute the layered totals with
    the old rounding rules.  If no assignment exists, return an irreducible
    infeasible subset of old constraints instead.
    """
    _validate(rows, level_configs, totals)
    ordered_rows = sorted(rows, key=lambda r: r.row_id)

    solver = Solver(ordered_rows, level_configs, totals)
    assignment, objective = solver.minimize(budget=node_budget)
    if assignment is None:
        conflicts = _explain_conflicts(ordered_rows, level_configs, totals)
        return MigrationResult(
            feasible=False,
            details=(),
            totals=(),
            objective=None,
            conflicts=conflicts,
        )

    lex_assignment = solver.lex_min_at_objective(objective, budget=node_budget)
    if lex_assignment is None:  # defensive; minimize already proved feasibility
        raise RuntimeError("internal error: lex extraction failed")
    assignment = lex_assignment

    details = tuple(
        DetailResult(
            row_id=row.row_id,
            value=assignment[row.row_id],
            reference=row.reference,
        )
        for row in ordered_rows
    )
    recomputed = _recompute(assignment, ordered_rows, level_configs, totals)
    return MigrationResult(
        feasible=True,
        details=details,
        totals=recomputed,
        objective=objective,
        conflicts=(),
    )
