"""Dict/JSON-friendly entry point for the recovery planner.

The typed :class:`~recovery_planner.model.PlanRequest` API is the primary
interface; this module accepts plain JSON-style mappings so the planner can
be driven from a config file or another language's JSON bridge.

Accepted equation / expression forms
------------------------------------
* ``int`` bitmask (e.g. ``0b0101`` or ``5``);
* ``str`` parsed with :func:`int` base 0 (e.g. ``"0b101"``);
* a list of GF(2) coefficients aligned with the original segments, e.g.
  ``[0, 1, 0, 1]``;
* a mapping ``{"mask": 5}`` or ``{"indices": [0, 2]}`` (the latter lists the
  segment indices whose coefficient is 1).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .model import Block, PlanRequest, PlanningInputError, Target
from .planner import plan_recovery


def parse_coefficient_mask(value: Any) -> int:
    """Parse one equation/target expression into a GF(2) bitmask."""
    if isinstance(value, bool):
        raise PlanningInputError("coefficient mask must not be a boolean")
    if isinstance(value, int):
        if value < 0:
            raise PlanningInputError("coefficient mask must be non-negative")
        return value
    if isinstance(value, str):
        try:
            parsed = int(value, 0)
        except ValueError as exc:
            raise PlanningInputError(f"cannot parse coefficient mask {value!r}") from exc
        if parsed < 0:
            raise PlanningInputError("coefficient mask must be non-negative")
        return parsed
    if isinstance(value, (list, tuple)):
        mask = 0
        for index, coefficient in enumerate(value):
            if isinstance(coefficient, bool):
                bit = int(coefficient)
            elif isinstance(coefficient, int) and coefficient in (0, 1):
                bit = coefficient
            else:
                raise PlanningInputError(
                    "list equations must be 0/1 coefficient vectors; use "
                    '{"indices": [...]} for a list of set segment indices'
                )
            if bit:
                mask |= 1 << index
        return mask
    if isinstance(value, Mapping):
        if "mask" in value:
            return parse_coefficient_mask(value["mask"])
        if "indices" in value:
            mask = 0
            for index in value["indices"]:
                if not isinstance(index, int) or isinstance(index, bool) or index < 0:
                    raise PlanningInputError("equation indices must be non-negative ints")
                mask |= 1 << index
            return mask
    raise PlanningInputError(
        f"unsupported coefficient representation: {value!r} "
        "(expected int bitmask, binary string, 0/1 list, or {{'indices': [...]}})"
    )


def request_from_dict(spec: Mapping[str, Any]) -> PlanRequest:
    """Build a :class:`PlanRequest` from a plain JSON-style mapping."""
    if not isinstance(spec, Mapping):
        raise PlanningInputError("spec must be a JSON object")

    raw_blocks = spec.get("blocks")
    raw_targets = spec.get("targets")
    if not isinstance(raw_blocks, (list, tuple)) or not raw_blocks:
        raise PlanningInputError("spec['blocks'] must be a non-empty list")
    if not isinstance(raw_targets, (list, tuple)) or not raw_targets:
        raise PlanningInputError("spec['targets'] must be a non-empty list")

    blocks: list[Block] = []
    for position, raw in enumerate(raw_blocks):
        if not isinstance(raw, Mapping):
            raise PlanningInputError(f"blocks[{position}] must be an object")
        equation_value = raw.get("equation", raw.get("mask", 0))
        blocks.append(
            Block(
                id=str(raw["id"]),
                disk=str(raw["disk"]),
                equation=parse_coefficient_mask(equation_value),
                size=int(raw.get("size", raw.get("bytes", 1))),
            )
        )

    targets: list[Target] = []
    for position, raw in enumerate(raw_targets):
        if not isinstance(raw, Mapping):
            raise PlanningInputError(f"targets[{position}] must be an object")
        expression_value = raw.get(
            "expression", raw.get("equation", raw.get("mask", 0))
        )
        targets.append(
            Target(id=str(raw["id"]), expression=parse_coefficient_mask(expression_value))
        )

    def _str_map(key: str) -> dict[str, str]:
        raw_map = spec.get(key, {})
        if not isinstance(raw_map, Mapping):
            raise PlanningInputError(f"spec[{key!r}] must be an object")
        return {str(k): str(v) for k, v in raw_map.items()}

    def _int_map(key: str) -> dict[str, int]:
        raw_map = spec.get(key, {})
        if not isinstance(raw_map, Mapping):
            raise PlanningInputError(f"spec[{key!r}] must be an object")
        result: dict[str, int] = {}
        for key_name, value in raw_map.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise PlanningInputError(f"spec[{key!r}][{key_name!r}] must be an int")
            result[str(key_name)] = value
        return result

    disk_controller = _str_map("disk_controller")
    controller_disk_limit = _int_map("controller_disk_limit")
    disk_block_limit = _int_map("disk_block_limit")

    disk_online_raw = spec.get("disk_online")
    disk_online: dict[str, bool] | None = None
    if disk_online_raw is not None:
        if not isinstance(disk_online_raw, Mapping):
            raise PlanningInputError("spec['disk_online'] must be an object")
        disk_online = {str(k): bool(v) for k, v in disk_online_raw.items()}

    symbol_names_raw = spec.get("symbol_names")
    symbol_names = (
        [str(name) for name in symbol_names_raw]
        if isinstance(symbol_names_raw, (list, tuple))
        else None
    )

    return PlanRequest(
        blocks=blocks,
        targets=targets,
        disk_controller=disk_controller,
        controller_disk_limit=controller_disk_limit,
        disk_block_limit=disk_block_limit,
        disk_online=disk_online,
        symbol_names=symbol_names,
        max_candidate_blocks=int(spec.get("max_candidate_blocks", 12)),
    )


def plan_recovery_dict(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Dict-in / dict-out entry point; the returned dict is JSON serializable."""
    return plan_recovery(request_from_dict(spec)).to_dict()
