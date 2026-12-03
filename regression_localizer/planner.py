"""Worst-case-optimal next-probe selection for the one-flip model.

Objective
----------
A strategy is a decision tree.  The adversary chooses both the true broken
commit and the position of the single inverted record, so at every node
*every* answer that leaves at least one consistent hypothesis must be
considered.  For a probe ``p``::

    cost(p) = 1 + max(cost(child_fail), cost(child_pass))

and the planner recommends the probe minimising ``cost``; ties go to the
lexicographically smallest commit name.

A node is terminal when its candidates all predict the same answer on every
rerunnable commit: no run can then separate them, so the worst case can
always keep them alive together.  Terminal nodes cost zero further runs; if
more than one candidate survives, they are reported tied.

Re-testing
----------
A commit may be tested more than once (`apply` accepts such a record), and
the planner treats every rerunnable commit as a legal probe, including ones
already recorded.  A second record for a commit is *not* redundant: the
adversary has to answer consistently with the same hypothesis, so re-testing
can eliminate a candidate that already spent its single inversion on an
earlier record.  Probing a commit whose current answers match the hypothesis
changes nothing, and the planner scores such a probe as a stall (infinite
cost) rather than a usable move.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .graph import FAIL, PASS, CommitGraph
from .model import MAX_FLIPS, State

INF = float("inf")


@dataclass(frozen=True)
class Plan:
    """Result of a planning call.

    ``status`` is one of:

    * ``"identified"``  - exactly one candidate remains; no runs needed.
    * ``"planned"``     - ``next_probe`` is the optimal next rerun.
    * ``"ambiguous"``   - no rerun can guarantee separating the candidates.
    * ``"inconsistent"``- the records contradict the one-flip hypothesis.
    """

    status: str
    candidates: frozenset[str]
    next_probe: str | None = None
    tied_probes: tuple[str, ...] = ()
    worst_case_runs: float | None = None
    ambiguous_candidates: frozenset[str] = frozenset()
    min_mismatches: int = 0
    blame_counts: dict[str, int] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    @property
    def consistent(self) -> bool:
        return self.status != "inconsistent"

    def describe(self) -> str:
        if self.status == "identified":
            return f"fault first introduced by {min(self.candidates)}"
        if self.status == "inconsistent":
            return (
                "observations contradict the at-most-one-inverted-record "
                f"assumption (best candidate still disagrees on "
                f"{self.min_mismatches} record(s))"
            )
        if self.status == "planned":
            others = [name for name in self.tied_probes if name != self.next_probe]
            tail = f"; equally good: {', '.join(others)}" if others else ""
            return (
                f"next test: {self.next_probe} "
                f"(worst case {int(self.worst_case_runs)} more run(s){tail})"
            )
        tied = ", ".join(sorted(self.ambiguous_candidates))
        return f"cannot be narrowed further; tied candidates: {tied}"


def _records(observations):
    if isinstance(observations, dict):
        return [(commit, outcome) for commit, outcome in observations.items()]
    return [(commit, outcome) for commit, outcome in observations]


def _build_state(graph: CommitGraph, rerunnable, observations) -> State:
    return State(graph, rerunnable, _records(observations))


def _split(counts: dict[str, int], probe: str, answer: str, predict) -> dict[str, int]:
    """Live candidates after recording ``answer`` at ``probe``.

    ``counts`` holds only admissible candidates (disagreements <= MAX_FLIPS).
    A candidate that disagrees again and so exceeds the budget is dropped:
    it can never become admissible again, so its future counts are irrelevant.
    """
    child: dict[str, int] = {}
    for candidate, mismatches in counts.items():
        if predict(candidate, probe) == answer:
            child[candidate] = mismatches
        elif mismatches + 1 <= MAX_FLIPS:
            child[candidate] = mismatches + 1
    return child


def _depth(counts: dict[str, int], probes, predict, sig, memo) -> float:
    """Minimum worst-case number of further runs to resolve ``counts``.

    ``probes`` stays constant: any commit may be re-tested.  A branch whose
    live-candidate state is unchanged is a stall the adversary can repeat
    forever, so such a probe guarantees nothing.  Every other branch either
    drops a candidate or raises a count, so the state space is finite.
    """
    if len(counts) <= 1:
        return 0.0
    if len({sig(candidate) for candidate in counts}) <= 1:
        return 0.0  # one irreducible class
    key = frozenset(counts.items())
    cached = memo.get(key)
    if cached is not None:
        return cached
    best = INF
    for probe in probes:
        worst = 0.0
        usable = False
        for answer in (FAIL, PASS):
            child = _split(counts, probe, answer, predict)
            if not child:
                continue  # adversary cannot produce this answer
            if child == counts:
                worst = INF  # adversary stalls: no progress, useless probe
                break
            usable = True
            worst = max(worst, _depth(child, probes, predict, sig, memo))
            if worst >= best:
                break
        if usable and worst < INF:
            best = min(best, 1.0 + worst)
    memo[key] = best
    return best


def plan_next(graph: CommitGraph, rerunnable, observations) -> Plan:
    """Plan the next rerun given the graph, testable set and recorded results.

    ``observations`` is a mapping ``{commit: outcome}`` or a sequence of
    ``(commit, outcome)`` records; repeated records for one commit are kept
    and each one counts towards the one-inverted-record budget.
    """
    state = _build_state(graph, rerunnable, observations)
    blame = state.blame_counts()
    candidates = state.candidates
    counts = {candidate: blame[candidate] for candidate in candidates}
    if not candidates:
        notes = [
            "no commit is explainable by at most one inverted record",
            (
                f"the best hypothesis still disagrees on {state.min_mismatches} "
                "record(s); at least one observation is wrong beyond the budget"
            ),
        ]
        latest = state.latest_definite_failure()
        if latest is not None:
            notes.append(f"latest failure every hypothesis agrees on: {latest}")
        return Plan(
            status="inconsistent",
            candidates=frozenset(),
            min_mismatches=state.min_mismatches,
            blame_counts=blame,
            notes=tuple(notes),
        )
    if len(candidates) == 1:
        return Plan(
            status="identified",
            candidates=candidates,
            blame_counts=blame,
            worst_case_runs=0,
        )

    ordered_probes = tuple(sorted(state.rerunnable))
    signature = {candidate: state.signature(candidate) for candidate in candidates}
    positions = {probe: i for i, probe in enumerate(ordered_probes)}

    def sig(candidate: str):
        return signature[candidate]

    def predict(candidate: str, probe: str) -> str:
        return signature[candidate][positions[probe]]

    # Every rerunnable commit may be probed, including one already recorded:
    # a second record for the same commit is a legitimate re-test and can
    # eliminate a hypothesis that has already spent its single flip.
    probes = tuple(sorted(state.rerunnable))
    memo: dict = {}
    best_cost = INF
    best_probes: list[str] = []
    for probe in probes:
        worst = 0.0
        usable = False
        for answer in (FAIL, PASS):
            child = _split(counts, probe, answer, predict)
            if not child:
                continue  # adversary cannot produce this answer
            if child == counts:
                worst = INF  # adversary can stall this probe forever
                break
            usable = True
            worst = max(worst, _depth(child, probes, predict, sig, memo))
            if worst >= best_cost:
                break
        if not usable or worst >= INF:
            continue
        cost = 1.0 + worst
        if cost < best_cost:
            best_cost, best_probes = cost, [probe]
        elif cost == best_cost:
            best_probes.append(probe)

    irreducible = frozenset().union(
        *[group for group in state.classes(candidates) if len(group) > 1]
    )
    noted = []
    if irreducible:
        noted.append(
            "candidates that can never be separated by the testable set: "
            + "; ".join(
                ",".join(sorted(group))
                for group in state.classes(candidates)
                if len(group) > 1
            )
        )
    if best_probes:
        return Plan(
            status="planned",
            candidates=candidates,
            next_probe=min(best_probes),
            tied_probes=tuple(sorted(best_probes)),
            worst_case_runs=int(best_cost),
            ambiguous_candidates=irreducible,
            blame_counts=blame,
            notes=tuple(noted),
        )
    return Plan(
        status="ambiguous",
        candidates=candidates,
        ambiguous_candidates=irreducible or candidates,
        blame_counts=blame,
        notes=tuple(
            noted
            + [
                "no sequence of reruns guarantees separating the remaining "
                "candidates within the one-flip budget"
            ]
        ),
    )


def apply(graph: CommitGraph, rerunnable, observations, commit: str, outcome: str) -> Plan:
    """Append one result (a re-test is allowed) and re-plan from scratch."""
    records = _records(observations)
    if outcome not in (FAIL, PASS):
        raise ValueError(f"outcome must be 'pass' or 'fail', got {outcome!r}")
    if commit not in graph:
        raise ValueError(f"unknown commit {commit!r}")
    records.append((commit, outcome))
    return plan_next(graph, rerunnable, records)
