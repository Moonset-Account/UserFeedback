"""Two-stage drill planning.

Stage 1 -- :meth:`DrillPlanner.select_roster`: choose the minimum-total-
maintenance-cost standby roster. Because maintenance cost is paid per
rostered guardian and costs are non-negative, the cheapest feasible roster is
exactly the set of guardians used by a minimum-cost conflict-free assignment
that covers every proof position in the nominal (no-outage) state.

Stage 2 -- :meth:`DrillPlanner.solve_scenario`: for each outage set, remove the
unreachable guardians from the candidate pool and compute a conflict-free
witness arrangement. If all positions are covered the scenario is feasible;
otherwise the exact maximum-fill arrangement is returned together with the
maximum fillable position count (the requested fallback output).

The default candidate pool for stage 2 is the selected roster
(``pool="roster"``). Pass ``pool="all"`` to solve a scenario against every
confirmed guardian (the "any possible roster" reading), or pass explicit
``candidate_ids``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .errors import DrillInputError, RosterInfeasibleError
from .model import DrillRequest, OutageScenario, SlotAssignment
from .solver import max_fill_assignment, min_cost_full_assignment


@dataclass(frozen=True)
class RosterPlan:
    """The cheapest standby roster and its nominal witness arrangement."""

    #: Roster guardian ids in lexicographic order.
    roster_ids: tuple[str, ...]
    #: Sum of maintenance costs of rostered (== used) guardians.
    total_maintenance_cost: Any
    #: slot_id -> guardian_id for the nominal full assignment.
    assignments: Mapping[str, str]
    slot_assignments: tuple[SlotAssignment, ...]
    maintenance_costs: Mapping[str, Any]

    def guardian_ids(self) -> tuple[str, ...]:
        return self.roster_ids


@dataclass(frozen=True)
class ScenarioPlan:
    """Result for one simultaneous-outage scenario."""

    scenario_id: str
    label: str | None
    total_positions: int
    #: Exact maximum number of positions fillable under this scenario.
    max_fillable: int
    #: Number of positions filled by the returned arrangement (== max_fillable).
    filled_positions: int
    #: True iff every position is covered by the returned arrangement.
    feasible: bool
    #: slot_id -> guardian_id for the (possibly partial) optimal arrangement.
    assignments: Mapping[str, str]
    slot_assignments: tuple[SlotAssignment, ...]
    #: Guardian ids that formed the candidate pool for this scenario.
    pool_guardian_ids: tuple[str, ...]
    #: Pool guardians removed because they belong to the outage set.
    unavailable_guardian_ids: tuple[str, ...]
    #: Outage ids that are not confirmed guardians (non-guardian members).
    ignored_member_ids: tuple[str, ...]


@dataclass(frozen=True)
class DrillPlan:
    """Complete planning result: one roster plus every scenario result."""

    request_name: str | None
    roster: RosterPlan
    scenarios: tuple[ScenarioPlan, ...] = field(default_factory=tuple)

    def scenario(self, scenario_id: str) -> ScenarioPlan:
        for result in self.scenarios:
            if result.scenario_id == scenario_id:
                return result
        raise KeyError(f"no outage scenario with id {scenario_id!r}")

    @property
    def all_scenarios_feasible(self) -> bool:
        return all(s.feasible for s in self.scenarios)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_name": self.request_name,
            "roster": {
                "roster_ids": list(self.roster.roster_ids),
                "total_maintenance_cost": self.roster.total_maintenance_cost,
                "assignments": dict(self.roster.assignments),
            },
            "scenarios": [
                {
                    "scenario_id": s.scenario_id,
                    "label": s.label,
                    "total_positions": s.total_positions,
                    "max_fillable": s.max_fillable,
                    "filled_positions": s.filled_positions,
                    "feasible": s.feasible,
                    "assignments": dict(s.assignments),
                    "pool_guardian_ids": list(s.pool_guardian_ids),
                    "unavailable_guardian_ids": list(s.unavailable_guardian_ids),
                    "ignored_member_ids": list(s.ignored_member_ids),
                }
                for s in self.scenarios
            ],
        }


class DrillPlanner:
    """Stateless-ish planner bound to one validated :class:`DrillRequest`."""

    def __init__(self, request: DrillRequest | Mapping[str, Any]) -> None:
        if isinstance(request, DrillRequest):
            self.request = request
        elif isinstance(request, Mapping):
            self.request = DrillRequest.from_mapping(request)
        else:
            raise DrillInputError(
                "DrillPlanner expects a DrillRequest or a mapping of request data"
            )
        self._slots = self.request.slots()
        self._index = self.request.guardian_index()
        self._cap_masks = self._build_cap_masks()
        self._conflict_masks = self._build_conflict_masks()
        self._costs = [g.maintenance_cost for g in self.request.guardians]

    # -- mask construction -------------------------------------------------

    def _build_cap_masks(self) -> list[int]:
        masks: list[int] = []
        for slot in self._slots:
            mask = 0
            for i, guardian in enumerate(self.request.guardians):
                if slot.proof_type in guardian.proof_types:
                    mask |= 1 << i
            masks.append(mask)
        return masks

    def _build_conflict_masks(self) -> list[int]:
        masks = [0] * len(self.request.guardians)
        for a, b in self.request.conflicts:
            ia = self._index[a]
            ib = self._index[b]
            masks[ia] |= 1 << ib
            masks[ib] |= 1 << ia
        return masks

    # -- stage 1 ------------------------------------------------------------

    def select_roster(self) -> RosterPlan:
        """Return the minimum-cost standby roster with a nominal full assignment.

        Raises :class:`RosterInfeasibleError` (carrying the max-fill diagnostic)
        if even all confirmed guardians cannot cover every position.
        """
        result = min_cost_full_assignment(
            self._cap_masks, self._conflict_masks, self._costs
        )
        total_positions = len(self._slots)
        if not result.feasible:
            max_result = max_fill_assignment(
                self._cap_masks,
                self._conflict_masks,
                len(self.request.guardians),
            )
            arrangement = {
                self._slots[i].slot_id: self.request.guardians[g].id
                for i, g in enumerate(max_result.assignment)
                if g >= 0
            }
            raise RosterInfeasibleError(
                "no conflict-free arrangement covers every proof position even "
                f"with all {len(self.request.guardians)} confirmed guardians; "
                f"maximum fillable positions = {max_result.max_filled}/"
                f"{total_positions}",
                max_fillable=max_result.max_filled,
                max_arrangement=arrangement,
                total_positions=total_positions,
            )

        assignments: dict[str, str] = {}
        slot_assignments: list[SlotAssignment] = []
        used_ids: set[str] = set()
        total_cost: Any = 0
        for slot, guardian_index in zip(self._slots, result.assignment):
            guardian = self.request.guardians[guardian_index]
            assignments[slot.slot_id] = guardian.id
            slot_assignments.append(SlotAssignment(slot=slot, guardian_id=guardian.id))
            used_ids.add(guardian.id)
            total_cost = total_cost + guardian.maintenance_cost

        costs = {g.id: g.maintenance_cost for g in self.request.guardians}
        return RosterPlan(
            roster_ids=tuple(sorted(used_ids)),
            total_maintenance_cost=total_cost,
            assignments=dict(assignments),
            slot_assignments=tuple(slot_assignments),
            maintenance_costs=costs,
        )

    # -- stage 2 ------------------------------------------------------------

    def solve_scenario(
        self,
        scenario: OutageScenario,
        *,
        roster: RosterPlan | None = None,
        candidate_ids: Sequence[str] | None = None,
    ) -> ScenarioPlan:
        """Compute the optimal (max-fill) arrangement for one outage scenario.

        Candidate pool resolution order: explicit ``candidate_ids``; else the
        given ``roster``; else all confirmed guardians.
        """
        if not isinstance(scenario, OutageScenario):
            raise DrillInputError(
                "scenario must be an OutageScenario instance; got "
                f"{type(scenario).__name__}"
            )

        if candidate_ids is not None:
            pool_ids = tuple(candidate_ids)
            unknown = [cid for cid in pool_ids if cid not in self._index]
            if unknown:
                raise DrillInputError(
                    f"candidate ids not in confirmed guardians: {unknown}"
                )
        elif roster is not None:
            pool_ids = roster.roster_ids
        else:
            pool_ids = tuple(g.id for g in self.request.guardians)

        unavailable = scenario.unavailable
        pool_set = set(pool_ids)
        lost = tuple(sorted(pool_set & unavailable))
        ignored = tuple(sorted(unavailable - set(self._index)))

        available_mask = 0
        for gid in pool_ids:
            if gid not in unavailable:
                available_mask |= 1 << self._index[gid]

        slot_caps = [cap & available_mask for cap in self._cap_masks]
        result = max_fill_assignment(
            slot_caps,
            self._conflict_masks,
            len(self.request.guardians),
        )

        assignments: dict[str, str] = {}
        slot_assignments: list[SlotAssignment] = []
        for slot, guardian_index in zip(self._slots, result.assignment):
            if guardian_index >= 0:
                guardian_id = self.request.guardians[guardian_index].id
                assignments[slot.slot_id] = guardian_id
                slot_assignments.append(
                    SlotAssignment(slot=slot, guardian_id=guardian_id)
                )
            else:
                slot_assignments.append(SlotAssignment(slot=slot, guardian_id=None))

        total_positions = len(self._slots)
        return ScenarioPlan(
            scenario_id=scenario.id,
            label=scenario.label,
            total_positions=total_positions,
            max_fillable=result.max_filled,
            filled_positions=result.max_filled,
            feasible=result.max_filled == total_positions,
            assignments=assignments,
            slot_assignments=tuple(slot_assignments),
            pool_guardian_ids=pool_ids,
            unavailable_guardian_ids=lost,
            ignored_member_ids=ignored,
        )

    def plan(self, *, pool: str = "roster") -> DrillPlan:
        """Run stage 1 then stage 2 for every configured outage scenario."""
        roster = self.select_roster()
        if pool == "roster":
            scenarios = tuple(
                self.solve_scenario(scenario, roster=roster)
                for scenario in self.request.outages
            )
        elif pool == "all":
            scenarios = tuple(
                self.solve_scenario(scenario) for scenario in self.request.outages
            )
        else:
            raise DrillInputError(
                f"unknown pool={pool!r}; expected 'roster' or 'all'"
            )
        return DrillPlan(
            request_name=self.request.name,
            roster=roster,
            scenarios=scenarios,
        )


# -- module-level convenience API -------------------------------------------


def plan_drill(
    request: DrillRequest | Mapping[str, Any], *, pool: str = "roster"
) -> DrillPlan:
    """Select the cheapest roster and solve every outage scenario."""
    return DrillPlanner(request).plan(pool=pool)


def select_min_cost_roster(
    request: DrillRequest | Mapping[str, Any],
) -> RosterPlan:
    """Only run stage 1: the minimum-cost feasible standby roster."""
    return DrillPlanner(request).select_roster()


def solve_outage_scenario(
    request: DrillRequest | Mapping[str, Any],
    scenario_id: str,
    *,
    pool: str = "roster",
) -> ScenarioPlan:
    """Solve a single configured outage scenario by id.

    With ``pool="roster"`` (default) the minimum-cost roster is selected first
    and witnesses are drawn from it. With ``pool="all"`` every confirmed
    guardian is eligible.
    """
    planner = DrillPlanner(request)
    scenario = next(
        (s for s in planner.request.outages if s.id == scenario_id), None
    )
    if scenario is None:
        raise KeyError(f"no outage scenario with id {scenario_id!r}")
    if pool == "roster":
        roster = planner.select_roster()
        return planner.solve_scenario(scenario, roster=roster)
    if pool == "all":
        return planner.solve_scenario(scenario)
    raise DrillInputError(f"unknown pool={pool!r}; expected 'roster' or 'all'")
