"""Joint-feasibility analysis for the sealed-box records.

Vocabulary for one exit-and-return event
----------------------------------------
An event is a specified ``OUT`` leg and the later ``IN`` leg of the *same*
item in the same box.  Define ``delta = mass_after - mass_before`` for that
item at that event.  A "mass change" at the event means ``delta != 0``.

The record set constrains ``delta`` to a set of integers.  This module
computes the exact integer interval ``[lo, hi]`` of possible ``delta`` over
*all* readings of the full record set, then answers the brief's question
"is a mass change necessary, possible, or cannot be established":

``NECESSARY`` (必然)   ``0`` is not attainable but some non-zero ``delta`` is:
                       every consistent reading forces ``delta != 0``, so a
                       mass change at this event certainly happened.  (Other
                       events may also be forced; this says nothing about
                       where else a change occurred.)
``POSSIBLE``  (可能)   both ``0`` and some non-zero ``delta`` are attainable:
                       a mass change is consistent with the records but not
                       forced by them.
``IMPOSSIBLE``(无法成立) only ``delta == 0`` is attainable: no consistent
                       reading allows a mass change, so one cannot be
                       established.
``INFEASIBLE``         even allowing this item to change gives no consistent
                       reading; the conflict reported by :func:`check` must be
                       resolved first.  Nothing can be established about this
                       event on its own.

This is a statement about the records, never about intent.  The module only
applies the conservation statement "each item has one invariant mass" and
the declared scale / tare tolerance model; it makes no claim about whether
anybody tampered with anything.

Splitting one item
------------------
To answer the question, the queried item ``X`` is given two integer mass
variables ``pre`` and ``post`` (one up to the ``OUT`` leg, one from the
``IN`` leg onwards); every other item keeps a single mass and is therefore
conserved across the whole record set.  The exact range of ``post - pre`` is
then obtained with branch-and-bound over integer domains.

Conflict attribution
--------------------
When the non-split model already has no consistent reading, :func:`check`
lists the weighing records and hand-over actions implicated in the conflict:

* a *minimal inconsistent core* -- the smallest set of weighing records that
  has no solution while every proper subset does;
* *necessity probes* -- records whose removal makes the rest feasible;
* the hand-over legs bracketed by those records.

These probes only drop or combine the supplied records; they never invent
data and never search outside the recorded values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .build import BuiltModel, build_model
from .conflict import greedy_inconsistent_core, minimal_inconsistent_core
from .models import ModelError, Scenario
from .solver import SolverLimit, is_feasible, solve, value_range

# ---- three-valued labels about a mass CHANGE at the event ---------------
NECESSARY = "NECESSARY"      # 必然: every reading forces delta != 0
POSSIBLE = "POSSIBLE"        # 可能: delta == 0 and delta != 0 both attainable
IMPOSSIBLE = "IMPOSSIBLE"    # 无法成立: only delta == 0 attainable
INFEASIBLE = "INFEASIBLE"    # the whole record set has no consistent reading

STATUS_WORDS = {
    NECESSARY: "mass change is necessary",
    POSSIBLE: "mass change is possible but not forced",
    IMPOSSIBLE: "mass change cannot be established",
    INFEASIBLE: "record set is inconsistent; cannot evaluate the event",
}


@dataclass
class EventVerdict:
    """Outcome of "is a mass change at ``item`` across this excursion
    necessary, possible, or cannot be established?"."""

    box_id: str
    item_id: str
    out_leg_id: str
    in_leg_id: str
    status: str
    delta_range: Optional[Tuple[int, int]]  # exact range of (after - before)
    feasible: bool
    note: str = ""

    @property
    def change_forced(self) -> bool:
        return self.status == NECESSARY

    @property
    def change_excluded(self) -> bool:
        return self.status == IMPOSSIBLE

    def to_dict(self) -> dict:
        return {
            "box_id": self.box_id,
            "item_id": self.item_id,
            "out_leg_id": self.out_leg_id,
            "in_leg_id": self.in_leg_id,
            "status": self.status,
            "status_word": STATUS_WORDS[self.status],
            "delta_range": list(self.delta_range) if self.delta_range else None,
            "feasible": self.feasible,
            "note": self.note,
        }

    def __str__(self) -> str:
        rng = "n/a" if self.delta_range is None else f"[{self.delta_range[0]}, {self.delta_range[1]}]"
        return (
            f"{self.status} ({STATUS_WORDS[self.status]}); item {self.item_id!r} "
            f"of box {self.box_id!r}, delta range {rng}"
        )


@dataclass
class ConflictReport:
    """Why the record set has no consistent reading."""

    feasible: bool
    message: str = ""
    #: records whose presence alone is required for infeasibility
    triggered_records: List[str] = field(default_factory=list)
    #: hand-over legs bracketed by the triggered records
    implicated_legs: List[str] = field(default_factory=list)
    #: per-record human-readable probe outcome
    detail: List[str] = field(default_factory=list)
    #: an irreducible inconsistent set of record ids
    minimal_core: List[str] = field(default_factory=list)
    #: True when every record in the core is feasible on its own (the
    #: "each reading explainable, jointly not" situation).  Always False when
    #: the record set is feasible, since there is then no core at all.
    core_individually_explainable: bool = False

    def to_dict(self) -> dict:
        return {
            "feasible": self.feasible,
            "message": self.message,
            "triggered_records": list(self.triggered_records),
            "implicated_legs": list(self.implicated_legs),
            "detail": list(self.detail),
            "minimal_core": list(self.minimal_core),
            "core_individually_explainable": self.core_individually_explainable,
        }

    def __str__(self) -> str:
        if self.feasible:
            return "feasible: the record set has at least one consistent reading"
        lines = [f"INFEASIBLE: {self.message}"]
        if self.minimal_core:
            lines.append(
                "  minimal inconsistent core: " + ", ".join(self.minimal_core)
            )
        if self.implicated_legs:
            lines.append("  implicated hand-over legs: " + ", ".join(self.implicated_legs))
        for d in self.detail:
            lines.append("  - " + d)
        return "\n".join(lines)


# ---------------------------------------------------------------------------
def check(scenario: Scenario) -> ConflictReport:
    """Decide whether the whole record set has a consistent reading.

    Returns a :class:`ConflictReport` with ``feasible=True`` on success.  On
    failure it lists the weighing records and hand-over actions that the
    probes identify as jointly responsible.
    """
    model = build_model(scenario)
    all_cons = model.all_constraints()
    if is_feasible(model.domains, all_cons):
        return ConflictReport(feasible=True)

    detail: List[str] = []
    triggered: List[str] = []
    core_ids: List[str] = []

    # Minimal inconsistent core over weighing records.
    try:
        core_idx = minimal_inconsistent_core(model)
    except SolverLimit as exc:
        core_idx = []
        detail.append(f"core search skipped ({exc})")
    if core_idx:
        core_ids = [model.meta[i].record_id for i in core_idx]
        detail.append(
            "minimal inconsistent core: " + ", ".join(core_ids)
            + " -- every proper subset of these weighing records is feasible"
        )

    # Necessity probes: leave each weighing record out in turn.
    all_ids = [m.record_id for m in model.meta]
    for idx, meta in enumerate(model.meta):
        if meta.kind != "weighing":
            continue
        rest_ids = [r for r in all_ids if r != meta.record_id]
        reduced = model.all_constraints(rest_ids)
        try:
            rest_ok = is_feasible(model.domains, reduced)
        except SolverLimit as exc:
            detail.append(f"{meta.describe()}: probe skipped ({exc})")
            continue
        if rest_ok:
            triggered.append(meta.record_id)
            detail.append(
                f"{meta.describe()}: removing this record makes the rest "
                f"feasible -> required for the conflict"
            )

    if not core_ids:
        try:
            g = greedy_inconsistent_core(model)
        except SolverLimit as exc:
            g = []
            detail.append(f"greedy core skipped ({exc})")
        core_ids = [model.meta[i].record_id for i in g]
        if core_ids:
            detail.append(
                "irreducible inconsistent subset (no single record is "
                "necessary): " + ", ".join(core_ids)
            )

    implicated = _legs_implicated(scenario, triggered or core_ids)
    explainable = _individually_explainable(model, triggered or core_ids)
    return ConflictReport(
        feasible=False,
        message=(
            "the joint record set has no consistent reading although the "
            "triggered records are individually explainable"
        ),
        triggered_records=triggered,
        implicated_legs=implicated,
        detail=detail,
        minimal_core=core_ids,
        core_individually_explainable=explainable,
    )


def _individually_explainable(model: BuiltModel, record_ids: Sequence[str]) -> bool:
    by_id = {m.record_id: i for i, m in enumerate(model.meta)}
    for rid in record_ids:
        idx = by_id.get(rid)
        if idx is None:
            continue
        con = model.constraints[idx]
        names = sorted({n for n, _ in con.terms})
        if not is_feasible({n: model.domains[n] for n in names}, [con]):
            return False
    return True


def _legs_implicated(scenario: Scenario, record_ids: Sequence[str]) -> List[str]:
    by_record = {w.record_id: (chain, count)
                 for chain in scenario.chains
                 for count, w in chain.boundaries}
    leg_ids: List[str] = []
    for record_id in record_ids:
        entry = by_record.get(record_id)
        if entry is None:
            continue
        chain, count = entry
        for leg in chain.legs_between(0, count):
            if leg.leg_id not in leg_ids:
                leg_ids.append(leg.leg_id)
    return leg_ids


# ---------------------------------------------------------------------------
def evaluate_event(scenario: Scenario,
                   box_id: str,
                   item_id: str,
                   out_leg_id: str,
                   in_leg_id: str) -> EventVerdict:
    """Judge whether a mass change of ``item_id`` across one exit-and-return
    event of box ``box_id`` is NECESSARY, POSSIBLE, or cannot be established.

    Raises :class:`~evidence_recon.models.ModelError` if the event does not
    describe a plausible excursion of that item (unknown legs, wrong item or
    direction, or the item is back inside the box between the two legs).
    """
    chain = scenario.chain_map.get(box_id)
    if chain is None:
        raise ModelError(f"unknown box {box_id!r}")
    try:
        out_index = chain.leg_index(out_leg_id)
        in_index = chain.leg_index(in_leg_id)
    except ModelError as exc:
        raise ModelError(f"box {box_id!r}: {exc}") from None
    out_leg = chain.legs[out_index]
    in_leg = chain.legs[in_index]
    if out_leg.item_id != item_id or in_leg.item_id != item_id:
        raise ModelError(
            f"event legs do not both move item {item_id!r} "
            f"(got {out_leg.item_id!r} and {in_leg.item_id!r})"
        )
    if out_leg.direction != "OUT" or in_leg.direction != "IN":
        raise ModelError(
            f"event must be OUT then IN, got {out_leg.direction} then "
            f"{in_leg.direction}"
        )
    if in_index <= out_index:
        raise ModelError("the IN leg must come after the OUT leg")
    for idx in range(out_index + 1, in_index + 1):
        if item_id in chain.contents_at(idx):
            raise ModelError(
                f"item {item_id!r} is back inside the box between "
                f"{out_leg_id!r} and {in_leg_id!r}"
            )

    # Build the split model: the queried item gets independent masses before
    # the OUT leg and after the IN leg.  The conserved model (same mass on
    # both sides) is exactly the special case delta == 0, so this one model
    # answers all of NECESSARY / POSSIBLE / IMPOSSIBLE and detects the case
    # where even allowing a change here leaves the records inconsistent.
    split = build_model(scenario, split=(item_id, out_index, in_index))
    pre_name = split.pre_name
    post_name = split.post_name
    assert pre_name is not None and post_name is not None
    expr = {post_name: 1, pre_name: -1}
    try:
        rng = value_range(split.domains, split.all_constraints(), expr)
    except SolverLimit as exc:
        raise SolverLimit(
            f"could not decide the event within the search budget: {exc}"
        ) from None
    if rng is None:
        return EventVerdict(
            box_id=box_id,
            item_id=item_id,
            out_leg_id=out_leg_id,
            in_leg_id=in_leg_id,
            status=INFEASIBLE,
            delta_range=None,
            feasible=False,
            note=(
                "no consistent reading even when this item's mass is allowed "
                "to change; resolve the conflict reported by check() first"
            ),
        )

    lo, hi = rng
    # Can the mass be unchanged at all?  Can it change at all?
    change_possible = hi > 0
    change_negative = lo < 0
    unchanged_possible = lo <= 0 <= hi
    if unchanged_possible and (change_possible or change_negative):
        status = POSSIBLE
    elif not unchanged_possible:
        status = NECESSARY
    else:
        status = IMPOSSIBLE
    return EventVerdict(
        box_id=box_id,
        item_id=item_id,
        out_leg_id=out_leg_id,
        in_leg_id=in_leg_id,
        status=status,
        delta_range=(lo, hi),
        feasible=True,
        note=STATUS_WORDS[status],
    )


# ---------------------------------------------------------------------------
@dataclass
class Solution:
    values: Dict[str, int]
    tares: Dict[str, int]
    biases: Dict[str, int]
    items: Dict[str, int]


def find_solution(scenario: Scenario) -> Optional[Solution]:
    """One consistent assignment for the whole record set, or ``None``."""
    model = build_model(scenario)
    assignment = solve(model.domains, model.all_constraints())
    if assignment is None:
        return None
    tares: Dict[str, int] = {}
    biases: Dict[str, int] = {}
    items: Dict[str, int] = {}
    for name, value in assignment.items():
        if name.startswith("t:"):
            tares[name[2:]] = value
        elif name.startswith("b:"):
            biases[name[2:]] = value
        elif name.startswith("m:"):
            items[name[2:]] = value
    return Solution(values=assignment, tares=tares, biases=biases, items=items)
