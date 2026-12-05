"""JSON / dict input support for the offline evaluation library.

The schema mirrors the problem statement with English keys (a few Chinese
aliases are accepted).  Probabilities may be rational strings such as
``"1/3"`` or decimal strings such as ``"0.25"``; JSON decimal tokens are
parsed through their source text so no binary float enters the exact
arithmetic.

Example spec::

    {
      "horizon": 10,
      "required_roles": ["主责", "独立复核"],
      "members": {
        "A": ["主责"],
        "B": ["独立复核"],
        "C": ["主责"]
      },
      "default_delay": {"0": "1"},
      "delays": {"A": {"1": "1/2", "3": "1/2"}},
      "switches": [
        {"id": "S1", "fault_probability": "1/5",
         "affects": [["r1", "A"], ["bA", "C"]]}
      ],
      "plans": [
        {"name": "方案甲", "rounds": [
          {"name": "r1", "at": 0, "contacts": ["A", "B"]},
          {"name": "bA", "at": 2, "contacts": ["C"],
           "backup": {"watch": ["A"]}}
        ]}
      ]
    }
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping

from .model import (
    DelayDistribution,
    Member,
    Plan,
    Round,
    Scenario,
    Switch,
    as_fraction,
)

__all__ = [
    "Spec",
    "spec_from_dict",
    "load_spec",
    "plan_from_dict",
    "result_to_dict",
]


def _pick(data: Mapping[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


def _parse_delay_mapping(raw: Any) -> DelayDistribution:
    if isinstance(raw, DelayDistribution):
        return raw
    if isinstance(raw, Mapping):
        items = []
        for minute, prob in raw.items():
            if isinstance(minute, str):
                minute = int(minute)
            items.append((minute, _rational(prob)))
        return DelayDistribution(items)
    if isinstance(raw, (list, tuple)):
        items = []
        for pair in raw:
            minute, prob = pair
            items.append((int(minute), _rational(prob)))
        return DelayDistribution(items)
    raise TypeError(f"invalid delay distribution: {raw!r}")


def _rational(value: Any) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, str):
        return as_fraction(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return Fraction(value, 1)
    if isinstance(value, float):
        # Only reached when a caller builds a dict with a Python float; the
        # JSON loader avoids this by parsing decimals as strings.
        raise ValueError(
            f"float probability {value!r} is not exact; use '1/3' style strings"
        )
    return as_fraction(value)


def members_from_dict(raw: Any) -> dict[str, Member]:
    members: dict[str, Member] = {}
    if isinstance(raw, Mapping):
        iterator = raw.items()
        for mid, roles in iterator:
            if isinstance(roles, Member):
                members[str(mid)] = roles
            elif isinstance(roles, Mapping) and "roles" in roles:
                members[str(mid)] = Member.create(
                    str(roles.get("id", mid)), roles["roles"]
                )
            else:
                members[str(mid)] = Member.create(str(mid), roles)
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            mid = item["id"]
            members[str(mid)] = Member.create(str(mid), item.get("roles", ()))
    else:
        raise TypeError(f"invalid members specification: {raw!r}")
    if not members:
        raise ValueError("spec must define at least one member")
    return members


def switches_from_dict(raw: Any) -> tuple[Switch, ...]:
    if not raw:
        return ()
    switches = []
    for item in raw:
        if isinstance(item, Switch):
            switches.append(item)
            continue
        switches.append(
            Switch.create(
                str(item["id"]),
                _rational(_pick(item, ("fault_probability", "probability", "p", "故障概率"), 0)),
                item.get("affects", ()),
            )
        )
    return tuple(switches)


def plan_from_dict(data: Mapping[str, Any], default_name: str = "plan") -> Plan:
    """Parse a single plan dict (``rounds`` plus optional top-level backups)."""
    name = str(_pick(data, ("name", "plan_name", "方案", "名称"), default_name))
    raw_rounds = data.get("rounds", ()) or ()
    rounds: list[Round] = []
    for index, rd in enumerate(raw_rounds):
        rounds.append(_round_from_dict(rd, default_at=index))

    # Top-level backup_paths are compiled into conditional rounds.
    for index, bp in enumerate(data.get("backup_paths", ()) or ()):
        rounds.append(_backup_path_from_dict(bp, index, fallback_at=len(rounds)))

    if not rounds:
        raise ValueError(f"plan {name!r} has no rounds")
    return Plan.create(name, rounds)


def _round_from_dict(rd: Mapping[str, Any], default_at: int) -> Round:
    name = str(_pick(rd, ("name", "id", "round", "轮次"), f"round-{default_at + 1}"))
    at = int(_pick(rd, ("at", "minute", "time", "分钟"), default_at))
    contacts = tuple(str(c) for c in _pick(rd, ("contacts", "contact", "联系人"), ()))
    backup_raw = rd.get("backup")
    backup = None
    if backup_raw is not None:
        if isinstance(backup_raw, Mapping):
            backup = {
                "watch": tuple(str(w) for w in backup_raw.get("watch", ())),
                "after_round": backup_raw.get("after_round", backup_raw.get("after")),
            }
        else:
            backup = backup_raw
    return Round.create(name=name, at=at, contacts=contacts, backup=backup)


def _backup_path_from_dict(bp: Mapping[str, Any], index: int, fallback_at: int) -> Round:
    name = str(_pick(bp, ("name", "id", "path", "备用路径"), f"backup-{index + 1}"))
    at = int(_pick(bp, ("at", "minute", "trigger_at", "escalation_at", "分钟"), fallback_at))
    contacts = tuple(str(c) for c in _pick(bp, ("contacts", "contact", "calls", "联系人"), ()))
    watch = tuple(str(w) for w in _pick(bp, ("watch", "watched", "targets", "守候人"), ()))
    after_round = _pick(bp, ("after_round", "after", "round"), None)
    return Round.create(
        name=name,
        at=at,
        contacts=contacts,
        backup={"watch": watch, "after_round": after_round},
    )


@dataclass(frozen=True)
class Spec:
    """A parsed specification: shared environment plus one or more plans."""

    members: dict[str, Member]
    delays: dict[str, DelayDistribution]
    default_delay: DelayDistribution | None
    switches: tuple[Switch, ...]
    horizon: int
    required_roles: tuple[str, ...]
    basis: str
    plans: dict[str, Plan]

    def scenario(self, plan: Plan | str | None = None) -> Scenario:
        if plan is None:
            if len(self.plans) != 1:
                raise ValueError(
                    f"spec contains {len(self.plans)} plans {tuple(self.plans)}; "
                    "choose one by name"
                )
            plan_obj = next(iter(self.plans.values()))
        elif isinstance(plan, Plan):
            plan_obj = plan
        else:
            try:
                plan_obj = self.plans[str(plan)]
            except KeyError as exc:
                raise KeyError(
                    f"unknown plan {plan!r}; available: {tuple(self.plans)}"
                ) from exc
        delay_map = dict(self.delays)
        if self.default_delay is not None:
            for pid in _contacted(plan_obj):
                delay_map.setdefault(pid, self.default_delay)
        return Scenario(
            plan=plan_obj,
            members=self.members,
            delays=delay_map,
            switches=self.switches,
            horizon=self.horizon,
            required_roles=self.required_roles,
            basis=self.basis,
        )


def _contacted(plan: Plan) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for rnd in plan.rounds:
        for pid in rnd.contacts:
            seen.setdefault(pid, None)
    return tuple(seen)


def spec_from_dict(data: Mapping[str, Any]) -> Spec:
    """Parse a plain dict (as produced by :func:`json.load`) into a Spec."""
    if not isinstance(data, Mapping):
        raise TypeError("spec must be a JSON object")
    members = members_from_dict(data.get("members", {}))

    default_delay_raw = _pick(data, ("default_delay", "default_distribution", "默认延迟"), None)
    default_delay = _parse_delay_mapping(default_delay_raw) if default_delay_raw else None

    delays_raw = data.get("delays", data.get("delay_distributions", {})) or {}
    delays = {str(pid): _parse_delay_mapping(dist) for pid, dist in delays_raw.items()}

    switches = switches_from_dict(data.get("switches", data.get("fault_switches", ())))

    horizon = int(_pick(data, ("horizon", "minutes", "time_limit", "window", "时间窗", "十分钟"), 10))
    roles_raw = _pick(
        data,
        ("required_roles", "roles_required", "required", "目标角色", "必需角色", "角色"),
        ("primary", "reviewer"),
    )
    required_roles = tuple(str(r) for r in roles_raw)
    basis = str(_pick(data, ("basis", "counting", "口径"), "receipt"))

    plans: dict[str, Plan] = {}
    raw_plans = data.get("plans")
    if raw_plans:
        for pdict in raw_plans:
            plan_obj = plan_from_dict(pdict)
            if plan_obj.name in plans:
                raise ValueError(f"duplicate plan name {plan_obj.name!r}")
            plans[plan_obj.name] = plan_obj
    else:
        # Single-plan spec: rounds live at top level.
        plan_obj = plan_from_dict(data, default_name=str(_pick(data, ("name", "plan_name", "方案"), "plan")))
        plans[plan_obj.name] = plan_obj

    return Spec(
        members=members,
        delays=delays,
        default_delay=default_delay,
        switches=switches,
        horizon=horizon,
        required_roles=required_roles,
        basis=basis,
        plans=plans,
    )


def _json_load_text(text: str) -> Any:
    # Parse decimal floats through their source text to keep Fraction exact.
    return json.loads(text, parse_float=lambda token: Fraction(token))


def load_spec(path: str | Path) -> Spec:
    """Load a JSON spec from ``path`` (utf-8)."""
    text = Path(path).read_text(encoding="utf-8")
    data = _json_load_text(text)
    return spec_from_dict(data)


def result_to_dict(result: Any) -> dict[str, Any]:
    return result.to_dict()
