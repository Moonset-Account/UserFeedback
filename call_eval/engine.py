"""Exact evaluation engines.

Two independent exact implementations share the minute semantics defined in
:mod:`call_eval.model`:

* :func:`evaluate_exhaustive` enumerates every joint outcome
  (switch vector x per-person delay draws) with its exact ``Fraction``
  weight and runs :func:`simulate_world` on each.  This is the transparent
  reference implementation.
* :func:`evaluate_dp` enumerates switch vectors and, for each one, runs a
  minute-by-minute aggregated distribution over per-person statuses, drawing
  each person's delay lazily at their first successful delivery.  States
  with identical status tuples are merged by summing weights.

Both return :class:`EvaluationResult` with exact rational curves; the test
suite differential-checks them on randomized small scenarios.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from typing import Any, Mapping, Sequence

from .model import (
    DelayDistribution,
    Member,
    Plan,
    Round,
    Scenario,
    Switch,
)

__all__ = [
    "EvaluationResult",
    "Comparison",
    "simulate_world",
    "has_valid_role_pair",
    "switch_assignment_weight",
    "evaluate_exhaustive",
    "evaluate_dp",
    "evaluate",
    "compare_plans",
    "build_scenario",
]

F0 = Fraction(0, 1)
F1 = Fraction(1, 1)
NONE = "none"


# ---------------------------------------------------------------------------
# Result objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvaluationResult:
    """Exact cumulative distribution of the assembly minute for one plan."""

    plan_name: str
    horizon: int
    cumulative: Mapping[int, Fraction]
    pmf: Mapping[int | str, Fraction]
    no_success_probability: Fraction
    total_weight: Fraction
    outcome_count: int
    method: str

    def curve(self, first_minute: int = 1) -> list[tuple[int, Fraction]]:
        """``(minute, P(success by minute))`` for minutes ``first..horizon``."""
        return [(t, self.cumulative[t]) for t in range(first_minute, self.horizon + 1)]

    def float_curve(self, first_minute: int = 1) -> list[tuple[int, float]]:
        return [(t, float(p)) for t, p in self.curve(first_minute)]

    @property
    def success_probability(self) -> Fraction:
        return self.cumulative[self.horizon]

    def probability_before(self, minute: int) -> Fraction:
        """P(success minute < ``minute``) — the literal "before minute t"."""
        if minute <= 0:
            return F0
        return self.cumulative[min(minute - 1, self.horizon)]

    def table(self, *, show_fractions: bool = True) -> str:
        lines = [
            f"Plan: {self.plan_name}  (horizon={self.horizon}, method={self.method}, "
            f"outcomes={self.outcome_count})",
            " minute | cumulative P(t)        | decimal   | percent",
            "--------+-------------------------+-----------+--------",
        ]
        for t in range(0, self.horizon + 1):
            p = self.cumulative[t]
            frac = f"{p.numerator}/{p.denominator}" if show_fractions else str(p)
            lines.append(
                f"  {t:>4}  | {frac:>23} | {float(p):.6f} | {100 * float(p):7.3f}%"
            )
        lines.append(
            f"P(no two-person role-valid assembly within {self.horizon} min) = "
            f"{self.no_success_probability} ({float(self.no_success_probability):.6f})"
        )
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_name": self.plan_name,
            "horizon": self.horizon,
            "method": self.method,
            "outcome_count": self.outcome_count,
            "cumulative": {str(t): str(p) for t, p in self.cumulative.items()},
            "pmf": {str(t): str(p) for t, p in self.pmf.items()},
            "no_success_probability": str(self.no_success_probability),
            "success_probability": str(self.success_probability),
        }


@dataclass(frozen=True)
class Comparison:
    """Pointwise comparison of two plans evaluated under one environment."""

    scenario_a: Scenario
    scenario_b: Scenario
    result_a: EvaluationResult
    result_b: EvaluationResult

    @property
    def delta(self) -> dict[int, Fraction]:
        return {
            t: self.result_a.cumulative[t] - self.result_b.cumulative[t]
            for t in range(self.scenario_a.horizon + 1)
        }

    def winner_at_horizon(self) -> str:
        pa = self.result_a.success_probability
        pb = self.result_b.success_probability
        if pa > pb:
            return "A"
        if pb > pa:
            return "B"
        return "tie"

    def table(self) -> str:
        a, b = self.result_a, self.result_b
        lines = [
            f"Comparison: A={a.plan_name!r} vs B={b.plan_name!r} (horizon={a.horizon})",
            " minute | P_A(<=t)  | P_B(<=t)  |  A - B",
            "--------+-----------+-----------+----------------",
        ]
        for t in range(1, a.horizon + 1):
            pa, pb = a.cumulative[t], b.cumulative[t]
            d = pa - pb
            lines.append(
                f"  {t:>4}  | {str(pa):>9} | {str(pb):>9} | {str(d):>12} "
                f"({float(d):+.4f})"
            )
        wa = a.success_probability
        wb = b.success_probability
        lines.append(
            f"By minute {a.horizon}: P_A={wa} ({float(wa):.4f}), "
            f"P_B={wb} ({float(wb):.4f}), winner={self.winner_at_horizon()}"
        )
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "A": self.result_a.to_dict(),
            "B": self.result_b.to_dict(),
            "delta": {str(t): str(d) for t, d in self.delta.items()},
            "winner_at_horizon": self.winner_at_horizon(),
        }


# ---------------------------------------------------------------------------
# Shared semantic helpers
# ---------------------------------------------------------------------------


def has_valid_role_pair(
    responded_persons: Sequence[str] | set[str] | frozenset[str],
    members: Mapping[str, Any],
    required_roles: Sequence[str],
) -> bool:
    """Whether ``responded_persons`` contain a distinct match for all slots.

    The required roles are filled in order by distinct people whose member
    record lists that role.  With exactly two required roles this is the
    one-primary + one-independent-reviewer condition; a single person holding
    both roles cannot fill two distinct slots.
    """
    people = list(responded_persons)
    n_slots = len(required_roles)
    if len(people) < n_slots:
        return False

    # adjacency[slot] = candidate person indices
    adjacency: list[list[int]] = []
    for role in required_roles:
        candidates = [i for i, pid in enumerate(people) if role in members[pid].roles]
        adjacency.append(candidates)

    used: set[int] = set()

    def backtrack(slot: int) -> bool:
        if slot == n_slots:
            return True
        for person_idx in adjacency[slot]:
            if person_idx in used:
                continue
            used.add(person_idx)
            if backtrack(slot + 1):
                return True
            used.discard(person_idx)
        return False

    return backtrack(0)


def switch_assignment_weight(switches: Sequence[Switch], tripped: Mapping[str, bool]) -> Fraction:
    weight = F1
    for sw in switches:
        p = sw.fault_probability
        weight *= p if tripped.get(sw.id, False) else F1 - p
    return weight


def _rounds_at(plan: Plan) -> dict[int, list[Round]]:
    grouped: dict[int, list[Round]] = defaultdict(list)
    for rnd in plan.rounds:
        grouped[rnd.at].append(rnd)
    return dict(sorted(grouped.items()))


def _call_delivers(
    switches: Sequence[Switch],
    tripped: Mapping[str, bool],
    round_name: str,
    contact: str,
) -> bool:
    for sw in switches:
        if sw.blocks(round_name, contact, bool(tripped.get(sw.id, False))):
            return False
    return True


# ---------------------------------------------------------------------------
# Deterministic world simulator (reference kernel)
# ---------------------------------------------------------------------------


def simulate_world(
    scenario: Scenario,
    tripped: Mapping[str, bool],
    delay_draws: Mapping[str, int],
) -> int | None:
    """Simulate one fully resolved outcome.

    ``tripped`` maps switch id to its persistent fault value;
    ``delay_draws`` maps each contacted member id to their single drawn delay.
    Returns the first minute at which the role-valid distinct pair is
    assembled, or ``None`` if that never happens through ``horizon``.
    """
    scenario.validate()
    plan = scenario.plan
    horizon = scenario.horizon
    rounds_at = _rounds_at(plan)

    first_delivery: dict[str, int] = {}
    receipt_minute: dict[str, int] = {}
    responded: set[str] = set()
    fired_backups: set[str] = set()

    def success_now() -> bool:
        if scenario.basis == "delivery":
            present = set(first_delivery)
        else:
            present = responded
        return has_valid_role_pair(present, scenario.members, scenario.required_roles)

    for t in range(horizon + 1):
        # Phase 1: receipts due at this minute are recorded first.
        for pid, rt in receipt_minute.items():
            if rt == t and pid not in responded:
                responded.add(pid)

        # Phase 2: backup rounds at t are decided with post-receipt state.
        calls_to_place: list[tuple[Round, str]] = []
        for rnd in rounds_at.get(t, ()):  # deterministic round order
            if rnd.backup is None:
                for pid in rnd.contacts:
                    calls_to_place.append((rnd, pid))
                continue
            if rnd.name in fired_backups:
                continue
            watched = rnd.backup.watched_ids(plan)
            if not any(wid in responded for wid in watched):
                # No receipt among the watched people -> backup path fires.
                fired_backups.add(rnd.name)
                for pid in rnd.contacts:
                    calls_to_place.append((rnd, pid))
            # A suppressed backup is simply never called.

        # Phase 3: place the calls (unconditional rounds + fired backups).
        for rnd, pid in calls_to_place:
            if not _call_delivers(scenario.switches, tripped, rnd.name, pid):
                continue  # shared fault switch blocks this call for the event
            if pid not in first_delivery:
                # First successful delivery anchors this person's one delay.
                first_delivery[pid] = t
                delay = int(delay_draws[pid])
                rt = t + delay
                receipt_minute[pid] = rt
                if rt <= t:  # zero-delay response inside the same minute
                    responded.add(pid)

        # Phase 4: assembly check after the full minute's processing.
        if success_now():
            return t

    return None


# ---------------------------------------------------------------------------
# Exhaustive joint-outcome enumeration
# ---------------------------------------------------------------------------


def _delay_choices(scenario: Scenario, contacted: Sequence[str]):
    """Return ``(person, [(delay, mass), ...])`` for contacted people."""
    choices = []
    for pid in contacted:
        dist = scenario.delay_for(pid)
        choices.append((pid, [(d, p) for d, p in dist.masses.items()]))
    return choices


def evaluate_exhaustive(scenario: Scenario) -> EvaluationResult:
    """Exact evaluation by enumerating every switch/delay joint outcome."""
    scenario.validate()
    horizon = scenario.horizon
    contacted = scenario.contacted_persons()
    switch_ids = [sw.id for sw in scenario.switches]
    delay_choices = _delay_choices(scenario, contacted)

    pmf: dict[int | str, Fraction] = {t: F0 for t in range(horizon + 1)}
    pmf[NONE] = F0
    total_weight = F0
    outcome_count = 0

    switch_options = list(product((False, True), repeat=len(switch_ids)))
    delay_option_lists = [opts for _, opts in delay_choices]

    for switch_bits in switch_options:
        tripped = dict(zip(switch_ids, switch_bits))
        w_switch = switch_assignment_weight(scenario.switches, tripped)
        if w_switch == 0:
            continue
        for delay_combo in product(*delay_option_lists):
            delay_draws = {
                pid: choice[0]
                for (pid, _), choice in zip(delay_choices, delay_combo)
            }
            w_delay = F1
            for choice in delay_combo:
                w_delay *= choice[1]
            world_weight = w_switch * w_delay
            if world_weight == 0:
                continue
            success_minute = simulate_world(scenario, tripped, delay_draws)
            bucket: int | str = success_minute if success_minute is not None else NONE
            pmf[bucket] = pmf.get(bucket, F0) + world_weight
            total_weight += world_weight
            outcome_count += 1

    cumulative = _prefix_curve(pmf, horizon)
    return EvaluationResult(
        plan_name=scenario.plan.name,
        horizon=horizon,
        cumulative=cumulative,
        pmf=dict(pmf),
        no_success_probability=pmf[NONE],
        total_weight=total_weight,
        outcome_count=outcome_count,
        method="enumerate",
    )


# ---------------------------------------------------------------------------
# Aggregated minute DP
# ---------------------------------------------------------------------------

# Status encoding per contacted person, as a pair ``(kind, value)``:
#   (0, 0)  unreached
#   (1, t)  reached, receipt due at minute t (pending)
#   (2, 0)  receipt already processed (responded)


def _statuses_success(status_key: tuple[tuple[int, int], ...], pids: Sequence[str],
                      members: Mapping[str, Any], required_roles: Sequence[str],
                      basis: str) -> bool:
    if basis == "delivery":
        present = {pids[i] for i, (kind, _) in enumerate(status_key) if kind != 0}
    else:
        present = {pids[i] for i, (kind, _) in enumerate(status_key) if kind == 2}
    return has_valid_role_pair(present, members, required_roles)


def _dp_for_switch_assignment(
    scenario: Scenario,
    tripped: Mapping[str, bool],
) -> tuple[dict[int, Fraction], Fraction]:
    """Delay-distribution DP for one fixed switch vector.

    Returns ``(pmf_by_minute, no_success_probability)`` with weights over the
    independent per-person delay draws (total mass 1).
    """
    horizon = scenario.horizon
    pids = scenario.contacted_persons()
    index = {pid: i for i, pid in enumerate(pids)}
    distributions = [scenario.delay_for(pid) for pid in pids]
    rounds_at = _rounds_at(scenario.plan)

    initial = tuple((0, 0) for _ in pids)
    active: dict[tuple[tuple[int, int], ...], Fraction] = {initial: F1}
    pmf: dict[int, Fraction] = {t: F0 for t in range(horizon + 1)}

    for t in range(horizon + 1):
        next_active: dict[tuple[tuple[int, int], ...], Fraction] = {}

        for state_key, state_weight in active.items():
            # Phase 1: record receipts due at minute t (receipt-first).
            statuses: list[tuple[int, int]] = list(state_key)
            for i, (kind, due) in enumerate(statuses):
                if kind == 1 and due == t:
                    statuses[i] = (2, 0)

            # Phase 2: decide backup rounds at t; collect calls to place.
            place: list[tuple[Round, str]] = []
            for rnd in rounds_at.get(t, ()):
                if rnd.backup is None:
                    place.extend((rnd, pid) for pid in rnd.contacts)
                    continue
                watched = rnd.backup.watched_ids(scenario.plan)
                has_receipt = any(
                    wid in index and statuses[index[wid]][0] == 2 for wid in watched
                )
                if not has_receipt:
                    place.extend((rnd, pid) for pid in rnd.contacts)

            # Phase 3: place calls; lazily branch each first delivery over
            # that person's single delay draw.
            frontier: list[tuple[tuple[tuple[int, int], ...], Fraction]] = [
                (tuple(statuses), state_weight)
            ]
            for rnd, pid in place:
                if not _call_delivers(scenario.switches, tripped, rnd.name, pid):
                    continue
                i = index[pid]
                expanded: list[tuple[tuple[tuple[int, int], ...], Fraction]] = []
                for key, weight in frontier:
                    kind, _ = key[i]
                    if kind != 0:
                        # Already reached: repeated call changes nothing and
                        # must not trigger a second delay draw.
                        expanded.append((key, weight))
                        continue
                    for delay, mass in distributions[i].masses.items():
                        new_status = (2, 0) if delay == 0 else (1, t + delay)
                        new_key_list = list(key)
                        new_key_list[i] = new_status
                        expanded.append((tuple(new_key_list), weight * mass))
                frontier = expanded

            # Phase 4: classify every resulting state.
            for key, weight in frontier:
                if _statuses_success(
                    key, pids, scenario.members, scenario.required_roles, scenario.basis
                ):
                    pmf[t] += weight
                else:
                    merged = next_active.get(key)
                    next_active[key] = weight if merged is None else merged + weight

        active = next_active

    no_success = sum(active.values(), F0)
    return pmf, no_success


def evaluate_dp(scenario: Scenario) -> EvaluationResult:
    """Exact evaluation via switch enumeration plus aggregated minute DP."""
    scenario.validate()
    horizon = scenario.horizon
    switch_ids = [sw.id for sw in scenario.switches]

    pmf_total: dict[int | str, Fraction] = {t: F0 for t in range(horizon + 1)}
    pmf_total[NONE] = F0
    total_weight = F0
    outcome_count = 0

    for switch_bits in product((False, True), repeat=len(switch_ids)):
        tripped = dict(zip(switch_ids, switch_bits))
        w_switch = switch_assignment_weight(scenario.switches, tripped)
        if w_switch == 0:
            continue
        pmf_delay, no_delay = _dp_for_switch_assignment(scenario, tripped)
        for t in range(horizon + 1):
            pmf_total[t] += w_switch * pmf_delay[t]
        pmf_total[NONE] += w_switch * no_delay
        total_weight += w_switch

    # Number of underlying joint switch x delay outcomes represented.
    outcome_count = 2 ** len(switch_ids)
    for pid in scenario.contacted_persons():
        outcome_count *= len(scenario.delay_for(pid).masses)

    cumulative = _prefix_curve(pmf_total, horizon)
    return EvaluationResult(
        plan_name=scenario.plan.name,
        horizon=horizon,
        cumulative=cumulative,
        pmf=dict(pmf_total),
        no_success_probability=pmf_total[NONE],
        total_weight=total_weight,
        outcome_count=outcome_count,
        method="dp",
    )


def _prefix_curve(pmf: Mapping[int | str, Fraction], horizon: int) -> dict[int, Fraction]:
    cumulative: dict[int, Fraction] = {}
    running = F0
    for t in range(horizon + 1):
        running += pmf.get(t, F0)
        cumulative[t] = running
    return cumulative


# ---------------------------------------------------------------------------
# Convenience construction and top-level API
# ---------------------------------------------------------------------------


def build_scenario(
    plan: Plan | dict[str, Any] | Sequence[Round],
    members: Mapping[str, Iterable[str]] | Mapping[str, Member],
    delays: Mapping[str, DelayDistribution | Mapping[int, RationalLike]] | None = None,
    switches: Sequence[Switch | Mapping[str, Any]] = (),
    *,
    horizon: int = 10,
    required_roles: Sequence[str] = ("primary", "reviewer"),
    basis: str = "receipt",
    default_delay: DelayDistribution | Mapping[int, RationalLike] | None = None,
    plan_name: str = "plan",
) -> Scenario:
    """Build a :class:`Scenario` from loose Python objects.

    ``members`` maps member id to either a :class:`Member` or an iterable of
    role strings.  ``delays`` maps member id to a
    :class:`DelayDistribution` or a ``{minute: probability}`` mapping;
    ``default_delay`` is used for contacted members missing from ``delays``.
    ``switches`` accepts :class:`Switch` or plain dicts understood by
    :meth:`Switch.create`.
    """
    if isinstance(plan, Plan):
        plan_obj = plan
    elif isinstance(plan, dict):
        from .io import plan_from_dict

        plan_obj = plan_from_dict(plan, default_name=plan_name)
    else:
        plan_obj = Plan.create(plan_name, list(plan))

    member_map: dict[str, Member] = {}
    for mid, value in members.items():
        if isinstance(value, Member):
            member_map[mid] = value
        else:
            member_map[mid] = Member.create(mid, value)

    def _as_dist(value: Any) -> DelayDistribution:
        if isinstance(value, DelayDistribution):
            return value
        return DelayDistribution(value)  # type: ignore[arg-type]

    delay_map: dict[str, DelayDistribution] = {}
    if delays:
        for pid, dist in delays.items():
            delay_map[pid] = _as_dist(dist)
    default_dist = _as_dist(default_delay) if default_delay is not None else None
    # Compute contacted persons from the resolved plan.
    contacted: list[str] = []
    seen: set[str] = set()
    for rnd in plan_obj.rounds:
        for pid in rnd.contacts:
            if pid not in seen:
                seen.add(pid)
                contacted.append(pid)
    if default_dist is not None:
        for pid in contacted:
            delay_map.setdefault(pid, default_dist)

    switch_tuple: list[Switch] = []
    for sw in switches:
        if isinstance(sw, Switch):
            switch_tuple.append(sw)
        else:
            switch_tuple.append(
                Switch.create(
                    sw["id"],
                    sw.get("fault_probability", sw.get("probability", sw.get("p", 0))),
                    sw.get("affects", ()),
                )
            )

    return Scenario(
        plan=plan_obj,
        members=member_map,
        delays=delay_map,
        switches=tuple(switch_tuple),
        horizon=int(horizon),
        required_roles=tuple(required_roles),
        basis=basis,
    )


def evaluate(scenario: Scenario, *, method: str = "dp") -> EvaluationResult:
    """Evaluate a scenario with ``method='dp'`` (default) or ``'enumerate'``."""
    if method == "dp":
        return evaluate_dp(scenario)
    if method == "enumerate":
        return evaluate_exhaustive(scenario)
    raise ValueError(f"unknown method {method!r}; use 'dp' or 'enumerate'")


def evaluate_plan(
    plan: Plan | dict[str, Any] | Sequence[Round],
    members: Mapping[str, Iterable[str]] | Mapping[str, Member],
    delays: Mapping[str, DelayDistribution | Mapping[int, Any]] | None = None,
    switches: Sequence[Switch | Mapping[str, Any]] = (),
    *,
    horizon: int = 10,
    required_roles: Sequence[str] = ("primary", "reviewer"),
    basis: str = "receipt",
    default_delay: DelayDistribution | Mapping[int, Any] | None = None,
    method: str = "dp",
    plan_name: str = "plan",
) -> EvaluationResult:
    """Convenience wrapper around :func:`build_scenario` + :func:`evaluate`."""
    scenario = build_scenario(
        plan,
        members,
        delays,
        switches,
        horizon=horizon,
        required_roles=required_roles,
        basis=basis,
        default_delay=default_delay,
        plan_name=plan_name,
    )
    return evaluate(scenario, method=method)


def compare_plans(
    plan_a: Plan | dict[str, Any] | Sequence[Round],
    plan_b: Plan | dict[str, Any] | Sequence[Round],
    *,
    members: Mapping[str, Iterable[str]] | Mapping[str, Member],
    delays: Mapping[str, DelayDistribution | Mapping[int, Any]] | None = None,
    switches: Sequence[Switch | Mapping[str, Any]] = (),
    horizon: int = 10,
    required_roles: Sequence[str] = ("primary", "reviewer"),
    basis: str = "receipt",
    default_delay: DelayDistribution | Mapping[int, Any] | None = None,
    method: str = "dp",
    name_a: str = "方案A",
    name_b: str = "方案B",
) -> Comparison:
    """Evaluate two plans under the same member/delay/switch environment."""
    scn_a = build_scenario(
        plan_a, members, delays, switches,
        horizon=horizon, required_roles=required_roles, basis=basis,
        default_delay=default_delay, plan_name=name_a,
    )
    scn_b = build_scenario(
        plan_b, members, delays, switches,
        horizon=horizon, required_roles=required_roles, basis=basis,
        default_delay=default_delay, plan_name=name_b,
    )
    res_a = evaluate(scn_a, method=method)
    res_b = evaluate(scn_b, method=method)
    return Comparison(scn_a, scn_b, res_a, res_b)
