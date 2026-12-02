"""Release metadata projection and public artifact comparison.

Raw artifacts remain byte strings and are always passed unchanged to transform
tables.  A :class:`ReleasePolicy` may additionally project selected artifacts
to public bytes by removing designated metadata before convergence/cross-seed
comparison.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .errors import CanonicalizationError
from .models import BuildGraph, to_bytes

Canonicalizer = Callable[[bytes], bytes]


def identity_normalizer(data: bytes) -> bytes:
    """Return raw bytes unchanged."""
    return bytes(data)


def _remove_json_path(obj: Any, path: Sequence[str]) -> None:
    if not path:
        return
    key, *rest = path
    if not isinstance(obj, dict):
        return
    if key not in obj:
        return
    if rest:
        _remove_json_path(obj[key], rest)
    else:
        del obj[key]


class JsonStripMetadataNormalizer:
    """Parse a UTF-8 JSON byte artifact, remove metadata paths, and canonically encode it.

    Dotted paths such as ``"meta.generated_at"`` address nested fields.  The
    canonical encoding uses sorted object keys and compact separators so that
    formatting/key order in raw metadata does not affect public comparison.
    """

    def __init__(
        self,
        fields: Sequence[str | Sequence[str]] = (),
        *,
        ensure_ascii: bool = False,
    ) -> None:
        self.paths: tuple[tuple[str, ...], ...] = tuple(
            tuple(field.split(".")) if isinstance(field, str) else tuple(field) for field in fields
        )
        self.ensure_ascii = ensure_ascii

    def __call__(self, data: bytes) -> bytes:
        raw = bytes(data)
        try:
            text = raw.decode("utf-8")
            obj = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CanonicalizationError(
                f"cannot strip JSON metadata from {len(raw)} byte artifact: {exc}"
            ) from exc
        for path in self.paths:
            _remove_json_path(obj, path)
        try:
            return json.dumps(
                obj,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=self.ensure_ascii,
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise CanonicalizationError(f"canonical JSON encoding failed: {exc}") from exc

    def to_spec(self) -> dict[str, Any]:
        return {
            "type": "json_strip_fields",
            "fields": [".".join(path) for path in self.paths],
            "ensure_ascii": self.ensure_ascii,
        }


def strip_json_metadata(fields: Sequence[str | Sequence[str]]) -> JsonStripMetadataNormalizer:
    """Functional constructor for :class:`JsonStripMetadataNormalizer`."""
    return JsonStripMetadataNormalizer(fields)


@dataclass(frozen=True)
class ReleasePolicy:
    """Declare which artifact slots are public and how each is normalized.

    ``target_artifacts=None`` means "all stage-produced artifacts" when a
    graph is supplied.  Artifact ids absent from ``normalizers`` use identity.
    """

    target_artifacts: tuple[str, ...] | None = None
    normalizers: Mapping[str, Canonicalizer] = field(default_factory=dict)
    default_normalizer: Canonicalizer = identity_normalizer

    def targets_for(self, graph: BuildGraph) -> tuple[str, ...]:
        if self.target_artifacts is not None:
            return tuple(self.target_artifacts)
        return graph.produced_artifact_ids

    def normalizer_for(self, artifact_id: str) -> Canonicalizer:
        return self.normalizers.get(artifact_id, self.default_normalizer)

    def public_snapshot(
        self,
        snapshot: Mapping[str, bytes],
        graph: BuildGraph | None = None,
        targets: Sequence[str] | None = None,
    ) -> dict[str, bytes]:
        if targets is None:
            if self.target_artifacts is not None:
                targets = self.target_artifacts
            elif graph is not None:
                targets = self.targets_for(graph)
            else:
                raise ValueError("either graph or explicit targets must be provided")
        result: dict[str, bytes] = {}
        for artifact_id in targets:
            if artifact_id not in snapshot:
                raise CanonicalizationError(f"public target {artifact_id!r} is absent from snapshot")
            result[artifact_id] = to_bytes(self.normalizer_for(artifact_id)(snapshot[artifact_id]))
        return result

    def to_spec(self) -> dict[str, Any]:
        return {
            "targets": list(self.target_artifacts) if self.target_artifacts is not None else None,
            "normalizers": {
                artifact_id: getattr(normalizer, "to_spec", lambda: {"type": "identity"})()
                for artifact_id, normalizer in self.normalizers.items()
            },
        }
