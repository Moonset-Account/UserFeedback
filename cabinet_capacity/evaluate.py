"""Physical evaluation of a socket placement.

Pipeline (mirrors the problem statement):

1. For every active cord contribution, take the device-state harmonic
   phasor of order ``h`` and apply the input-given rotation matrix for the
   socket's phase at order ``h``.
2. Add transformed phasors **within the same order** (phasor superposition).
3. Compute conductor RMS as ``sqrt(sum_h |I_h|^2)`` - the sum-of-squares
   comparison against phase/neutral limits.
4. Expose the per-order squared contributions so a binding neutral (or
   phase) bottleneck can be explained order by order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import CabinetModel, Device, Scenario, Socket
from .phasors import apply_matrix, phasor_to_dict

# Relative tolerance for the at-limit boundary (floating point noise only).
LIMIT_REL_TOL = 1e-9


class PlacementError(ValueError):
    """A proposed placement references unknown devices/sockets or is malformed."""


@dataclass
class OrderContribution:
    order: int
    phasor: complex
    magnitude: float
    sum_sq: float
    share: float  # |I_h|^2 / sum_h |I_h|^2

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "phasor": phasor_to_dict(self.phasor),
            "magnitude": self.magnitude,
            "sum_sq": self.sum_sq,
            "share_of_sum_sq": self.share,
        }


@dataclass
class ConductorReport:
    conductor: str
    orders: dict[int, complex]
    limit: float | None = None

    @property
    def sum_sq(self) -> float:
        return sum(abs(z) ** 2 for z in self.orders.values())

    @property
    def rms(self) -> float:
        return math.sqrt(self.sum_sq)

    @property
    def utilization(self) -> float | None:
        if self.limit is None or self.limit <= 0:
            return None
        return self.rms / self.limit

    @property
    def within_limit(self) -> bool:
        if self.limit is None:
            return True
        return self.sum_sq <= self.limit ** 2 * (1.0 + LIMIT_REL_TOL) + 1e-12

    def order_contributions(self) -> list[OrderContribution]:
        total = self.sum_sq
        result = []
        for order in sorted(self.orders):
            z = self.orders[order]
            sq = abs(z) ** 2
            result.append(OrderContribution(
                order=order,
                phasor=z,
                magnitude=abs(z),
                sum_sq=sq,
                share=(sq / total) if total > 0.0 else 0.0,
            ))
        return result

    def to_dict(self, *, include_orders: bool = True) -> dict[str, Any]:
        util = self.utilization
        data: dict[str, Any] = {
            "conductor": self.conductor,
            "rms": self.rms,
            "sum_sq": self.sum_sq,
            "limit": self.limit,
            "utilization": util,
            "within_limit": self.within_limit,
        }
        if include_orders:
            data["order_contributions"] = [c.to_dict() for c in self.order_contributions()]
        return data


@dataclass
class CaseReport:
    """One scenario x one operating state evaluation."""

    scenario_id: str
    state_id: str
    conductors: dict[str, ConductorReport] = field(default_factory=dict)

    @property
    def feasible(self) -> bool:
        return all(c.within_limit for c in self.conductors.values())

    @property
    def bottleneck(self) -> tuple[str | None, float | None]:
        """Conductor with the largest RMS/limit utilization."""
        best_name: str | None = None
        best_util: float | None = None
        for name, report in self.conductors.items():
            util = report.utilization
            if util is None:
                continue
            if best_util is None or util > best_util:
                best_name, best_util = name, util
        return best_name, best_util

    def to_dict(self) -> dict[str, Any]:
        bottleneck_name, bottleneck_util = self.bottleneck
        return {
            "scenario_id": self.scenario_id,
            "state_id": self.state_id,
            "feasible": self.feasible,
            "bottleneck_conductor": bottleneck_name,
            "bottleneck_utilization": bottleneck_util,
            "conductors": {name: report.to_dict() for name, report in self.conductors.items()},
        }


@dataclass
class Evaluation:
    placement: list[dict[str, Any]]
    reports: list[CaseReport]
    state_ids: tuple[str, ...]
    scenario_ids: tuple[str, ...]

    @property
    def feasible(self) -> bool:
        return all(report.feasible for report in self.reports)

    def global_bottleneck(self) -> tuple[CaseReport, ConductorReport] | None:
        """The single binding case/conductor across all evaluated cases."""
        best_case: CaseReport | None = None
        best_conductor: ConductorReport | None = None
        best_util: float | None = None
        for case in self.reports:
            name, util = case.bottleneck
            if util is None or name is None:
                continue
            if best_util is None or util > best_util:
                best_util = util
                best_case = case
                best_conductor = case.conductors[name]
        if best_case is None or best_conductor is None:
            return None
        return best_case, best_conductor

    def to_dict(self, *, include_placement: bool = True) -> dict[str, Any]:
        bottleneck = self.global_bottleneck()
        bottleneck_dict: dict[str, Any] | None = None
        if bottleneck is not None:
            case, conductor = bottleneck
            bottleneck_dict = {
                "scenario_id": case.scenario_id,
                "state_id": case.state_id,
                "conductor": conductor.conductor,
                "rms": conductor.rms,
                "limit": conductor.limit,
                "utilization": conductor.utilization,
                "sum_sq": conductor.sum_sq,
                "order_contributions": [c.to_dict() for c in conductor.order_contributions()],
            }
        result: dict[str, Any] = {
            "feasible": self.feasible,
            "state_ids": list(self.state_ids),
            "scenario_ids": list(self.scenario_ids),
            "bottleneck": bottleneck_dict,
            "cases": [case.to_dict() for case in self.reports],
        }
        if include_placement:
            result["placement"] = self.placement
        return result


# ---------------------------------------------------------------------------
# Placement normalization
# ---------------------------------------------------------------------------

def normalize_placement(model: CabinetModel, placement: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and canonicalize a placement list.

    A placement item is ``{"device_id": str, "sockets": [id, id]}`` with the
    two distinct outlet ids used by the device's two power inputs.  Output is
    sorted by device id and socket ids are kept in the order given (the model
    treats the two cords symmetrically in normal sharing).
    """
    if not isinstance(placement, (list, tuple)):
        raise PlacementError("placement must be a list of {device_id, sockets} items")
    normalized: list[dict[str, Any]] = []
    seen_devices: set[str] = set()
    used_sockets: dict[str, str] = {}
    for index, item in enumerate(placement):
        owner = f"placement[{index}]"
        if not isinstance(item, dict):
            raise PlacementError(f"{owner} must be an object")
        device_id = item.get("device_id")
        if not isinstance(device_id, str) or device_id not in model.devices:
            raise PlacementError(f"{owner}: unknown device_id {device_id!r}")
        if device_id in seen_devices:
            raise PlacementError(f"device {device_id!r} appears more than once in placement")
        seen_devices.add(device_id)

        sockets_raw = item.get("sockets")
        if not isinstance(sockets_raw, (list, tuple)) or len(sockets_raw) != 2:
            raise PlacementError(f"device {device_id!r}: placement needs exactly 2 sockets")
        socket_ids = list(sockets_raw)
        if len(set(socket_ids)) != 2:
            raise PlacementError(f"device {device_id!r}: its two sockets must be distinct")
        for socket_id in socket_ids:
            if not isinstance(socket_id, str) or socket_id not in model.sockets:
                raise PlacementError(f"device {device_id!r}: unknown socket {socket_id!r}")
            socket = model.sockets[socket_id]
            if socket_id not in model.devices[device_id].connectable_sockets:
                raise PlacementError(
                    f"device {device_id!r} is not allowed to use socket {socket_id!r} "
                    f"(not in connectable_sockets)"
                )
            owner_device = used_sockets.get(socket_id)
            if owner_device is not None and owner_device != device_id:
                raise PlacementError(
                    f"socket {socket_id!r} is already used by device {owner_device!r}"
                )
            used_sockets[socket_id] = device_id
        normalized.append({"device_id": device_id, "sockets": socket_ids})
    normalized.sort(key=lambda p: p["device_id"])
    return normalized


# ---------------------------------------------------------------------------
# Contribution math (shared by the evaluator and the search DFS)
# ---------------------------------------------------------------------------

def cord_contribution(
    model: CabinetModel,
    device: Device,
    state_harmonics: dict[int, complex],
    socket: Socket,
    scale: float,
) -> dict[int, complex]:
    """Return the rotated per-order phasors injected by one cord.

    ``scale`` is the scalar current fraction applied to the device-state
    spectrum (normal share per cord, or the failover carry ratio).
    """
    out: dict[int, complex] = {}
    for order, phasor in state_harmonics.items():
        matrix = model.rotations.matrix_for(socket.phase, order)
        out[order] = scale * apply_matrix(matrix, phasor)
    return out


def option_case_contributions(
    model: CabinetModel,
    device: Device,
    socket_ids: tuple[str, str],
    scenario: Scenario,
    state_id: str,
) -> dict[str, dict[int, complex]]:
    """Contribution of one candidate device placement in one case.

    Returns ``{conductor: {order: complex}}`` where the same transformed cord
    phasor is booked both to the socket's phase conductor and to neutral.
    """
    if state_id not in device.states:
        raise PlacementError(
            f"device {device.id!r} has no state {state_id!r}; "
            f"known: {list(device.states)}"
        )
    harmonics = device.states[state_id].harmonics
    sockets = [model.sockets[sid] for sid in socket_ids]
    failed = set(scenario.failed_feeds)
    alive = [s for s in sockets if s.feed not in failed]

    contributions: dict[str, dict[int, complex]] = {c: {} for c in model.conductors}
    neutral = model.neutral

    def book(socket: Socket, scale: float) -> None:
        cord = cord_contribution(model, device, harmonics, socket, scale)
        phase_bucket = contributions[socket.phase]
        neutral_bucket = contributions[neutral]
        for order, phasor in cord.items():
            phase_bucket[order] = phase_bucket.get(order, 0j) + phasor
            neutral_bucket[order] = neutral_bucket.get(order, 0j) + phasor

    if len(alive) == 2:
        for socket in alive:
            book(socket, device.normal_share_each)
    elif len(alive) == 1:
        # Exactly one input path survived: the surviving input carries the
        # configured fraction of the whole device-state load.
        book(alive[0], device.carry_ratio)
    # len(alive) == 0: both paths are down in this combination -> no current.
    return contributions


def _reports_from_accumulators(
    model: CabinetModel,
    scenario: Scenario,
    state_id: str,
    accumulators: dict[str, dict[int, complex]],
) -> CaseReport:
    conductors: dict[str, ConductorReport] = {}
    for conductor in model.conductors:
        orders = dict(sorted(accumulators.get(conductor, {}).items()))
        conductors[conductor] = ConductorReport(
            conductor=conductor,
            orders=orders,
            limit=model.limits.get(conductor),
        )
    return CaseReport(scenario_id=scenario.id, state_id=state_id, conductors=conductors)


def evaluate_placement(
    model: CabinetModel,
    placement: Iterable[dict[str, Any]],
    *,
    state_id: str | None = None,
    scenario_ids: Iterable[str] | None = None,
) -> Evaluation:
    """Evaluate a concrete placement across scenarios and operating states.

    ``state_id=None`` evaluates every state defined on the devices (worst-case
    coverage).  ``scenario_ids`` restricts the listed failure combinations.
    """
    normalized = normalize_placement(model, placement)

    if state_id is not None and state_id not in model.state_ids:
        raise PlacementError(f"unknown state {state_id!r}; known states: {model.state_ids}")
    state_ids = (state_id,) if state_id is not None else model.state_ids

    if scenario_ids is None:
        scenarios = model.scenarios
    else:
        wanted = tuple(scenario_ids)
        by_id = {s.id: s for s in model.scenarios}
        missing = [sid for sid in wanted if sid not in by_id]
        if missing:
            raise PlacementError(f"unknown scenario id(s): {missing}; known: {[s.id for s in model.scenarios]}")
        scenarios = tuple(by_id[sid] for sid in wanted)

    # acc[case_key][conductor][order]
    accumulators: dict[tuple[str, str], dict[str, dict[int, complex]]] = {
        (scenario.id, sid): {c: {} for c in model.conductors}
        for scenario in scenarios for sid in state_ids
    }

    for item in normalized:
        device = model.devices[item["device_id"]]
        for scenario in scenarios:
            for sid in state_ids:
                if sid not in device.states:
                    raise PlacementError(
                        f"device {device.id!r} has no state {sid!r}; states must be shared "
                        f"across devices for whole-cabinet evaluation"
                    )
                delta = option_case_contributions(
                    model, device, tuple(item["sockets"]), scenario, sid
                )
                acc = accumulators[(scenario.id, sid)]
                for conductor, order_map in delta.items():
                    bucket = acc[conductor]
                    for order, phasor in order_map.items():
                        bucket[order] = bucket.get(order, 0j) + phasor

    reports = [
        _reports_from_accumulators(model, scenario, sid, accumulators[(scenario.id, sid)])
        for scenario in scenarios
        for sid in state_ids
    ]
    return Evaluation(
        placement=normalized,
        reports=reports,
        state_ids=state_ids,
        scenario_ids=tuple(s.id for s in scenarios),
    )
