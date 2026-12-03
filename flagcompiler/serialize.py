"""JSON-friendly serialization of versions and reports.

The dict format understood by :func:`version_from_dict` is the same DSL used
by :mod:`flagcompiler.conditions`; see ``examples/quickstart.py`` for a full
worked configuration.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .conditions import condition_to_dict
from .model import (
    AttributeSpec,
    FlagSpec,
    Rule,
    Version,
    parse_version,
)


def version_to_dict(version: Version) -> dict[str, Any]:
    """Serialize a :class:`Version` to a plain JSON-style dict."""
    return {
        "name": version.name,
        "target": version.target,
        "attributes": [_attribute_to_dict(a) for a in version.attributes],
        "flags": [_flag_to_dict(f) for f in version.flags],
    }


def version_from_dict(data: dict[str, Any]) -> Version:
    """Parse a dict into a validated :class:`Version`."""
    return parse_version(data)


def load_version(path: str | Path) -> Version:
    """Load a version from a UTF-8 JSON file."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return version_from_dict(json.load(fh))


def dump_version(version: Version, path: str | Path, indent: int = 2) -> None:
    """Write a version to a UTF-8 JSON file."""
    Path(path).write_text(
        json.dumps(version_to_dict(version), ensure_ascii=False, indent=indent) + "\n",
        encoding="utf-8",
    )


def report_to_json(report: Any, path: str | Path | None = None, indent: int = 2) -> str:
    """Serialize a comparison report (``to_dict``) to a JSON string/file."""
    text = json.dumps(report.to_dict(), ensure_ascii=False, indent=indent)
    if path is not None:
        Path(path).write_text(text + "\n", encoding="utf-8")
    return text


def _attribute_to_dict(spec: AttributeSpec) -> dict[str, Any]:
    if spec.kind == "enum":
        return {
            "name": spec.name,
            "kind": "enum",
            "values": list(spec.values or ()),
            "missing_allowed": spec.missing_allowed,
        }
    return {
        "name": spec.name,
        "kind": "int",
        "min": spec.min_value,
        "max": spec.max_value,
        "missing_allowed": spec.missing_allowed,
    }


def _rule_to_dict(rule: Rule) -> dict[str, Any]:
    d: dict[str, Any] = {"when": condition_to_dict(rule.when), "variant": rule.variant}
    if rule.name is not None:
        d["name"] = rule.name
    return d


def _flag_to_dict(flag: FlagSpec) -> dict[str, Any]:
    d: dict[str, Any] = {
        "name": flag.name,
        "rules": [_rule_to_dict(r) for r in flag.rules],
    }
    if flag.default is not None:
        d["default"] = flag.default
    return d
