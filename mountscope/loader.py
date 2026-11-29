"""Load scenario data from JSON without touching the filesystem beyond the read.

The loader is deliberately built for untrusted input: it reads bytes, decodes
strict UTF-8, parses JSON and hands the mapping to the strict parser.  It never
imports or executes anything from the data.
"""

from __future__ import annotations

import json
from typing import Any, Union

from .model import InputError, Scenario
from .parser import parse_scenario


def scenario_from_mapping(raw: Any) -> Scenario:
    """Validate an already-parsed mapping or JSON string."""
    if isinstance(raw, (str, bytes, bytearray)):
        return scenario_from_json(raw)
    return parse_scenario(raw)


def scenario_from_json(payload: Union[str, bytes, bytearray]) -> Scenario:
    """Parse a JSON document into a validated :class:`Scenario`."""
    if isinstance(payload, (bytes, bytearray)):
        try:
            text = bytes(payload).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InputError(f"scenario is not valid UTF-8: {exc}") from None
    else:
        text = payload
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"scenario is not valid JSON: {exc}") from None
    return parse_scenario(document)


def load_scenario(path: str) -> Scenario:
    """Read a UTF-8 JSON file and return a validated scenario.

    Only a plain read is performed: no interpreter, plugin or code path is
    loaded from the file's directory.
    """
    with open(path, "rb") as handle:
        payload = handle.read()
    return scenario_from_json(payload)
