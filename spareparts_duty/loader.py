"""JSON (de)serialisation helpers for scenarios.

The accepted document shape is documented in the README.  Unknown keys are
rejected so typos do not silently change the semantics of a duty plan.
"""

from __future__ import annotations

import json
from typing import Any

from .errors import ScenarioError
from .model import (
    BorrowLink,
    Part,
    Qualification,
    Scenario,
    ServiceArea,
    ServiceWindow,
    Site,
    TransferReceipt,
)

_TOP_LEVEL = {
    "sites",
    "parts",
    "receipts",
    "borrow_links",
    "areas",
    "windows",
    "qualifications",
    "transport_speed",
}

_REQUIRED = {"sites", "parts", "receipts", "borrow_links", "areas", "windows"}


def _require(mapping: dict[str, Any], key: str, context: str) -> Any:
    if key not in mapping:
        raise ScenarioError(f"{context}: missing required field {key!r}")
    return mapping[key]


def _check_keys(mapping: dict[str, Any], allowed: set[str], context: str) -> None:
    unknown = set(mapping) - allowed
    if unknown:
        raise ScenarioError(
            f"{context}: unknown field(s) {', '.join(sorted(unknown))}"
        )


def _site(raw: dict[str, Any], index: int) -> Site:
    context = f"sites[{index}]"
    _check_keys(
        raw, {"site_id", "region", "x", "y", "is_depot"}, context
    )
    return Site(
        site_id=_require(raw, "site_id", context),
        region=_require(raw, "region", context),
        x=float(raw.get("x", 0.0)),
        y=float(raw.get("y", 0.0)),
        is_depot=bool(raw.get("is_depot", False)),
    )


def _part(raw: dict[str, Any], index: int) -> Part:
    context = f"parts[{index}]"
    _check_keys(
        raw,
        {"part_id", "home_site", "commissioned_at", "lifetime_hours", "part_class"},
        context,
    )
    return Part(
        part_id=_require(raw, "part_id", context),
        home_site=_require(raw, "home_site", context),
        commissioned_at=int(_require(raw, "commissioned_at", context)),
        lifetime_hours=int(_require(raw, "lifetime_hours", context)),
        part_class=str(raw.get("part_class", "default")),
    )


def _receipt(raw: dict[str, Any], index: int) -> TransferReceipt:
    context = f"receipts[{index}]"
    _check_keys(
        raw,
        {
            "receipt_id",
            "part_id",
            "origin",
            "destination",
            "departed_at",
            "effective_at",
            "destination_ack_at",
        },
        context,
    )
    ack = raw.get("destination_ack_at")
    return TransferReceipt(
        receipt_id=_require(raw, "receipt_id", context),
        part_id=_require(raw, "part_id", context),
        origin=_require(raw, "origin", context),
        destination=_require(raw, "destination", context),
        departed_at=int(_require(raw, "departed_at", context)),
        effective_at=int(_require(raw, "effective_at", context)),
        destination_ack_at=None if ack is None else int(ack),
    )


def _borrow_link(raw: dict[str, Any], index: int) -> BorrowLink:
    context = f"borrow_links[{index}]"
    _check_keys(
        raw, {"lender", "borrower", "max_lead_time", "one_way"}, context
    )
    cap = raw.get("max_lead_time")
    return BorrowLink(
        lender=_require(raw, "lender", context),
        borrower=_require(raw, "borrower", context),
        max_lead_time=None if cap is None else int(cap),
        one_way=bool(raw.get("one_way", False)),
    )


def _area(raw: dict[str, Any], index: int) -> ServiceArea:
    context = f"areas[{index}]"
    _check_keys(
        raw,
        {"area_id", "site_id", "required_parts", "support_radius", "preparation_lead"},
        context,
    )
    return ServiceArea(
        area_id=_require(raw, "area_id", context),
        site_id=_require(raw, "site_id", context),
        required_parts=int(_require(raw, "required_parts", context)),
        support_radius=float(_require(raw, "support_radius", context)),
        preparation_lead=int(raw.get("preparation_lead", 0)),
    )


def _window(raw: dict[str, Any], index: int) -> ServiceWindow:
    context = f"windows[{index}]"
    _check_keys(raw, {"window_id", "start", "end", "area_ids"}, context)
    return ServiceWindow(
        window_id=_require(raw, "window_id", context),
        start=int(_require(raw, "start", context)),
        end=int(_require(raw, "end", context)),
        area_ids=tuple(_require(raw, "area_ids", context)),
    )


def _qualification(raw: dict[str, Any], index: int) -> Qualification:
    context = f"qualifications[{index}]"
    _check_keys(raw, {"site_id", "part_class", "inspection_hours"}, context)
    return Qualification(
        site_id=_require(raw, "site_id", context),
        part_class=_require(raw, "part_class", context),
        inspection_hours=int(raw.get("inspection_hours", 0)),
    )


_LIST_BUILDERS = {
    "sites": _site,
    "parts": _part,
    "receipts": _receipt,
    "borrow_links": _borrow_link,
    "areas": _area,
    "windows": _window,
    "qualifications": _qualification,
}


def scenario_from_dict(document: dict[str, Any]) -> Scenario:
    """Build a :class:`Scenario` from a plain dictionary."""
    if not isinstance(document, dict):
        raise ScenarioError("scenario document must be a JSON object")
    _check_keys(document, _TOP_LEVEL, "scenario")
    missing = _REQUIRED - set(document)
    if missing:
        raise ScenarioError(
            "scenario: missing required list(s) " + ", ".join(sorted(missing))
        )

    built: dict[str, tuple] = {}
    for key, builder in _LIST_BUILDERS.items():
        raw_list = document.get(key, [])
        if not isinstance(raw_list, list):
            raise ScenarioError(f"scenario: {key} must be a list")
        items = []
        for index, item in enumerate(raw_list):
            if not isinstance(item, dict):
                raise ScenarioError(f"{key}[{index}]: must be an object")
            items.append(builder(item, index))
        built[key] = tuple(items)

    speed = document.get("transport_speed", 1.0)
    return Scenario(transport_speed=float(speed), **built)


def load_scenario(path: str) -> Scenario:
    """Load a scenario from a JSON file path."""
    with open(path, "r", encoding="utf-8") as handle:
        try:
            document = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ScenarioError(f"{path}: invalid JSON ({exc})") from exc
    return scenario_from_dict(document)
