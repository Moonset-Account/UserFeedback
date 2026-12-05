"""Compilation of a :class:`VerificationProblem` and the exact minimax solver.

The search state is

``(candidate_mask, used_challenge_mask, rounds_left, unavailable_count)``

where bit *i* of ``candidate_mask`` is set iff candidate *i* is still
consistent with the observed receipts, bit *j* of ``used_challenge_mask`` is
set iff challenge *j* has already been issued, and ``unavailable_count`` is
how many :data:`~verification_strategy.model.UNAVAILABLE` receipts have been
consumed in this session (bounded by ``unavailable_limit``).

The recurrence is the standard adaptive decision-tree minimax:

* a one-candidate state is a confirming leaf with zero extra cost;
* a state with no rounds (or no unused challenge) and more than one candidate
  is infeasible;
* for every unused challenge ``q``, every allowed receipt defines a child
  state; the challenge is feasible iff *all* children are feasible, and its
  worst-case cost is

  ``max over receipts r of (cost step(q, r) + optimal child cost)``;

* the solver keeps the feasible challenge with the smallest worst-case cost
  (then smallest worst-case round count, then input order for determinism).

Because every transition consumes one challenge bit and one round, the state
graph is acyclic and memoisation is exact.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .model import (
    UNAVAILABLE,
    BranchWitness,
    Challenge,
    DecisionNode,
    ProblemValidationError,
    Step,
    Strategy,
    VerificationProblem,
    is_unavailable,
)

__all__ = [
    "CompiledProblem",
    "compile_problem",
    "solve",
    "solve_verification",
    "generate_strategy",
    "build_strategy",
]

# A state key: (candidate mask, used-challenge mask, rounds left, outage count).
StateKey = tuple[int, int, int, int]


@dataclass(frozen=True)
class CompiledProblem:
    """Internal, mask-based representation used by the solver/validator."""

    candidate_ids: tuple[Any, ...]
    challenge_ids: tuple[Any, ...]
    costs: tuple[float, ...]
    # groups[qi] = tuple of (receipt, candidate_mask) for every receipt that
    # at least one candidate may give on challenge qi, in deterministic order.
    groups: tuple[tuple[tuple[Any, int], ...], ...]
    max_rounds: int
    unavailable_limit: int
    charge_unavailable: bool
    name: str | None

    @property
    def n_candidates(self) -> int:
        return len(self.candidate_ids)

    @property
    def n_challenges(self) -> int:
        return len(self.challenge_ids)

    @property
    def full_candidate_mask(self) -> int:
        return (1 << self.n_candidates) - 1

    @property
    def full_challenge_mask(self) -> int:
        return (1 << self.n_challenges) - 1

    def cost_map(self) -> dict[Any, float]:
        return dict(zip(self.challenge_ids, self.costs))


def _as_answer_set(raw: Any, candidate_id: Any, challenge_id: Any) -> frozenset[Any]:
    """Coerce one candidate/challenge answer value into a non-empty frozenset."""
    if isinstance(raw, str):
        return frozenset((raw,))
    if isinstance(raw, (bytes, bytearray)):
        return frozenset((bytes(raw),))
    if isinstance(raw, (set, frozenset, list, tuple)):
        try:
            answers = frozenset(raw)
        except TypeError as exc:
            raise ProblemValidationError(
                f"candidate {candidate_id!r}, challenge {challenge_id!r}: "
                f"answer collection {raw!r} contains unhashable values"
            ) from exc
    elif isinstance(raw, Mapping):
        # A mapping is not an answer collection here; treat it as a single
        # (hashable) answer only if it is hashable, which mappings usually are
        # not -- fall through to the hash check to raise a clear error.
        try:
            hash(raw)
        except TypeError:
            raise ProblemValidationError(
                f"candidate {candidate_id!r}, challenge {challenge_id!r}: "
                "answer set must be a finite iterable of hashable answers or "
                "a single answer; got a mapping"
            ) from None
        answers = frozenset((raw,))
    elif isinstance(raw, Sequence) or hasattr(raw, "__iter__"):
        try:
            answers = frozenset(raw)
        except TypeError as exc:
            raise ProblemValidationError(
                f"candidate {candidate_id!r}, challenge {challenge_id!r}: "
                f"answer collection is not hashable/iterable: {raw!r}"
            ) from exc
    else:
        try:
            hash(raw)
        except TypeError as exc:
            raise ProblemValidationError(
                f"candidate {candidate_id!r}, challenge {challenge_id!r}: "
                f"answer value {raw!r} is not hashable"
            ) from exc
        answers = frozenset((raw,))

    if len(answers) == 0:
        raise ProblemValidationError(
            f"candidate {candidate_id!r}, challenge {challenge_id!r}: "
            "answer set must be non-empty"
        )
    for answer in answers:
        try:
            hash(answer)
        except TypeError as exc:
            raise ProblemValidationError(
                f"candidate {candidate_id!r}, challenge {challenge_id!r}: "
                f"answer {answer!r} is not hashable"
            ) from exc
    return answers


def _validate_cost(cost: Any, challenge_id: Any) -> int | float:
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        raise ProblemValidationError(
            f"challenge {challenge_id!r}: cost must be a non-negative number, "
            f"got {cost!r}"
        )
    if isinstance(cost, int):
        if cost < 0:
            raise ProblemValidationError(
                f"challenge {challenge_id!r}: cost must be non-negative, got {cost!r}"
            )
        return cost
    value = float(cost)
    if math.isnan(value) or value < 0 or math.isinf(value):
        raise ProblemValidationError(
            f"challenge {challenge_id!r}: cost must be a finite non-negative "
            f"number, got {cost!r}"
        )
    return value


def compile_problem(problem: VerificationProblem) -> CompiledProblem:
    """Validate *problem* and build the mask-based compiled representation."""
    if not isinstance(problem, VerificationProblem):
        raise ProblemValidationError(
            f"expected VerificationProblem, got {type(problem).__name__}"
        )

    candidates = problem.candidates
    challenges = problem.challenges
    if not isinstance(candidates, Mapping) or len(candidates) == 0:
        raise ProblemValidationError("at least one candidate identity is required")
    if not isinstance(challenges, Mapping) or len(challenges) == 0:
        raise ProblemValidationError("at least one approved challenge is required")

    max_rounds = problem.max_rounds
    if isinstance(max_rounds, bool) or not isinstance(max_rounds, int) or max_rounds < 0:
        raise ProblemValidationError(
            f"max_rounds must be a non-negative int, got {max_rounds!r}"
        )

    budget = problem.unavailable_limit
    if budget is None:
        budget = len(challenges)  # at most one issue per challenge anyway
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0:
        raise ProblemValidationError(
            f"unavailable_limit must be a non-negative int or None, got {budget!r}"
        )
    budget = min(budget, len(challenges))

    candidate_ids = tuple(candidates.keys())
    challenge_ids = tuple(challenges.keys())

    costs: list[float] = []
    for qid in challenge_ids:
        spec = challenges[qid]
        if isinstance(spec, Challenge):
            if spec.id != qid:
                raise ProblemValidationError(
                    f"challenge mapping key {qid!r} does not match "
                    f"Challenge.id {spec.id!r}"
                )
            costs.append(_validate_cost(spec.cost, qid))
        else:
            costs.append(_validate_cost(spec, qid))

    # possible[ci][qi] = frozenset of answers
    possible: list[tuple[frozenset[Any], ...]] = []
    alphabets: list[set[Any]] = [set() for _ in challenge_ids]
    for cid in candidate_ids:
        row = candidates[cid]
        if not isinstance(row, Mapping):
            raise ProblemValidationError(
                f"candidate {cid!r}: answer mapping must be a mapping of "
                "challenge_id -> answer set"
            )
        row_sets: list[frozenset[Any]] = []
        for qi, qid in enumerate(challenge_ids):
            if qid not in row:
                raise ProblemValidationError(
                    f"candidate {cid!r} has no possible-answer set for "
                    f"challenge {qid!r}"
                )
            answer_set = _as_answer_set(row[qid], cid, qid)
            row_sets.append(answer_set)
            alphabets[qi].update(answer_set)
        possible.append(tuple(row_sets))

    groups: list[tuple[tuple[Any, int], ...]] = []
    for qi, qid in enumerate(challenge_ids):
        ordered_answers = tuple(
            sorted(alphabets[qi], key=lambda a: (type(a).__name__, repr(a)))
        )
        q_groups: list[tuple[Any, int]] = []
        for answer in ordered_answers:
            mask = 0
            for ci, _cid in enumerate(candidate_ids):
                if answer in possible[ci][qi]:
                    mask |= 1 << ci
            # Every alphabet answer comes from some candidate, so mask != 0.
            q_groups.append((answer, mask))
        groups.append(tuple(q_groups))

    return CompiledProblem(
        candidate_ids=candidate_ids,
        challenge_ids=challenge_ids,
        costs=tuple(costs),
        groups=tuple(groups),
        max_rounds=max_rounds,
        unavailable_limit=budget,
        charge_unavailable=bool(problem.charge_unavailable),
        name=problem.name,
    )


# ---------------------------------------------------------------------------
# Internal DP result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _InternalStep:
    qi: int
    receipt: Any


@dataclass(frozen=True)
class _StateResult:
    feasible: bool
    worst_cost: float
    worst_rounds: int
    choice: int | None
    fail_path: tuple[_InternalStep, ...] | None


class _Solver:
    def __init__(self, problem: CompiledProblem):
        self.p = problem
        self.cache: dict[StateKey, _StateResult] = {}

    # -- core recurrence ----------------------------------------------------

    def dp(self, key: StateKey) -> _StateResult:
        cached = self.cache.get(key)
        if cached is not None:
            return cached

        cand_mask, used_mask, rounds_left, outage_count = key
        p = self.p

        # Already a unique candidate: confirmation is allowed immediately.
        if cand_mask & (cand_mask - 1) == 0:
            result = _StateResult(True, 0, 0, None, None)
            self.cache[key] = result
            return result

        # No rounds left and still ambiguous.
        if rounds_left <= 0:
            result = _StateResult(
                False, math.inf, 0, None, ()
            )
            self.cache[key] = result
            return result

        # Every challenge has already been used (each at most once).
        if used_mask == p.full_challenge_mask:
            result = _StateResult(
                False, math.inf, 0, None, ()
            )
            self.cache[key] = result
            return result

        best_key: tuple[float, int, int] | None = None
        best_choice: int | None = None
        first_fail_path: tuple[_InternalStep, ...] | None = None

        for qi in range(p.n_challenges):
            if used_mask & (1 << qi):
                continue

            # (receipt, child key, child result) for every reachable receipt.
            branches: list[tuple[Any, StateKey, _StateResult]] = []
            challenge_feasible = True
            challenge_fail: tuple[_InternalStep, ...] | None = None

            # 1) Real answer receipts.
            for receipt, group_mask in p.groups[qi]:
                child_mask = cand_mask & group_mask
                if child_mask == 0:
                    # This answer cannot be produced by any remaining
                    # candidate at this state; it is not an allowed branch.
                    continue
                child_key: StateKey = (
                    child_mask,
                    used_mask | (1 << qi),
                    rounds_left - 1,
                    outage_count,
                )
                child_result = self.dp(child_key)
                branches.append((receipt, child_key, child_result))
                if not child_result.feasible:
                    challenge_feasible = False
                    assert child_result.fail_path is not None
                    challenge_fail = (_InternalStep(qi, receipt),) + child_result.fail_path
                    break

            # 2) The temporary-unavailable receipt (at most budget events).
            if challenge_feasible and outage_count < p.unavailable_limit:
                outage_key: StateKey = (
                    cand_mask,  # nobody is excluded
                    used_mask | (1 << qi),
                    rounds_left - 1,
                    outage_count + 1,
                )
                outage_result = self.dp(outage_key)
                branches.append((UNAVAILABLE, outage_key, outage_result))
                if not outage_result.feasible:
                    challenge_feasible = False
                    assert outage_result.fail_path is not None
                    challenge_fail = (
                        (_InternalStep(qi, UNAVAILABLE),) + outage_result.fail_path
                    )

            if not challenge_feasible:
                # Any failing branch of any challenge is a valid review witness
                # for this state; keep the first in deterministic order.
                if first_fail_path is None and challenge_fail is not None:
                    first_fail_path = challenge_fail
                continue

            worst_cost: int | float = 0
            worst_rounds = 0
            for receipt, _child_key, child_result in branches:
                step_cost = p.costs[qi]
                if is_unavailable(receipt) and not p.charge_unavailable:
                    step_cost = 0.0
                branch_cost = step_cost + child_result.worst_cost
                if branch_cost > worst_cost:
                    worst_cost = branch_cost
                branch_rounds = 1 + child_result.worst_rounds
                if branch_rounds > worst_rounds:
                    worst_rounds = branch_rounds

            candidate_key = (worst_cost, worst_rounds, qi)
            if best_key is None or candidate_key < best_key:
                best_key = candidate_key
                best_choice = qi

        if best_choice is not None and best_key is not None:
            result = _StateResult(
                feasible=True,
                worst_cost=best_key[0],
                worst_rounds=best_key[1],
                choice=best_choice,
                fail_path=None,
            )
        else:
            result = _StateResult(
                feasible=False,
                worst_cost=math.inf,
                worst_rounds=0,
                choice=None,
                fail_path=first_fail_path or (),
            )
        self.cache[key] = result
        return result

    # -- reconstruction -----------------------------------------------------

    def build_tree(self, key: StateKey) -> DecisionNode:
        p = self.p
        cand_mask, _used_mask, _rounds_left, _outage_count = key
        candidate_ids = tuple(
            p.candidate_ids[ci]
            for ci in range(p.n_candidates)
            if cand_mask & (1 << ci)
        )

        if cand_mask & (cand_mask - 1) == 0:
            return DecisionNode(
                candidates=candidate_ids,
                challenge=None,
                confirm=candidate_ids[0],
            )

        state_result = self.cache[key]
        assert state_result.feasible and state_result.choice is not None
        qi = state_result.choice
        qid = self.p.challenge_ids[qi]
        node = DecisionNode(candidates=candidate_ids, challenge=qid)

        for receipt, group_mask in self.p.groups[qi]:
            child_mask = cand_mask & group_mask
            if child_mask == 0:
                continue
            child_key = (
                child_mask,
                _used_mask | (1 << qi),
                _rounds_left - 1,
                _outage_count,
            )
            node.outcomes[receipt] = self.build_tree(child_key)

        if _outage_count < self.p.unavailable_limit:
            outage_key = (
                cand_mask,
                _used_mask | (1 << qi),
                _rounds_left - 1,
                _outage_count + 1,
            )
            node.outcomes[UNAVAILABLE] = self.build_tree(outage_key)

        return node

    def build_witness(self, root_key: StateKey, path: Sequence[_InternalStep]) -> BranchWitness:
        cand_mask, used_mask, rounds_left, outage_count = root_key
        for step in path:
            qi = step.qi
            used_mask |= 1 << qi
            rounds_left -= 1
            if is_unavailable(step.receipt):
                outage_count += 1
            else:
                group_mask = dict(self.p.groups[qi])[step.receipt]
                cand_mask &= group_mask

        candidates = tuple(
            self.p.candidate_ids[ci]
            for ci in range(self.p.n_candidates)
            if cand_mask & (1 << ci)
        )
        used = tuple(
            self.p.challenge_ids[qi]
            for qi in range(self.p.n_challenges)
            if used_mask & (1 << qi)
        )

        if rounds_left <= 0:
            reason = (
                f"all allowed receipts cannot be resolved within max_rounds="
                f"{self.p.max_rounds}: {len(candidates)} candidates remain"
            )
        elif used_mask == self.p.full_challenge_mask:
            reason = (
                "every approved challenge has been used at most once and "
                f"{len(candidates)} candidates remain indistinguishable"
            )
        else:
            reason = (
                "no challenge choice covers every allowed receipt within the "
                "remaining rounds; the following review branch ends ambiguous"
            )

        steps = tuple(Step(self.p.challenge_ids[s.qi], s.receipt) for s in path)
        return BranchWitness(
            steps=steps,
            candidates=candidates,
            rounds_remaining=max(rounds_left, 0),
            challenges_used=used,
            reason=reason,
        )


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def solve(problem: VerificationProblem) -> Strategy | BranchWitness:
    """Generate the optimal executable strategy, or an indistinct branch.

    Returns a :class:`Strategy` when every allowed situation (all possible
    answer receipts and the allowed unavailable receipts) can be resolved to
    a unique candidate within ``max_rounds``.  The strategy minimises the
    worst-case total challenge cost among all feasible policies.

    Otherwise returns a :class:`BranchWitness` describing one concrete
    receipt path that ends with multiple candidates and no usable remaining
    rounds/challenges, ready for a human verifier to replay.
    """
    compiled = compile_problem(problem)
    solver = _Solver(compiled)
    root_key: StateKey = (
        compiled.full_candidate_mask,
        0,
        compiled.max_rounds,
        0,
    )
    root_result = solver.dp(root_key)

    if root_result.feasible:
        root_node = solver.build_tree(root_key)
        return Strategy(
            root=root_node,
            worst_case_cost=root_result.worst_cost,
            worst_case_rounds=root_result.worst_rounds,
            costs=compiled.cost_map(),
            unavailable_limit=compiled.unavailable_limit,
            name=compiled.name,
            charge_unavailable=compiled.charge_unavailable,
        )

    assert root_result.fail_path is not None
    return solver.build_witness(root_key, root_result.fail_path)


#: Alias with a more explicit name.
solve_verification = solve


def build_strategy(problem: VerificationProblem) -> Strategy:
    """Like :func:`solve`, but raise :class:`InfeasibleVerification` instead
    of returning a :class:`BranchWitness`."""
    from .model import InfeasibleVerification

    outcome = solve(problem)
    if isinstance(outcome, BranchWitness):
        raise InfeasibleVerification(outcome)
    return outcome


def generate_strategy(
    candidates: Mapping[Any, Mapping[Any, Any]],
    challenges: Mapping[Any, "int | float | Challenge"],
    max_rounds: int,
    *,
    unavailable_limit: int | None = 1,
    charge_unavailable: bool = True,
    name: str | None = None,
) -> Strategy | BranchWitness:
    """Convenience wrapper building a :class:`VerificationProblem` from data."""
    return solve(
        VerificationProblem(
            candidates=candidates,
            challenges=challenges,
            max_rounds=max_rounds,
            unavailable_limit=unavailable_limit,
            charge_unavailable=charge_unavailable,
            name=name,
        )
    )
