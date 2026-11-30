"""Load a declarative scenario document into replay inputs.

A scenario document is plain JSON (or an equivalent Python ``dict``)::

    {
      "labels": ["public", "internal", "confidential", "secret"],
      "root": {"id": "root", "policy": "default", "label": "internal"},
      "dirs": [
        {"id": "d1", "name": "eng",  "parent": "root", "policy": "inherit", "label": "confidential"}
      ],
      "files": [
        {"id": "f1", "name": "notes.txt", "parent": "d1", "label": "public"}
      ],
      "authorizations": [
        {"id": "a1", "target_kind": "file", "target": "f1",
         "min_label": "internal", "effective_from": 1, "revoked_at": 5}
      ],
      "commits": [
        {"id": "c1", "time": 2, "message": "move",
         "moves": [{"from": "/eng/notes.txt", "to": "/eng/archive/notes.txt"}]}
      ]
    }

Times must be mutually comparable (integers or ISO-style strings that sort in
chronological order).  This module only *parses*; validation of structure is
left to the model and engine so error messages stay in one place.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .engine import Authorization, Commit, Move
from .errors import ReplayError
from .labels import LabelSpace
from .model import Layout, ListDir, ListFile


def _require(doc: Dict[str, Any], key: str) -> Any:
    if key not in doc:
        raise ReplayError(f"scenario is missing required key {key!r}")
    return doc[key]


def load_space(doc: Dict[str, Any]) -> LabelSpace:
    return LabelSpace(_require(doc, "labels"))


def load_layout(doc: Dict[str, Any]) -> Layout:
    root = _require(doc, "root")
    if not isinstance(root, dict):
        raise ReplayError("'root' must be an object")
    dirs = []
    for raw in doc.get("dirs", []):
        dirs.append(
            ListDir(
                dir_id=raw["id"],
                name=raw["name"],
                parent_id=raw["parent"],
                policy=raw.get("policy", "default"),
                label=raw.get("label"),
            )
        )
    files = []
    for raw in doc.get("files", []):
        files.append(
            (
                ListFile(file_id=raw["id"], label=raw.get("label")),
                raw["name"],
                raw["parent"],
            )
        )
    return Layout.build(
        root_id=root["id"],
        root_policy=root.get("policy", "default"),
        root_label=root.get("label"),
        dirs=dirs,
        files=files,
    )


def load_authorizations(doc: Dict[str, Any]) -> List[Authorization]:
    out: List[Authorization] = []
    for raw in doc.get("authorizations", []):
        out.append(
            Authorization(
                auth_id=raw["id"],
                target_kind=raw["target_kind"],
                target=raw["target"],
                min_label=raw.get("min_label"),
                effective_from=raw.get("effective_from"),
                revoked_at=raw.get("revoked_at"),
                note=raw.get("note", ""),
            )
        )
    return out


def load_commits(doc: Dict[str, Any]) -> List[Commit]:
    out: List[Commit] = []
    for raw in doc.get("commits", []):
        moves = [Move(m["from"], m["to"]) for m in raw.get("moves", [])]
        out.append(
            Commit(
                commit_id=raw["id"],
                time=raw.get("time"),
                moves=tuple(moves),
                message=raw.get("message", ""),
            )
        )
    return out


def load_scenario(doc: Dict[str, Any]):
    """Parse a document into ``(space, layout, commits, authorizations)``."""
    if not isinstance(doc, dict):
        raise ReplayError("a scenario must be a mapping")
    space = load_space(doc)
    layout = load_layout(doc)
    commits = load_commits(doc)
    authorizations = load_authorizations(doc)
    return space, layout, commits, authorizations
