"""Scenario model: dual-supply appliances, sockets, feeders, phases, capacity.

The physical picture
====================

Every appliance is dual-supply: it has **two power ends** (two power leads),
and each end is plugged into one socket.  Only one end - the *main* end - is
conducting in normal operation; the other end is connected but idle, and takes
over the full load if the main end's feed trips.  This is the "change-over"
behaviour of the problem: the load transfers seamlessly from one end to the
other.

A *socket* (插口) belongs to exactly one feeder (馈线) and one phase (相位).  A
*feeder* has a protective limit per phase; the load on a (feeder, phase) pair
is the sum of the power of every appliance end on a socket of that feeder and
phase.

What must hold at every step
============================

The job is only acceptable if, after every action, **either feed may trip
without warning and the room stays within its phase limits**.  Concretely, at
every slot:

1. each appliance's two ends sit on *different feeders*, so one feeder fault
   never leaves an appliance with no live end;
2. the *nominal* load (main ends only) fits every (feeder, phase) limit;
3. for every feeder ``F`` the *fault* load fits every surviving (feeder,
   phase) limit, where a fault on ``F`` moves every appliance whose main end
   sits on ``F`` onto its standby end.

The planner therefore has to check the fault of every feeder at every state of
the sequence, not just at the ends.

Modelling decisions (also in the README)
========================================

* One action = one power end moved from its socket to another socket that is
  in the appliance's ``allowed`` list.  Exactly one end moves per slot.
* Actions are one slot apart: the action at slot ``t`` produces the wiring of
  slot ``t`` and the appliance that moved draws its **surge** on that slot;
  from the next slot it draws its **run** power.  Slot 0 is the start wiring
  and draws no surge.
* Sockets are not consumed: a socket vacated by one end is free for another.
* Loads are per phase: an appliance's whole power goes to the phase of the
  socket its conducting end occupies.
* The *main* end is named in the scenario (主用插口) and the *target* wiring is
  given per appliance as its required ``main``/``standby`` sockets.

All power arithmetic is exact (``fractions.Fraction``); see :mod:`.loads`.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Mapping, Sequence

from .loads import (
    ZERO,
    LoadValueError,
    parse_non_negative,
)

PHASES = (0, 1, 2)


class ScenarioError(ValueError):
    """Raised when a scenario is structurally invalid."""


@dataclass(frozen=True)
class Socket:
    """A socket: one physical position carrying one feeder on one phase."""

    name: str
    feeder: str
    phase: int


@dataclass(frozen=True)
class Feeder:
    """A distribution feed with a per-phase protective limit."""

    name: str
    limits: Mapping[int, Fraction]


@dataclass(frozen=True)
class EndPair:
    """The two power ends of one appliance: the conducting and the standby end."""

    main: str
    standby: str


@dataclass(frozen=True)
class Appliance:
    """A dual-supply appliance with its power profile and allowed sockets."""

    name: str
    run: Fraction
    surge: Fraction
    start: EndPair
    target: EndPair
    allowed: tuple[str, ...]


@dataclass(frozen=True)
class Scenario:
    """A fully validated planning instance."""

    feeders: Mapping[str, Feeder]
    sockets: Mapping[str, Socket]
    appliances: tuple[Appliance, ...]

    def phases_on(self, feeder: str) -> frozenset[int]:
        """Phases that physically exist on *feeder* (it carries a socket there)."""
        return frozenset(s.phase for s in self.sockets.values() if s.feeder == feeder)

    def limit(self, feeder: str, phase: int) -> Fraction:
        """Protective limit of *feeder* on *phase*; zero if the phase is absent."""
        if phase not in self.phases_on(feeder):
            return ZERO
        return self.feeders[feeder].limits[phase]

    def socket_names(self) -> tuple[str, ...]:
        return tuple(sorted(self.sockets))

    def appliance_by_name(self, name: str) -> Appliance:
        for app in self.appliances:
            if app.name == name:
                return app
        raise KeyError(name)


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, what: str) -> Mapping:
    if not isinstance(value, Mapping):
        raise ScenarioError(f"{what} must be an object")
    return value


def _require_list(value: Any, what: str) -> Sequence:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ScenarioError(f"{what} must be a list")
    return value


def _require_str(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise ScenarioError(f"{what} must be a non-empty string")
    return value


def _parse_feeders(raw: Any) -> dict[str, Feeder]:
    feeders: dict[str, Feeder] = {}
    for index, item in enumerate(_require_list(raw, "feeders")):
        item = _require_mapping(item, f"feeder #{index}")
        name = _require_str(item.get("name"), f"feeder #{index} name")
        if name in feeders:
            raise ScenarioError(f"duplicate feeder name {name!r}")
        limits_raw = _require_mapping(item.get("limits"), f"feeder {name!r} limits")
        limits = {phase: ZERO for phase in PHASES}
        for key, value in limits_raw.items():
            try:
                phase = int(key)
            except (TypeError, ValueError) as exc:
                raise ScenarioError(
                    f"feeder {name!r}: phase key {key!r} is not an integer"
                ) from exc
            if phase not in PHASES:
                raise ScenarioError(f"feeder {name!r}: phase {phase} outside 0..2")
            limits[phase] = parse_non_negative(value, f"feeder {name!r} phase {phase}")
        feeders[name] = Feeder(name=name, limits=limits)
    if not feeders:
        raise ScenarioError("at least one feeder is required")
    return feeders


def _parse_sockets(raw: Any, feeders: Mapping[str, Feeder]) -> dict[str, Socket]:
    sockets: dict[str, Socket] = {}
    for index, item in enumerate(_require_list(raw, "sockets")):
        item = _require_mapping(item, f"socket #{index}")
        name = _require_str(item.get("name"), f"socket #{index} name")
        if name in sockets:
            raise ScenarioError(f"duplicate socket name {name!r}")
        feeder = item.get("feeder")
        if not isinstance(feeder, str) or feeder not in feeders:
            raise ScenarioError(f"socket {name!r}: unknown feeder {feeder!r}")
        phase = item.get("phase")
        if isinstance(phase, bool) or not isinstance(phase, int) or phase not in PHASES:
            raise ScenarioError(f"socket {name!r}: phase must be 0, 1 or 2")
        sockets[name] = Socket(name=name, feeder=feeder, phase=phase)
    if not sockets:
        raise ScenarioError("at least one socket is required")
    return sockets


def _check_feeder_phases(
    feeders: Mapping[str, Feeder], sockets: Mapping[str, Socket]
) -> None:
    """A feeder has capacity only on phases where it actually carries a socket."""
    for feeder in feeders.values():
        present = {s.phase for s in sockets.values() if s.feeder == feeder.name}
        if not present:
            raise ScenarioError(f"feeder {feeder.name!r} carries no socket")
        extra = sorted(
            p for p in PHASES if p not in present and feeder.limits[p] != 0
        )
        if extra:
            raise ScenarioError(
                f"feeder {feeder.name!r} declares a non-zero limit on phase(s) "
                f"{extra} but carries no socket on that phase"
            )


def _parse_end_pair(raw: Any, what: str, sockets: Mapping[str, Socket]) -> EndPair:
    raw = _require_mapping(raw, what)
    main = raw.get("main")
    standby = raw.get("standby")
    for label, name in (("main", main), ("standby", standby)):
        if not isinstance(name, str) or name not in sockets:
            raise ScenarioError(f"{what}: unknown {label} socket {name!r}")
    if main == standby:
        raise ScenarioError(f"{what}: main and standby are the same socket {main!r}")
    return EndPair(main=main, standby=standby)


def _parse_appliance(
    raw: Any, index: int, sockets: Mapping[str, Socket]
) -> Appliance:
    raw = _require_mapping(raw, f"appliance #{index}")
    name = _require_str(raw.get("name"), f"appliance #{index} name")
    power = _require_mapping(raw.get("power"), f"appliance {name!r} power")
    run = parse_non_negative(power.get("run"), f"appliance {name!r} run")
    surge = parse_non_negative(power.get("surge"), f"appliance {name!r} surge")
    if surge < run:
        raise ScenarioError(
            f"appliance {name!r}: surge ({surge}) is below running power ({run})"
        )
    if "start" not in raw:
        raise ScenarioError(f"appliance {name!r}: missing 'start' wiring")
    if "target" not in raw:
        raise ScenarioError(f"appliance {name!r}: missing 'target' wiring")
    start = _parse_end_pair(raw["start"], f"appliance {name!r} start", sockets)
    target = _parse_end_pair(raw["target"], f"appliance {name!r} target", sockets)

    allowed_raw = raw.get("allowed")
    if allowed_raw is None:
        allowed = tuple(sorted(sockets))
    else:
        seen: set[str] = set()
        names: list[str] = []
        for sock in _require_list(allowed_raw, f"appliance {name!r} allowed"):
            if not isinstance(sock, str) or sock not in sockets:
                raise ScenarioError(
                    f"appliance {name!r}: unknown allowed socket {sock!r}"
                )
            if sock in seen:
                raise ScenarioError(
                    f"appliance {name!r}: duplicate allowed socket {sock!r}"
                )
            seen.add(sock)
            names.append(sock)
        allowed = tuple(sorted(names))
    for label, name_ in (("start", start), ("target", target)):
        for end, sock in (("main", name_.main), ("standby", name_.standby)):
            if sock not in allowed:
                raise ScenarioError(
                    f"appliance {name!r}: {label} {end} socket {sock!r} "
                    f"is not in its allowed list"
                )
    return Appliance(
        name=name,
        run=run,
        surge=surge,
        start=start,
        target=target,
        allowed=allowed,
    )


def parse_scenario(data: Any) -> Scenario:
    """Validate a scenario mapping and return an immutable :class:`Scenario`."""
    data = _require_mapping(data, "scenario")
    for field in ("feeders", "sockets", "appliances"):
        if field not in data:
            raise ScenarioError(f"scenario missing top-level field {field!r}")
    feeders = _parse_feeders(data["feeders"])
    sockets = _parse_sockets(data["sockets"], feeders)
    _check_feeder_phases(feeders, sockets)
    appliances: list[Appliance] = []
    names: set[str] = set()
    for index, raw in enumerate(_require_list(data["appliances"], "appliances")):
        app = _parse_appliance(raw, index, sockets)
        if app.name in names:
            raise ScenarioError(f"duplicate appliance name {app.name!r}")
        names.add(app.name)
        appliances.append(app)
    if not appliances:
        raise ScenarioError("at least one appliance is required")
    return Scenario(feeders=dict(feeders), sockets=dict(sockets), appliances=tuple(appliances))


def load_scenario(path: str) -> Scenario:
    """Parse a scenario from a JSON file."""
    import json

    with open(path, "r", encoding="utf-8") as handle:
        try:
            data = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ScenarioError(f"{path}: invalid JSON: {exc}") from exc
    return parse_scenario(data)


__all__ = [
    "Appliance",
    "EndPair",
    "Feeder",
    "LoadValueError",
    "Scenario",
    "ScenarioError",
    "Socket",
    "load_scenario",
    "parse_scenario",
]
