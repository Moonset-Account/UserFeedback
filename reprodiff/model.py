"""Core data model for the reproducible-build resource-package comparator.

The model is intentionally format-agnostic: a *package* is a binary blob plus
an *object catalog* (logical object number -> physical byte range), and a
*field layout* describes how fields are laid out inside each logical object.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Sequence

__all__ = [
    "FieldKind",
    "FieldSpec",
    "CatalogEntry",
    "TargetRef",
    "Package",
    "CompareOptions",
    "PathStep",
    "RootStep",
    "FieldStep",
    "TargetStep",
    "DiffPath",
    "DiffKind",
    "SemanticDiff",
    "IgnoredField",
    "CycleInfo",
    "DiffReport",
]

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class FieldKind(str, Enum):
    """Supported field descriptions.

    ``BYTES``      -- business payload, compared byte for byte.
    ``PADDING``    -- alignment fill, permitted noise, never compared.
    ``BUILD_TIME`` -- build timestamp, permitted noise, never compared.
    ``POINTER``    -- relative offset resolving into a catalog object;
                      compared as ``(target logical id, in-object offset)``.
    """

    BYTES = "bytes"
    PADDING = "padding"
    BUILD_TIME = "time"
    POINTER = "pointer"

    @classmethod
    def coerce(cls, value: "str | FieldKind") -> "FieldKind":
        if isinstance(value, FieldKind):
            return value
        if not isinstance(value, str):
            raise TypeError(f"field kind must be a string, got {type(value).__name__}")
        key = value.strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "bytes": cls.BYTES,
            "byte": cls.BYTES,
            "data": cls.BYTES,
            "business": cls.BYTES,
            "payload": cls.BYTES,
            "raw": cls.BYTES,
            "padding": cls.PADDING,
            "pad": cls.PADDING,
            "align": cls.PADDING,
            "alignment": cls.PADDING,
            "alignment_padding": cls.PADDING,
            "time": cls.BUILD_TIME,
            "timestamp": cls.BUILD_TIME,
            "build_time": cls.BUILD_TIME,
            "build_timestamp": cls.BUILD_TIME,
            "mtime": cls.BUILD_TIME,
            "built_at": cls.BUILD_TIME,
            "pointer": cls.POINTER,
            "ptr": cls.POINTER,
            "offset": cls.POINTER,
            "relative_offset": cls.POINTER,
            "reference": cls.POINTER,
        }
        try:
            return aliases[key]
        except KeyError:
            raise ValueError(
                f"unknown field kind {value!r}; expected one of: "
                f"bytes, padding, time, pointer (common aliases are accepted)"
            ) from None


@dataclass(frozen=True)
class FieldSpec:
    """Description of one field inside a logical object.

    Attributes:
        name: stable field name used in difference paths.
        offset: byte offset of the field relative to the object start.
        size: field width in bytes.  For pointer fields this is the encoded
            integer width (1/2/4/8).
        kind: field category.
        endian: integer byte order used when decoding pointer fields.
        base: address base for pointer values:
            ``"package"`` -- value is a package-relative offset (default);
            ``"object"``  -- value is relative to the containing object start;
            ``"field"``   -- value is relative to the pointer field itself.
    """

    name: str
    offset: int
    size: int
    kind: FieldKind = FieldKind.BYTES
    endian: str = "little"
    base: str = "package"
    note: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("FieldSpec.name must be a non-empty string")
        if not isinstance(self.offset, int) or isinstance(self.offset, bool) or self.offset < 0:
            raise ValueError(f"FieldSpec.offset must be a non-negative int, got {self.offset!r}")
        if not isinstance(self.size, int) or isinstance(self.size, bool) or self.size <= 0:
            raise ValueError(f"FieldSpec.size must be a positive int, got {self.size!r}")
        object.__setattr__(self, "kind", FieldKind.coerce(self.kind))
        if self.endian not in ("little", "big"):
            raise ValueError(f"FieldSpec.endian must be 'little' or 'big', got {self.endian!r}")
        if self.base not in ("package", "object", "field"):
            raise ValueError(f"FieldSpec.base must be 'package', 'object' or 'field', got {self.base!r}")
        if self.kind is FieldKind.POINTER and self.size not in (1, 2, 4, 8):
            raise ValueError(
                f"pointer field {self.name!r} size must be 1, 2, 4 or 8 bytes, got {self.size}"
            )


@dataclass(frozen=True)
class CatalogEntry:
    """One object-directory entry in a single package.

    ``logical_id`` is the stable logical object number shared by both build
    architectures.  ``offset``/``size`` are the physical byte range in this
    package.  Several entries may share the exact same ``(offset, size)``
    range: that is the "multiple directory entries point at one object"
    situation.
    """

    logical_id: int
    offset: int
    size: int
    name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.logical_id, int) or isinstance(self.logical_id, bool):
            raise TypeError(f"CatalogEntry.logical_id must be an int, got {type(self.logical_id).__name__}")
        if not isinstance(self.offset, int) or isinstance(self.offset, bool) or self.offset < 0:
            raise ValueError(f"CatalogEntry.offset must be a non-negative int, got {self.offset!r}")
        if not isinstance(self.size, int) or isinstance(self.size, bool) or self.size < 0:
            raise ValueError(f"CatalogEntry.size must be a non-negative int, got {self.size!r}")

    @property
    def end(self) -> int:
        return self.offset + self.size


@dataclass(frozen=True)
class TargetRef:
    """A pointer resolution hit: a logical object plus the in-object displacement."""

    logical_id: int
    inner_offset: int
    entry: CatalogEntry

    @property
    def key(self) -> tuple[int, int]:
        """Canonical pointer target identity used for semantic comparison."""
        return (self.logical_id, self.inner_offset)


@dataclass
class Package:
    """A binary resource package together with its object catalog."""

    data: bytes
    catalog: "Any"  # Catalog, imported lazily by callers; duck-typed here
    label: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.data, memoryview):
            self.data = self.data.tobytes()
        elif isinstance(self.data, bytearray):
            self.data = bytes(self.data)
        elif not isinstance(self.data, bytes):
            raise TypeError(f"Package.data must be bytes-like, got {type(self.data).__name__}")
        for entry in self.catalog.entries:
            if entry.end > len(self.data):
                raise ValueError(
                    f"catalog entry logical_id={entry.logical_id} range "
                    f"[{entry.offset}, {entry.end}) exceeds package size {len(self.data)}"
                )

    def __len__(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class CompareOptions:
    """Toggles for the comparison engine."""

    #: Report logical ids present on only one side of the catalogs.
    check_catalog_ids: bool = True
    #: Compare catalog-declared object sizes.
    check_object_size: bool = True
    #: Compare the storage-alias partition (shared object vs split copies).
    check_sharing_topology: bool = True
    #: If a logical object has no field layout, compare its whole range as bytes.
    compare_unknown_objects: bool = True
    #: Number of surrounding bytes kept in hex previews.
    preview_context: int = 4


class DiffKind:
    """Stable machine-readable difference kinds."""

    BUSINESS_BYTES = "business_bytes"
    POINTER_TARGET = "pointer_target"
    POINTER_UNRESOLVED = "pointer_unresolved"
    OBJECT_SIZE_MISMATCH = "object_size_mismatch"
    FIELD_OUT_OF_BOUNDS = "field_out_of_bounds"
    CATALOG_ENTRY_MISSING = "catalog_entry_missing"
    SHARING_TOPOLOGY_CHANGED = "sharing_topology_changed"


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PathStep:
    def render(self) -> str:  # pragma: no cover - abstract
        raise NotImplementedError


@dataclass(frozen=True)
class RootStep(PathStep):
    """The export root is the object directory; each entry is a root object."""

    object_id: int
    name: str | None = None

    def render(self) -> str:
        text = f"root[{self.object_id}]"
        if self.name:
            text += f"({self.name})"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {"step": "root", "object_id": self.object_id, "name": self.name}


@dataclass(frozen=True)
class FieldStep(PathStep):
    name: str

    def render(self) -> str:
        if _IDENT_RE.match(self.name):
            return "." + self.name
        return "[" + json.dumps(self.name, ensure_ascii=False) + "]"

    def to_dict(self) -> dict[str, Any]:
        return {"step": "field", "name": self.name}


@dataclass(frozen=True)
class TargetStep(PathStep):
    """A pointer hop landing inside ``target_id`` at ``inner_offset``."""

    target_id: int
    inner_offset: int

    def render(self) -> str:
        return f" => obj[{self.target_id}]+0x{self.inner_offset:x}"

    def to_dict(self) -> dict[str, Any]:
        return {"step": "target", "target_id": self.target_id, "inner_offset": self.inner_offset}


@dataclass(frozen=True)
class DiffPath:
    """A deterministic path from the export root to a semantic difference."""

    steps: tuple[PathStep, ...] = ()

    def child(self, step: PathStep) -> "DiffPath":
        return DiffPath(self.steps + (step,))

    def __str__(self) -> str:
        return "".join(step.render() for step in self.steps) or "root"

    def to_list(self) -> list[dict[str, Any]]:
        return [step.to_dict() for step in self.steps]


# --------------------------------------------------------------------------- #
# Report objects
# --------------------------------------------------------------------------- #


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, (set, frozenset, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


@dataclass
class SemanticDiff:
    """One semantic difference with its root-reachable path."""

    kind: str
    path: DiffPath
    message: str
    severity: str = "semantic"  # "semantic" or "structural"
    left: Any = None
    right: Any = None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def path_text(self) -> str:
        return str(self.path)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "severity": self.severity,
            "path": self.path_text,
            "path_steps": self.path.to_list(),
            "message": self.message,
            "left": _json_safe(self.left),
            "right": _json_safe(self.right),
            "details": _json_safe(self.details),
        }


@dataclass(frozen=True)
class IgnoredField:
    object_id: int
    field_name: str
    kind: str


@dataclass(frozen=True)
class CycleInfo:
    path: DiffPath
    cycle: tuple[int, ...]


@dataclass
class DiffReport:
    """Result of comparing two packages."""

    equivalent: bool
    diffs: list[SemanticDiff]
    ignored: list[IgnoredField] = field(default_factory=list)
    cycles: list[CycleInfo] = field(default_factory=list)
    left_label: str = ""
    right_label: str = ""

    @property
    def first(self) -> SemanticDiff | None:
        """The first semantic difference in deterministic traversal order."""
        return self.diffs[0] if self.diffs else None

    def by_kind(self, kind: str) -> list[SemanticDiff]:
        return [d for d in self.diffs if d.kind == kind]

    def find(self, path_substring: str) -> SemanticDiff | None:
        """Return the first diff whose rendered path contains ``path_substring``."""
        for diff in self.diffs:
            if path_substring in diff.path_text:
                return diff
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "equivalent": self.equivalent,
            "left_label": self.left_label,
            "right_label": self.right_label,
            "diff_count": len(self.diffs),
            "first_path": self.first.path_text if self.first is not None else None,
            "diffs": [d.to_dict() for d in self.diffs],
            "ignored_count": len(self.ignored),
            "ignored_fields": [
                {"object_id": i.object_id, "field": i.field_name, "kind": i.kind}
                for i in self.ignored
            ],
            "cycles": [
                {"path": str(c.path), "cycle": list(c.cycle)} for c in self.cycles
            ],
        }

    def format_text(self, limit: int | None = None) -> str:
        from .report import render_text

        return render_text(self, limit=limit)
