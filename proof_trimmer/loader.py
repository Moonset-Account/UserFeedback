"""Strict JSON loading.

Input graphs are untrusted data.  :func:`load_graph` reads bytes from a path,
rejects anything that is not UTF-8 JSON, and hands the decoded object to
:func:`proof_trimmer.model.parse_graph`, which does the schema validation.  JSON
duplicate keys are rejected rather than silently taking the last value, since a
duplicated key in a proof graph is almost certainly a corruption or an attempt
to smuggle a different disclosure level past review.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .model import Graph, TrimmingError, parse_graph


class _RejectDuplicateKeys(dict):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._seen: set[str] = set()

    def __setitem__(self, key: str, value: Any) -> None:
        if key in self._seen:
            raise TrimmingError(f"duplicate JSON key {key!r}")
        self._seen.add(key)
        super().__setitem__(key, value)


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = _RejectDuplicateKeys()
    for key, value in pairs:
        result[key] = value
    return result


def loads_graph(text: str) -> Graph:
    try:
        raw = json.loads(text, object_pairs_hook=_object_pairs)
    except json.JSONDecodeError as exc:
        raise TrimmingError(f"invalid JSON: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise TrimmingError("graph must be a JSON object")
    return parse_graph(raw)


def load_graph(path: str | Path) -> Graph:
    source = Path(path)
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise TrimmingError(f"cannot read {source}: {exc}") from exc
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TrimmingError(f"{source} is not valid UTF-8: {exc}") from exc
    return loads_graph(text)
