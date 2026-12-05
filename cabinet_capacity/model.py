"""Input document model, parsing and validation for the cabinet capacity tool.

The input is a plain JSON object (see ``examples/synthetic_cabinet.json`` and
README.md for the full schema).  Every physical convention that is not fixed
by the problem statement is represented explicitly in the document:

* ``rotation_matrices`` - the matrices the problem asks us to apply to each
  order's phasors (per phase, optionally per order);
* ``limits`` - RMS ampere limits for phases A/B/C and the neutral N;
* ``scenarios`` - the listed failure combinations (sets of failed feed ids);
* device ``carry_ratio`` - fraction of the device state current carried by
  the surviving input after one feed path fails.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .phasors import PhasorError, RotationTable, parse_phasor, standard_order_matrices

DEFAULT_PHASES = ("A", "B", "C")
DEFAULT_NEUTRAL = "N"
DEFAULT_CARRY_RATIO = 1.0
DEFAULT_NORMAL_SHARE_EACH = 0.5
DEFAULT_REQUIRE_CROSS_FEED = True


class ModelError(ValueError):
    """The input document is missing required data or is inconsistent."""


@dataclass(frozen=True)
class Socket:
    id: str
    phase: str
    feed: str | None = None
    label: str = ""

    @property
    def group(self) -> str:
        """Failure group of this outlet.

        Sockets that do not declare a feed are each their own always-distinct
        group (an ungrouped outlet can never be part of a listed feed loss).
        """
        return self.feed if self.feed is not None else f"__socket__:{self.id}"


@dataclass(frozen=True)
class DeviceState:
    state_id: str
    harmonics: dict[int, complex]
    description: str = ""


@dataclass(frozen=True)
class Device:
    id: str
    states: dict[str, DeviceState]
    connectable_sockets: tuple[str, ...]
    carry_ratio: float
    normal_share_each: float
    description: str = ""


@dataclass(frozen=True)
class Scenario:
    id: str
    failed_feeds: tuple[str, ...]
    description: str = ""


@dataclass(frozen=True)
class CabinetModel:
    title: str
    phases: tuple[str, ...]
    neutral: str
    limits: dict[str, float | None]
    sockets: dict[str, Socket]
    devices: dict[str, Device]
    scenarios: tuple[Scenario, ...]
    rotations: RotationTable
    require_cross_feed: bool
    default_state: str | None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def conductors(self) -> tuple[str, ...]:
        return self.phases + (self.neutral,)

    @property
    def state_ids(self) -> tuple[str, ...]:
        """Global operating-state vocabulary in first-seen order."""
        seen: list[str] = []
        for device in self.devices.values():
            for state_id in device.states:
                if state_id not in seen:
                    seen.append(state_id)
        return tuple(seen)

    def feed_ids(self) -> tuple[str, ...]:
        return tuple(sorted({s.feed for s in self.sockets.values() if s.feed is not None}))


def load_input(path: str | Path) -> dict[str, Any]:
    """Load a JSON input document from disk (UTF-8)."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ModelError(f"cannot read input file {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ModelError("input document must be a JSON object")
    return data


def _finite_positive(value: Any, what: str, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelError(f"{what} must be a number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ModelError(f"{what} must be finite")
    if allow_zero:
        if result < 0:
            raise ModelError(f"{what} must be non-negative, got {result}")
    elif result <= 0:
        raise ModelError(f"{what} must be positive, got {result}")
    return result


def _parse_harmonics(raw: Any, owner: str) -> dict[int, complex]:
    if not isinstance(raw, dict) or not raw:
        raise ModelError(f"{owner}: 'harmonics' must be a non-empty object keyed by order")
    harmonics: dict[int, complex] = {}
    for order_key, phasor_raw in raw.items():
        try:
            order = int(str(order_key))
        except (TypeError, ValueError) as exc:
            raise ModelError(f"{owner}: harmonic order key {order_key!r} is not an integer") from exc
        if order < 1:
            raise ModelError(f"{owner}: harmonic order must be >= 1, got {order}")
        if order in harmonics:
            raise ModelError(f"{owner}: duplicate harmonic order {order}")
        try:
            harmonics[order] = parse_phasor(phasor_raw)
        except PhasorError as exc:
            raise ModelError(f"{owner} order {order}: {exc}") from exc
    return dict(sorted(harmonics.items()))


def build_model(data: dict[str, Any]) -> CabinetModel:
    """Validate a raw input dict and build the immutable :class:`CabinetModel`."""
    if not isinstance(data, dict):
        raise ModelError("model input must be a JSON object")

    title = str(data.get("title", "untitled-cabinet"))

    phases_raw = data.get("phases", list(DEFAULT_PHASES))
    if not isinstance(phases_raw, list) or not phases_raw or not all(isinstance(p, str) and p for p in phases_raw):
        raise ModelError("'phases' must be a non-empty list of phase labels")
    phases = tuple(phases_raw)
    if len(set(phases)) != len(phases):
        raise ModelError(f"duplicate phase labels: {phases}")

    neutral = str(data.get("neutral", DEFAULT_NEUTRAL))
    if neutral in phases:
        raise ModelError(f"neutral label {neutral!r} must differ from phase labels {phases}")
    conductors = phases + (neutral,)

    # ---- limits ---------------------------------------------------------
    limits: dict[str, float | None] = {c: None for c in conductors}
    raw_limits = data.get("limits")
    if raw_limits is not None:
        if not isinstance(raw_limits, dict):
            raise ModelError("'limits' must be an object keyed by conductor label")
        for conductor, value in raw_limits.items():
            if conductor not in conductors:
                raise ModelError(
                    f"limit key {conductor!r} is not a conductor; expected one of {conductors}"
                )
            if value is None:
                limits[conductor] = None
            else:
                limits[conductor] = _finite_positive(value, f"limits.{conductor}")
    for phase in phases:
        key = f"phase_limit_{phase.lower()}"
        if key in data and limits[phase] is None:
            limits[phase] = _finite_positive(data[key], key)
    if "phase_limits" in data:
        phase_limits = data["phase_limits"]
        if not isinstance(phase_limits, dict):
            raise ModelError("'phase_limits' must be an object keyed by phase")
        for phase, value in phase_limits.items():
            if phase not in phases:
                raise ModelError(f"phase_limits.{phase!r} is not one of {phases}")
            limits[phase] = _finite_positive(value, f"phase_limits.{phase}")
    if "neutral_limit" in data and limits[neutral] is None:
        limits[neutral] = _finite_positive(data["neutral_limit"], "neutral_limit")

    # ---- rotation matrices ---------------------------------------------
    raw_rotations = data.get("rotation_matrices")
    if raw_rotations is None and "phase_angles_deg" in data:
        angles = data["phase_angles_deg"]
        if not isinstance(angles, dict):
            raise ModelError("'phase_angles_deg' must be an object keyed by phase")
        orders = set()
        for device_raw in data.get("devices", []):
            for state_raw in _iter_state_raw(device_raw):
                orders.update(_harmonic_orders(state_raw))
        if not orders:
            orders = {1, 3, 5}
        raw_rotations = standard_order_matrices(
            {p: float(angles[p]) for p in phases if p in angles},
            sorted(orders),
            multiply_by_order=bool(data.get("order_rotation_multiply", True)),
        )
    try:
        rotations = RotationTable(raw_rotations, phases)
    except PhasorError as exc:
        raise ModelError(f"invalid rotation_matrices: {exc}") from exc

    # ---- sockets --------------------------------------------------------
    raw_sockets = data.get("sockets")
    if not isinstance(raw_sockets, list) or not raw_sockets:
        raise ModelError("'sockets' must be a non-empty list")
    sockets: dict[str, Socket] = {}
    for index, raw_socket in enumerate(raw_sockets):
        owner = f"sockets[{index}]"
        if not isinstance(raw_socket, dict):
            raise ModelError(f"{owner} must be an object")
        sid = raw_socket.get("id")
        if not isinstance(sid, str) or not sid:
            raise ModelError(f"{owner} needs a string 'id'")
        if sid in sockets:
            raise ModelError(f"duplicate socket id {sid!r}")
        phase = raw_socket.get("phase")
        if phase not in phases:
            raise ModelError(f"socket {sid!r} phase {phase!r} not in phases {phases}")
        feed = raw_socket.get("feed")
        if feed is not None and (not isinstance(feed, str) or not feed):
            raise ModelError(f"socket {sid!r}: 'feed' must be a non-empty string or null")
        label = str(raw_socket.get("label", ""))
        sockets[sid] = Socket(id=sid, phase=phase, feed=feed, label=label)

    # ---- global search / redundancy defaults ----------------------------
    redundancy = data.get("redundancy", {})
    if not isinstance(redundancy, dict):
        raise ModelError("'redundancy' must be an object")
    require_cross_feed = bool(redundancy.get("require_cross_feed", DEFAULT_REQUIRE_CROSS_FEED))

    default_carry = _finite_positive(
        data.get("default_carry_ratio", DEFAULT_CARRY_RATIO),
        "default_carry_ratio", allow_zero=True,
    )
    default_share = _finite_positive(
        data.get("default_normal_share_each", DEFAULT_NORMAL_SHARE_EACH),
        "default_normal_share_each",
    )
    if default_share > 1.0:
        raise ModelError("default_normal_share_each must be <= 1 (fraction of total state current)")

    default_state = data.get("default_state")
    if default_state is not None and not isinstance(default_state, str):
        raise ModelError("'default_state' must be a state id string")

    # ---- devices --------------------------------------------------------
    raw_devices = data.get("devices")
    if not isinstance(raw_devices, list) or not raw_devices:
        raise ModelError("'devices' must be a non-empty list")
    devices: dict[str, Device] = {}
    for index, raw_device in enumerate(raw_devices):
        owner = f"devices[{index}]"
        if not isinstance(raw_device, dict):
            raise ModelError(f"{owner} must be an object")
        did = raw_device.get("id")
        if not isinstance(did, str) or not did:
            raise ModelError(f"{owner} needs a string 'id'")
        if did in devices:
            raise ModelError(f"duplicate device id {did!r}")

        raw_states = raw_device.get("states")
        state_items = list(_iter_state_raw(raw_device))
        if raw_states is None and "harmonics" in raw_device:
            state_items = [{"id": raw_device.get("state_id", "default"),
                            "harmonics": raw_device["harmonics"]}]
        if not state_items:
            raise ModelError(f"device {did!r} needs at least one 'states' entry with harmonics")

        states: dict[str, DeviceState] = {}
        for state_raw in state_items:
            sid = state_raw.get("id") or state_raw.get("state")
            if not isinstance(sid, str) or not sid:
                raise ModelError(f"device {did!r}: each state needs a string 'id'")
            if sid in states:
                raise ModelError(f"device {did!r} has duplicate state {sid!r}")
            harmonics = _parse_harmonics(state_raw.get("harmonics"), f"device {did!r} state {sid!r}")
            states[sid] = DeviceState(
                state_id=sid,
                harmonics=harmonics,
                description=str(state_raw.get("description", "")),
            )

        connectable = raw_device.get("connectable_sockets")
        if not isinstance(connectable, list) or not connectable:
            raise ModelError(f"device {did!r}: 'connectable_sockets' must be a non-empty list")
        seen_sockets: set[str] = set()
        connectable_ids: list[str] = []
        for socket_id in connectable:
            if not isinstance(socket_id, str):
                raise ModelError(f"device {did!r}: connectable socket ids must be strings")
            if socket_id not in sockets:
                raise ModelError(f"device {did!r}: connectable socket {socket_id!r} does not exist")
            if socket_id in seen_sockets:
                raise ModelError(f"device {did!r}: duplicate connectable socket {socket_id!r}")
            seen_sockets.add(socket_id)
            connectable_ids.append(socket_id)
        if len(connectable_ids) < 2:
            raise ModelError(
                f"device {did!r}: dual-power placement needs at least 2 connectable sockets, "
                f"got {len(connectable_ids)}"
            )

        carry = raw_device.get("carry_ratio", default_carry)
        carry_value = _finite_positive(carry, f"device {did!r}.carry_ratio", allow_zero=True)
        share = raw_device.get("normal_share_each", default_share)
        share_value = _finite_positive(share, f"device {did!r}.normal_share_each")
        if share_value > 1.0:
            raise ModelError(f"device {did!r}: normal_share_each must be <= 1")

        devices[did] = Device(
            id=did,
            states=states,
            connectable_sockets=tuple(connectable_ids),
            carry_ratio=carry_value,
            normal_share_each=share_value,
            description=str(raw_device.get("description", "")),
        )

    if default_state is not None and default_state not in _union_state_ids(devices):
        raise ModelError(
            f"default_state {default_state!r} is not defined on any device; "
            f"known states: {_union_state_ids(devices)}"
        )

    # ---- scenarios ------------------------------------------------------
    raw_scenarios = data.get("scenarios")
    if raw_scenarios is None:
        raw_scenarios = [{"id": "normal", "failed_feeds": []}]
    if not isinstance(raw_scenarios, list) or not raw_scenarios:
        raise ModelError("'scenarios' must be a non-empty list")
    known_feeds = {s.feed for s in sockets.values() if s.feed is not None}
    scenarios: list[Scenario] = []
    scenario_ids: set[str] = set()
    for index, raw_scenario in enumerate(raw_scenarios):
        owner = f"scenarios[{index}]"
        if not isinstance(raw_scenario, dict):
            raise ModelError(f"{owner} must be an object")
        scid = raw_scenario.get("id")
        if not isinstance(scid, str) or not scid:
            raise ModelError(f"{owner} needs a string 'id'")
        if scid in scenario_ids:
            raise ModelError(f"duplicate scenario id {scid!r}")
        scenario_ids.add(scid)
        failed = raw_scenario.get("failed_feeds", [])
        if not isinstance(failed, list) or not all(isinstance(f, str) for f in failed):
            raise ModelError(f"scenario {scid!r}: 'failed_feeds' must be a list of feed ids")
        for feed in failed:
            if feed not in known_feeds:
                raise ModelError(
                    f"scenario {scid!r}: failed feed {feed!r} is not used by any socket; "
                    f"known feeds: {sorted(known_feeds)}"
                )
        scenarios.append(Scenario(
            id=scid,
            failed_feeds=tuple(failed),
            description=str(raw_scenario.get("description", "")),
        ))

    return CabinetModel(
        title=title,
        phases=phases,
        neutral=neutral,
        limits=limits,
        sockets=sockets,
        devices=devices,
        scenarios=tuple(scenarios),
        rotations=rotations,
        require_cross_feed=require_cross_feed,
        default_state=default_state,
        raw=data,
    )


def _iter_state_raw(device_raw: dict[str, Any]):
    states = device_raw.get("states")
    if isinstance(states, dict):
        for state_id, state_body in states.items():
            if isinstance(state_body, dict):
                yield {"id": state_id, **state_body}
            else:
                raise ModelError(f"device {device_raw.get('id')!r}: state {state_id!r} must be an object")
    elif isinstance(states, list):
        yield from states
    elif states is None and "harmonics" in device_raw:
        yield {"id": device_raw.get("state_id", "default"), "harmonics": device_raw["harmonics"]}


def _harmonic_orders(state_raw: dict[str, Any]) -> list[int]:
    harmonics = state_raw.get("harmonics", {})
    orders = []
    if isinstance(harmonics, dict):
        for key in harmonics:
            try:
                orders.append(int(str(key)))
            except (TypeError, ValueError):
                continue
    return orders


def _union_state_ids(devices: dict[str, Device]) -> tuple[str, ...]:
    seen: list[str] = []
    for device in devices.values():
        for state_id in device.states:
            if state_id not in seen:
                seen.append(state_id)
    return tuple(seen)
