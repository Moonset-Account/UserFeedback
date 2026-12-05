"""Independent validation of a delivered :class:`Strategy`.

The solver builds the tree from its memoised recurrence; this module walks
the *delivered tree* again and checks, path by path, that:

* every leaf confirms exactly one candidate and that id is consistent with
  the replayed receipts;
* every internal node offers exactly the receipts that are possible at that
  state (real answer receipts intersecting the remaining candidate set plus
  the allowed unavailable receipt while the outage budget remains);
* no challenge is issued twice on any path;
* every path respects ``max_rounds``;
* the tree's actual maximum path cost / round count match the solver's
  reported figures.

It is deliberately written with plain recursion over the public tree API so
that a mismatch with the DP would be visible in tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .model import UNAVAILABLE, Step, Strategy, VerificationProblem, is_unavailable
from .solver import CompiledProblem, compile_problem

__all__ = ["ValidationReport", "validate_strategy"]


@dataclass
class ValidationReport:
    ok: bool
    transcript_count: int = 0
    leaf_count: int = 0
    max_cost: float = 0.0
    max_rounds: int = 0
    repeated_challenge_paths: int = 0
    round_limit_violations: int = 0
    missing_receipt_branches: int = 0
    extra_receipt_branches: int = 0
    inconsistent_leaves: int = 0
    errors: list[str] = field(default_factory=list)

    def assert_ok(self) -> None:
        if not self.ok:
            raise AssertionError("strategy validation failed:\n  - " + "\n  - ".join(self.errors))


def validate_strategy(
    problem: VerificationProblem | CompiledProblem,
    strategy: Strategy,
) -> ValidationReport:
    """Exhaustively verify *strategy* against *problem*."""
    compiled = problem if isinstance(problem, CompiledProblem) else compile_problem(problem)
    report = ValidationReport(ok=True)

    qid_index = {qid: i for i, qid in enumerate(compiled.challenge_ids)}

    def fail(message: str) -> None:
        report.ok = False
        report.errors.append(message)

    def walk(
        node: Any,
        cand_mask: int,
        used_mask: int,
        rounds_used: int,
        outage_count: int,
        path: tuple[Step, ...],
    ) -> None:
        if node.is_confirmation:
            report.leaf_count += 1
            report.transcript_count += 1
            if cand_mask & (cand_mask - 1) != 0:
                report.inconsistent_leaves += 1
                fail(
                    f"leaf at path {[s.describe() for s in path]} confirms "
                    f"{node.confirm!r} but candidate mask has >1 bits"
                )
            only_bit = cand_mask & -cand_mask
            expected_cid = compiled.candidate_ids[only_bit.bit_length() - 1]
            if node.confirm != expected_cid:
                report.inconsistent_leaves += 1
                fail(
                    f"leaf at path {[s.describe() for s in path]} confirms "
                    f"{node.confirm!r}, expected {expected_cid!r}"
                )
            cost = strategy.path_cost(path)
            if cost > report.max_cost:
                report.max_cost = cost
            if rounds_used > report.max_rounds:
                report.max_rounds = rounds_used
            if rounds_used > compiled.max_rounds:
                report.round_limit_violations += 1
                fail(f"path {[s.describe() for s in path]} uses {rounds_used} rounds")
            return

        qid = node.challenge
        if qid not in qid_index:
            fail(f"node references unknown challenge {qid!r}")
            return
        qi = qid_index[qid]
        if used_mask & (1 << qi):
            report.repeated_challenge_paths += 1
            fail(f"challenge {qid!r} repeated on path {[s.describe() for s in path]}")
            return

        # Check the node's candidate listing matches the replayed mask.
        listed = tuple(node.candidates)
        expected_listed = tuple(
            compiled.candidate_ids[ci]
            for ci in range(compiled.n_candidates)
            if cand_mask & (1 << ci)
        )
        if listed != expected_listed:
            fail(
                f"node candidates {listed!r} do not match replay candidates "
                f"{expected_listed!r} at path {[s.describe() for s in path]}"
            )

        # Expected receipt set at this state.
        expected_receipts: set[Any] = set()
        receipt_masks: dict[Any, int] = {}
        for receipt, group_mask in compiled.groups[qi]:
            child_mask = cand_mask & group_mask
            if child_mask != 0:
                expected_receipts.add(receipt)
                receipt_masks[receipt] = child_mask
        outage_allowed = outage_count < compiled.unavailable_limit
        if outage_allowed:
            expected_receipts.add(UNAVAILABLE)

        actual_receipts = set(node.outcomes.keys())
        missing = expected_receipts - actual_receipts
        extra = actual_receipts - expected_receipts
        if missing:
            report.missing_receipt_branches += len(missing)
            fail(
                f"node asking {qid!r} is missing branches for receipts "
                f"{sorted((repr(r) for r in missing))} at path "
                f"{[s.describe() for s in path]}"
            )
        if extra:
            report.extra_receipt_branches += len(extra)
            fail(
                f"node asking {qid!r} has unexpected branches for receipts "
                f"{sorted((repr(r) for r in extra))} at path "
                f"{[s.describe() for s in path]}"
            )

        next_used = used_mask | (1 << qi)
        next_rounds = rounds_used + 1
        for receipt, child in node.outcomes.items():
            step = Step(qid, receipt)
            if is_unavailable(receipt):
                child_mask = cand_mask
                next_outage = outage_count + 1
            else:
                child_mask = receipt_masks.get(coerce_key(receipt), cand_mask)
                next_outage = outage_count
            walk(
                child,
                child_mask,
                next_used,
                next_rounds,
                next_outage,
                path + (step,),
            )

    walk(
        strategy.root,
        compiled.full_candidate_mask,
        0,
        0,
        0,
        (),
    )

    if abs(report.max_cost - strategy.worst_case_cost) > 1e-9:
        fail(
            f"tree max cost {report.max_cost!r} != reported worst_case_cost "
            f"{strategy.worst_case_cost!r}"
        )
    if report.max_rounds != strategy.worst_case_rounds:
        fail(
            f"tree max rounds {report.max_rounds} != reported "
            f"worst_case_rounds {strategy.worst_case_rounds}"
        )
    return report


def coerce_key(receipt: Any) -> Any:
    # Local import to avoid a cycle at module import time.
    from .model import coerce_receipt

    return coerce_receipt(receipt)
