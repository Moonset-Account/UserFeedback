"""Shared helpers for the verification_strategy test suite.

This module is not named ``test_*.py`` so unittest discovery does not treat it
as a test module; test files import it as ``_helpers`` (the ``tests`` directory
is put on ``sys.path`` by discovery, and each test also inserts the workspace
root explicitly).
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from typing import Any, Mapping

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from verification_strategy.model import UNAVAILABLE, is_unavailable  # noqa: E402
from verification_strategy.solver import solve  # noqa: E402
from verification_strategy.validate import validate_strategy  # noqa: E402
from verification_strategy.model import VerificationProblem  # noqa: E402


def make_problem(
    candidates: Mapping[Any, Mapping[Any, Any]],
    challenges: Mapping[Any, Any],
    max_rounds: int,
    **kwargs: Any,
) -> VerificationProblem:
    return VerificationProblem(
        candidates=candidates,
        challenges=challenges,
        max_rounds=max_rounds,
        **kwargs,
    )


def check_valid(problem: VerificationProblem, strategy: Any):
    report = validate_strategy(problem, strategy)
    report.assert_ok()
    return report


def replay_steps(
    candidates: Mapping[Any, Mapping[Any, Any]],
    steps: Sequence,
) -> tuple[set[Any], int, int]:
    """Independently replay a public ``Step`` sequence on raw answer data.

    Returns ``(remaining_candidate_ids, rounds_used, unavailable_count)``.
    """
    remaining = set(candidates.keys())
    outage_count = 0
    rounds = 0
    for step in steps:
        rounds += 1
        if is_unavailable(step.receipt):
            outage_count += 1
            continue
        receipt = step.receipt
        qid = step.challenge
        remaining = {
            cid
            for cid in remaining
            if _answer_contains(candidates[cid][qid], receipt)
        }
    return remaining, rounds, outage_count


def _answer_contains(raw_answer_set: Any, answer: Any) -> bool:
    if isinstance(raw_answer_set, str):
        return raw_answer_set == answer
    if isinstance(raw_answer_set, (set, frozenset, list, tuple)):
        return answer in raw_answer_set
    try:
        return raw_answer_set == answer
    except Exception:  # pragma: no cover
        return False


def reference_solve(
    candidates: Mapping[Any, Mapping[Any, Any]],
    costs: Mapping[Any, int],
    max_rounds: int,
    unavailable_limit: int | None = 1,
    charge_unavailable: bool = True,
) -> tuple[bool, int | float]:
    """Independent minimax reference using frozenset states.

    Returns ``(feasible, minimum_worst_case_cost)``.  It implements the same
    specification as the library but with a separate, deliberately simple
    recursion, so agreement on random instances cross-checks the mask DP.
    """
    cids = tuple(candidates.keys())
    qids = tuple(costs.keys())
    budget = len(qids) if unavailable_limit is None else unavailable_limit

    answers_of = {
        cid: {
            qid: _as_frozenset(candidates[cid][qid])
            for qid in qids
        }
        for cid in cids
    }

    @lru_cache(maxsize=None)
    def dp(remaining: frozenset[Any], used: frozenset[Any], rounds_left: int, outages: int):
        if len(remaining) == 1:
            return (True, 0)
        if rounds_left <= 0 or len(used) == len(qids):
            return (False, None)

        best_cost: int | float | None = None
        for qid in qids:
            if qid in used:
                continue
            groups: dict[Any, set[Any]] = {}
            for cid in remaining:
                for answer in answers_of[cid][qid]:
                    groups.setdefault(answer, set()).add(cid)

            worst = 0
            feasible = True
            for answer, group in groups.items():
                child_remaining = frozenset(group) & remaining
                ok, child_cost = dp(
                    child_remaining, used | {qid}, rounds_left - 1, outages
                )
                if not ok:
                    feasible = False
                    break
                worst = max(worst, costs[qid] + child_cost)
            if not feasible:
                continue

            if outages < budget:
                ok, child_cost = dp(
                    remaining, used | {qid}, rounds_left - 1, outages + 1
                )
                if not ok:
                    continue
                step_cost = costs[qid] if charge_unavailable else 0
                worst = max(worst, step_cost + child_cost)

            if best_cost is None or worst < best_cost:
                best_cost = worst

        if best_cost is None:
            return (False, None)
        return (True, best_cost)

    return dp(frozenset(cids), frozenset(), max_rounds, 0)


def _as_frozenset(raw: Any) -> frozenset[Any]:
    if isinstance(raw, str):
        return frozenset({raw})
    if isinstance(raw, (set, frozenset, list, tuple)):
        return frozenset(raw)
    return frozenset({raw})


def solve_and_check(problem: VerificationProblem):
    """Run the library solver and validate a feasible result; return it."""
    outcome = solve(problem)
    if getattr(outcome, "feasible", False):
        check_valid(problem, outcome)
    return outcome
