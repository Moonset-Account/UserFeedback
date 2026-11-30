"""Offline replay engine for cooling-maintenance orders.

The engine replays one submitted schedule cell by cell (一格一拍).  It never
moves a switch time and never rewinds a cell:

* cooling not allocated in a cell is lost -- it is never banked into the next
  cell;
* accumulated heat (the cabinet's stored thermal margin) can recede only
  through cooling actually allocated in the same cell, never more than the
  surplus delivery, and the margin may not go negative or above its design
  headroom;
* a cabinet may lean on its stored margin while a unit is off or spinning up.

Per-cell allocation, deterministic and documented
-------------------------------------------------
1. Availability.  A unit is at 0 % in its switch cell, at ``ramp_percent[k-1]``
   percent in the k-th cell after a switch, and at 100 % from
   ``switch + spin_up`` on.  Per-region ceilings and the nominal total ceiling
   are both scaled by that percentage (floor), so the unit's total delivery to
   all regions in one cell is bounded by its scaled total ceiling.
2. Mandatory cooling.  Each cabinet in a region needs ``max(0, heat - margin)``
   cooling in the cell, or its margin would go negative.  A unit's total output
   is capped by its scaled total ceiling even when it serves several regions,
   so a standby shared by two regions is split across them by one shared
   ceiling rather than counted twice.  Whether the mandatory needs can all be
   met is therefore a max-flow question over
   ``source -> unit (total ceiling) -> region (region ceiling) -> sink``.  It is
   solved lexicographically (regions saturated in declaration order), which is
   both capacity-exact -- it declares a shortfall only when no split of the
   shared ceilings can cover the combined demand -- and deterministic: when
   cooling is contested the earlier-declared region wins.  The first region
   that cannot be saturated is the failure region.
3. Cabinet distribution.  Cooling granted to a region is handed to its
   cabinets by urgency (lowest margin first, then cid), drawing from the
   region's units in declaration order.
4. Margin recharge.  Only after every region's mandatory demand is met is
   leftover cooling used to restore margins, most depleted cabinet first,
   never above the cabinet's margin capacity.
5. Failure.  The replay stops at the first cell where a region's mandatory
   demand cannot be met and reports that cell, that region, the cabinet left
   short under urgency ordering, and the shortfall.

This is a replay check under the stated allocation policy, not a cross-cell
optimiser: it answers "does this submitted order replay without a thermal
violation?" and reports the first cell and region where it does not.  Because
the policy is fixed, the verdict is reproducible for a given order.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .models import Cabinet, MaintenanceOrder, ReplayInputError, Switch, units_by_uid


@dataclass(frozen=True)
class Failure:
    """First point at which a submitted order cannot be replayed."""

    cell: int
    region: str
    cabinet: Optional[str]
    reason: str

    def describe(self) -> str:
        target = f"cabinet {self.cabinet!r} in " if self.cabinet else ""
        return f"cell {self.cell}, region {self.region!r}: {target}{self.reason}"


@dataclass(frozen=True)
class CellAllocation:
    """One cell's replay result.

    ``percent`` is each unit's availability percentage.  ``unit_to_region`` is
    the cooling that unit was allocated to that region (mandatory plus
    recharge).  ``cabinet[cid]`` is the cooling the cabinet actually received.
    ``margin_after[cid]`` is its thermal margin at the end of the cell.
    """

    cell: int
    percent: dict[str, int]
    unit_to_region: dict[tuple[str, str], int]
    cabinet: dict[str, int]
    margin_after: dict[str, int]


@dataclass(frozen=True)
class ReplayResult:
    """Outcome of a replay.

    ``min_margin`` is the lowest end-of-cell thermal margin reached by any
    cabinet during the replay, and ``min_margin_at`` is the ``(cid, cell)``
    where it first occurred.  (The initial margin is therefore only reported
    if some cell ends at that same level.)
    """

    feasible: bool
    failure: Optional[Failure] = None
    cells: tuple[CellAllocation, ...] = field(default_factory=tuple)
    min_margin: Optional[int] = None
    min_margin_at: Optional[tuple[str, int]] = None

    @property
    def first_failure(self) -> Optional[Failure]:
        return self.failure

    def describe_failure(self) -> str:
        if self.failure is None:
            return "order replays cleanly"
        return self.failure.describe()


class _MaxFlow:
    """Deterministic Dinic max-flow over a small graph.

    Edge lists are mutable ``[to, residual, reverse_index]`` triples so flows
    can be read back after ``run``.
    """

    def __init__(self, size: int) -> None:
        self.size = size
        self.graph: list[list[list[int]]] = [[] for _ in range(size)]

    def add_edge(self, u: int, v: int, cap: int) -> list[int]:
        forward = [v, cap, len(self.graph[v])]
        backward = [u, 0, len(self.graph[u])]
        self.graph[u].append(forward)
        self.graph[v].append(backward)
        return forward

    def run(self, source: int, sink: int) -> int:
        flow = 0
        while True:
            level = [-1] * self.size
            level[source] = 0
            queue = deque([source])
            while queue:
                u = queue.popleft()
                for v, cap, _ in self.graph[u]:
                    if cap > 0 and level[v] < 0:
                        level[v] = level[u] + 1
                        queue.append(v)
            if level[sink] < 0:
                return flow
            cursor = [0] * self.size

            def push(u: int, available: int) -> int:
                if u == sink:
                    return available
                while cursor[u] < len(self.graph[u]):
                    edge = self.graph[u][cursor[u]]
                    v, cap, rev = edge
                    if cap > 0 and level[v] == level[u] + 1:
                        sent = push(v, min(available, cap))
                        if sent:
                            edge[1] -= sent
                            self.graph[v][rev][1] += sent
                            return sent
                    cursor[u] += 1
                return 0

            while True:
                sent = push(source, 1 << 60)
                if not sent:
                    break
                flow += sent


def _availability(unit_id: str, cell: int, switches: tuple[Switch, ...],
                  ramp: tuple[int, ...], spin_up: int) -> int:
    """Availability percentage of ``unit_id`` at ``cell``.

    The switch cell is offline (0 %).  The following ``spin_up - 1`` cells run
    at the ramp percentages, taking the minimum over any overlaps.  From
    ``switch + spin_up`` the unit is back at 100 %.
    """
    pct = 100
    for sw in switches:
        if sw.unit != unit_id:
            continue
        offset = cell - sw.cell
        if offset == 0:
            return 0
        if 0 < offset < spin_up:
            pct = min(pct, ramp[offset - 1])
    return pct


def replay(order: MaintenanceOrder) -> ReplayResult:
    """Replay ``order`` cell by cell; return feasibility and allocations."""
    by_uid = units_by_uid(order.units)
    ramps = {uid: unit.ramp_for(order.spin_up) for uid, unit in by_uid.items()}
    horizon = order.cells

    region_cabs: dict[str, list[Cabinet]] = {region: [] for region in order.regions}
    for cab in order.cabinets:
        region_cabs[cab.region].append(cab)
    for cabs in region_cabs.values():
        cabs.sort(key=lambda c: c.cid)

    margin = {cab.cid: cab.initial_margin for cab in order.cabinets}
    trace: list[CellAllocation] = []

    best: Optional[tuple[int, str, int]] = None

    for cell in range(horizon):
        percent: dict[str, int] = {}
        unit_limit: dict[str, int] = {}
        edge_cap: dict[tuple[str, str], int] = {}
        for unit in order.units:
            pct = _availability(unit.uid, cell, order.switches,
                                ramps[unit.uid], order.spin_up)
            percent[unit.uid] = pct
            unit_limit[unit.uid] = unit.nominal_cell_limit * pct // 100
            for region, cap in unit.capacity.items():
                edge_cap[(unit.uid, region)] = cap * pct // 100

        demand = {
            region: sum(max(0, cab.heat[cell] - margin[cab.cid])
                        for cab in cabs)
            for region, cabs in region_cabs.items()
        }

        granted, inflow = _mandatory_routing(order, unit_limit, edge_cap, demand)
        for region in order.regions:
            if inflow[region] >= demand[region]:
                continue
            cabinet = _first_uncovered(region_cabs[region], margin, cell,
                                       inflow[region])
            missing = demand[region] - inflow[region]
            return ReplayResult(
                feasible=False,
                failure=Failure(
                    cell=cell,
                    region=region,
                    cabinet=cabinet,
                    reason=(
                        f"mandatory cooling short by {missing} unit(s): the "
                        f"region needs {demand[region]} and is routed "
                        f"{inflow[region]} at this cell once earlier regions, "
                        f"per-region ceilings and each shared unit's total "
                        f"ceiling are respected"
                    ),
                ),
                cells=tuple(trace),
                min_margin=None if best is None else best[0],
                min_margin_at=None if best is None else (best[1], best[2]),
            )

        delivered = _distribute(order, region_cabs, margin, cell, granted)
        assigned = dict(granted)
        used = _unit_usage(order, assigned)

        provisional = {
            cab.cid: margin[cab.cid] + delivered[cab.cid] - cab.heat[cell]
            for cab in order.cabinets
        }
        for region in order.regions:
            for cab in sorted(region_cabs[region],
                              key=lambda c: (provisional[c.cid], c.cid)):
                headroom = cab.effective_margin_capacity - provisional[cab.cid]
                if headroom <= 0:
                    continue
                got = _recharge(order, region, headroom, edge_cap,
                                unit_limit, assigned, used)
                delivered[cab.cid] += got
                provisional[cab.cid] += got

        for cab in order.cabinets:
            new_margin = margin[cab.cid] + delivered[cab.cid] - cab.heat[cell]
            if not 0 <= new_margin <= cab.effective_margin_capacity:
                raise ReplayInputError(
                    f"internal error: cabinet {cab.cid!r} margin {new_margin} "
                    f"outside [0, {cab.effective_margin_capacity}] at cell {cell}"
                )
            margin[cab.cid] = new_margin
            if best is None or new_margin < best[0]:
                best = (new_margin, cab.cid, cell)

        trace.append(
            CellAllocation(
                cell=cell,
                percent=percent,
                unit_to_region={k: v for k, v in assigned.items() if v > 0},
                cabinet=dict(delivered),
                margin_after=dict(margin),
            )
        )

    return ReplayResult(
        feasible=True,
        cells=tuple(trace),
        min_margin=None if best is None else best[0],
        min_margin_at=None if best is None else (best[1], best[2]),
    )


def _mandatory_routing(order, unit_limit, edge_cap, demand):
    """Route mandatory cooling capacity-exactly, lexicographically by region.

    Each unit is a node with its scaled total ceiling; each region is a node
    with its own demand and each unit->region arc carries the scaled per-region
    ceiling.  Regions are saturated one at a time in declaration order and the
    flow is re-augmented after each, so the earlier region keeps its share when
    a shared unit is contested.  A later region's flow can only be built on
    residual capacity, never by evicting an earlier region's flow.

    Returns ``(flow, inflow)`` where ``flow[(uid, region)]`` is the cooling the
    unit delivers to that region and ``inflow[region]`` is the region's total.
    """
    units = [unit.uid for unit in order.units]
    regions = list(order.regions)
    source = 0
    u_index = {uid: 1 + i for i, uid in enumerate(units)}
    r_index = {region: 1 + len(units) + i for i, region in enumerate(regions)}
    sink = 1 + len(units) + len(regions)
    network = _MaxFlow(sink + 1)

    for uid in units:
        if unit_limit[uid] > 0:
            network.add_edge(source, u_index[uid], unit_limit[uid])
    arcs: dict[tuple[str, str], tuple[list[int], int]] = {}
    for region in regions:
        for uid in order.regions[region]:
            key = (uid, region)
            cap = min(edge_cap[key], unit_limit[uid])
            if cap > 0:
                arcs[key] = (network.add_edge(u_index[uid], r_index[region],
                                              cap), cap)
    for region in regions:
        if demand[region] > 0:
            network.add_edge(r_index[region], sink, demand[region])
            network.run(source, sink)

    flow: dict[tuple[str, str], int] = {}
    inflow: dict[str, int] = {region: 0 for region in regions}
    for (uid, region), (edge, cap) in arcs.items():
        sent = cap - edge[1]
        if sent:
            flow[(uid, region)] = sent
            inflow[region] += sent
    return flow, inflow


def _first_uncovered(cabs: Sequence[Cabinet], margin, cell: int,
                     available: int) -> Optional[str]:
    """First cabinet in urgency order whose heat cannot be fully covered."""
    left = available
    for cab in sorted(cabs, key=lambda c: (margin[c.cid], c.cid)):
        need = max(0, cab.heat[cell] - margin[cab.cid])
        if need > left:
            return cab.cid
        left -= need
    return cabs[0].cid if cabs else None


def _distribute(order, region_cabs, margin, cell, granted):
    """Hand each region's granted cooling to its cabinets, urgent first."""
    delivered = {cab.cid: 0 for cabs in region_cabs.values() for cab in cabs}
    for region in order.regions:
        pool = {uid: granted.get((uid, region), 0) for uid in order.regions[region]}
        for cab in sorted(region_cabs[region],
                          key=lambda c: (margin[c.cid], c.cid)):
            need = max(0, cab.heat[cell] - margin[cab.cid])
            got = 0
            for uid in order.regions[region]:
                if got >= need:
                    break
                take = min(need - got, pool[uid])
                if take <= 0:
                    continue
                pool[uid] -= take
                delivered[cab.cid] += take
                got += take
            if got < need:  # pragma: no cover - granted total equals demand
                raise ReplayInputError(
                    f"internal error: region {region!r} cabinet {cab.cid!r} "
                    f"short {need - got} in cell {cell}"
                )
    return delivered


def _unit_usage(order, assigned):
    used: dict[str, int] = {unit.uid: 0 for unit in order.units}
    for (uid, _region), qty in assigned.items():
        used[uid] += qty
    return used


def _recharge(order, region, need, edge_cap, unit_limit, assigned, used):
    """Draw a region's spare cooling for margin recharge."""
    got = 0
    for uid in order.regions[region]:
        if got >= need:
            break
        key = (uid, region)
        spare_edge = edge_cap[key] - assigned.get(key, 0)
        spare_unit = unit_limit[uid] - used[uid]
        take = min(need - got, spare_edge, spare_unit)
        if take <= 0:
            continue
        assigned[key] = assigned.get(key, 0) + take
        used[uid] += take
        got += take
    return got
