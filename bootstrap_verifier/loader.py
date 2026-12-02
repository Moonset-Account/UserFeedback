"""Declarative JSON task loading for the command-line interface and examples.

JSON byte values are normally ordinary strings encoded as UTF-8.  For exact
binary fixtures, a byte value may also be an object of the form
``{"hex": "..."}`` or ``{"base64": "..."}``.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .canonical import JsonStripMetadataNormalizer, ReleasePolicy, identity_normalizer
from .engine import VerifyOptions
from .errors import BootstrapVerifierError
from .models import BuildGraph, Seed, Stage, TransformTable, to_bytes


@dataclass(frozen=True)
class VerificationTask:
    task_id: str | None
    seeds: tuple[Seed, ...]
    graph: BuildGraph
    policy: ReleasePolicy
    options: VerifyOptions
    source_path: str | None = None


def decode_byte_value(value: Any, string_encoding: str = "utf-8") -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, str):
        if string_encoding.lower() in {"utf-8", "utf8"}:
            return value.encode("utf-8")
        if string_encoding.lower() in {"ascii"}:
            return value.encode("ascii")
        if string_encoding.lower() == "base64":
            return base64.b64decode(value, validate=True)
        raise BootstrapVerifierError(f"unsupported string byte_encoding {string_encoding!r}")
    if isinstance(value, list) and all(isinstance(item, int) for item in value):
        return bytes(value)
    if isinstance(value, dict):
        if "hex" in value:
            try:
                return bytes.fromhex(str(value["hex"]))
            except ValueError as exc:
                raise BootstrapVerifierError("invalid hex byte value") from exc
        if "base64" in value:
            try:
                return base64.b64decode(str(value["base64"]), validate=True)
            except Exception as exc:  # binascii.Error is a ValueError subclass
                raise BootstrapVerifierError("invalid base64 byte value") from exc
        if "utf8" in value or "utf-8" in value:
            return str(value.get("utf8", value.get("utf-8"))).encode("utf-8")
    raise BootstrapVerifierError(f"cannot decode byte value of type {type(value).__name__}")


def normalizer_from_spec(spec: Any) -> Any:
    if spec is None:
        return identity_normalizer
    if not isinstance(spec, dict):
        raise BootstrapVerifierError("normalizer specification must be an object")
    kind = spec.get("type", "identity")
    if kind in {"identity", "raw"}:
        return identity_normalizer
    if kind in {"json_strip_fields", "json_strip", "strip_json_metadata"}:
        fields = spec.get("fields", [])
        if not isinstance(fields, list) or not all(isinstance(field, str) for field in fields):
            raise BootstrapVerifierError("json_strip_fields normalizer requires string fields")
        return JsonStripMetadataNormalizer(
            fields,
            ensure_ascii=bool(spec.get("ensure_ascii", False)),
        )
    raise BootstrapVerifierError(f"unknown public normalizer type {kind!r}")


def policy_from_dict(data: dict[str, Any] | None) -> ReleasePolicy:
    if data is None:
        return ReleasePolicy()
    if not isinstance(data, dict):
        raise BootstrapVerifierError("release_policy must be an object")
    targets = data.get("targets")
    if targets is not None:
        if not isinstance(targets, list) or not all(isinstance(item, str) for item in targets):
            raise BootstrapVerifierError("release_policy.targets must be a list of strings")
        targets = tuple(targets)
    normalizers_spec = data.get("normalizers", {})
    if normalizers_spec is None:
        normalizers_spec = {}
    if not isinstance(normalizers_spec, dict):
        raise BootstrapVerifierError("release_policy.normalizers must be an object")
    normalizers = {
        artifact_id: normalizer_from_spec(spec)
        for artifact_id, spec in normalizers_spec.items()
    }
    default_spec = data.get("default_normalizer")
    default_normalizer = (
        normalizer_from_spec(default_spec) if default_spec is not None else identity_normalizer
    )
    return ReleasePolicy(
        target_artifacts=targets,
        normalizers=normalizers,
        default_normalizer=default_normalizer,
    )


def table_from_rows(rows: Any, string_encoding: str) -> TransformTable:
    if not isinstance(rows, list) or not rows:
        raise BootstrapVerifierError("stage.table must be a non-empty list of finite rows")
    entries: list[tuple[tuple[bytes, ...], bytes]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise BootstrapVerifierError("each table row must be an object")
        when = row.get("when")
        output = row.get("output")
        if not isinstance(when, list):
            raise BootstrapVerifierError("table row 'when' must be a list of input byte values")
        key = tuple(decode_byte_value(item, string_encoding) for item in when)
        entries.append((key, decode_byte_value(output, string_encoding)))
    return TransformTable(entries)


def stage_from_dict(data: dict[str, Any], string_encoding: str) -> Stage:
    if not isinstance(data, dict):
        raise BootstrapVerifierError("stage must be an object")
    requires = data.get("requires", [])
    if not isinstance(requires, list) or not all(isinstance(item, str) for item in requires):
        raise BootstrapVerifierError(f"stage {data.get('id')!r} requires must be string list")
    return Stage(
        id=str(data["id"]),
        produces=str(data["produces"]),
        requires=tuple(requires),
        table=table_from_rows(data.get("table"), string_encoding),
    )


def graph_from_dict(data: dict[str, Any], string_encoding: str) -> BuildGraph:
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        raise BootstrapVerifierError("graph must contain a stages list")
    stages = tuple(stage_from_dict(item, string_encoding) for item in data["stages"])
    return BuildGraph(stages=stages)


def seed_from_dict(data: dict[str, Any], string_encoding: str) -> Seed:
    if not isinstance(data, dict):
        raise BootstrapVerifierError("seed must be an object")
    artifacts = data.get("artifacts")
    if not isinstance(artifacts, dict):
        raise BootstrapVerifierError(f"seed {data.get('id')!r} must contain an artifacts object")
    decoded = {
        str(artifact_id): decode_byte_value(value, string_encoding)
        for artifact_id, value in artifacts.items()
    }
    return Seed(id=str(data["id"]), artifacts=decoded)


def options_from_dict(data: dict[str, Any] | None) -> VerifyOptions:
    if data is None:
        return VerifyOptions()
    if not isinstance(data, dict):
        raise BootstrapVerifierError("options must be an object")
    max_rounds = data.get("max_rounds")
    if max_rounds is not None:
        max_rounds = int(max_rounds)
        if max_rounds < 1:
            raise BootstrapVerifierError("options.max_rounds must be positive")
    return VerifyOptions(
        max_rounds=max_rounds,
        strict_roundwise=bool(data.get("strict_roundwise", False)),
    )


def _task_from_dict(data: dict[str, Any], source_path: str | None = None) -> VerificationTask:
    if not isinstance(data, dict):
        raise BootstrapVerifierError("task JSON root must be an object")
    string_encoding = str(data.get("byte_encoding", "utf-8"))
    task_id = data.get("task_id")
    task_id = str(task_id) if task_id is not None else None

    policy = policy_from_dict(data.get("release_policy"))
    graph = graph_from_dict(data.get("graph"), string_encoding)
    seeds_data = data.get("seeds")
    if not isinstance(seeds_data, list) or not seeds_data:
        raise BootstrapVerifierError("task must contain a non-empty seeds list")
    seeds = tuple(seed_from_dict(item, string_encoding) for item in seeds_data)
    options = options_from_dict(data.get("options"))
    return VerificationTask(
        task_id=task_id,
        seeds=seeds,
        graph=graph,
        policy=policy,
        options=options,
        source_path=source_path,
    )


def task_from_dict(data: dict[str, Any], source_path: str | None = None) -> VerificationTask:
    """Build a task, converting malformed JSON structures into a typed error."""
    try:
        return _task_from_dict(data, source_path=source_path)
    except BootstrapVerifierError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise BootstrapVerifierError(f"invalid task structure: {exc}") from exc


def load_task(path: str | Path) -> VerificationTask:
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
        data = json.loads(text)
    except FileNotFoundError as exc:
        raise BootstrapVerifierError(f"task file not found: {source}") from exc
    except json.JSONDecodeError as exc:
        raise BootstrapVerifierError(f"invalid JSON in {source}: {exc}") from exc
    except OSError as exc:
        raise BootstrapVerifierError(f"cannot read task file {source}: {exc}") from exc
    return task_from_dict(data, source_path=str(source))


# Re-exported for callers that prefer constructing bytes directly.
__all__ = [
    "VerificationTask",
    "decode_byte_value",
    "load_task",
    "task_from_dict",
    "to_bytes",
]
