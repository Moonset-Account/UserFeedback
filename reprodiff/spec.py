"""Field descriptions (layouts) for logical objects.

A :class:`Layout` maps each logical object id to the ordered list of
:class:`~reprodiff.model.FieldSpec` describing its fields.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .model import FieldKind, FieldSpec

__all__ = ["Layout", "layout_from_json", "load_layout_file", "field_spec_from_dict"]


class Layout:
    """Immutable mapping ``logical object id -> ordered field specs``."""

    def __init__(
        self,
        fields: Mapping[int, Sequence[FieldSpec]] | Sequence[FieldSpec] | None = None,
    ) -> None:
        grouped: dict[int, list[FieldSpec]] = {}
        if fields is None:
            pass
        elif isinstance(fields, Mapping):
            for object_id, specs in fields.items():
                grouped[int(object_id)] = tuple(specs)  # type: ignore[assignment]
        else:
            for spec in fields:
                object_id = getattr(spec, "object_id", None)
                if object_id is None:
                    raise ValueError(
                        "a flat FieldSpec sequence requires specs carrying object_id; "
                        "use a {object_id: [FieldSpec, ...]} mapping instead"
                    )
                grouped.setdefault(int(object_id), []).append(spec)
        self._fields: dict[int, tuple[FieldSpec, ...]] = {
            oid: tuple(specs) for oid, specs in grouped.items()
        }

    def get(self, object_id: int) -> tuple[FieldSpec, ...] | None:
        return self._fields.get(object_id)

    def __contains__(self, object_id: object) -> bool:
        return object_id in self._fields

    def object_ids(self) -> list[int]:
        return sorted(self._fields)

    def all_specs(self) -> list[tuple[int, FieldSpec]]:
        out: list[tuple[int, FieldSpec]] = []
        for object_id in sorted(self._fields):
            for spec in self._fields[object_id]:
                out.append((object_id, spec))
        return out

    def __repr__(self) -> str:
        return f"Layout(objects={self.object_ids()})"

    # -- serialisation ------------------------------------------------------

    @classmethod
    def from_json(cls, obj: Any) -> "Layout":
        """Build a layout from parsed JSON.

        Supported shapes::

            {"objects": {
                "1": [{"name": "magic", "offset": 0, "size": 4, "kind": "bytes"}, ...],
                "2": [...]
            }}

            {"fields": [{"object": 1, "name": "magic", "offset": 0, "size": 4}, ...]}

            {"1": [ {"name": ..., ...}, ... ], "2": [...]}
        """
        if isinstance(obj, Layout):
            return obj
        if isinstance(obj, Mapping) and "objects" in obj:
            return cls(_mapping_from_object_map(obj["objects"]))
        if isinstance(obj, Mapping) and "fields" in obj:
            raw_fields = obj["fields"]
            if not isinstance(raw_fields, list):
                raise ValueError("layout JSON 'fields' must be a list")
            mapping: dict[int, list[FieldSpec]] = {}
            for item in raw_fields:
                spec, object_id = field_spec_from_dict(item, require_object=True)
                mapping.setdefault(object_id, []).append(spec)  # type: ignore[arg-type]
            return cls(mapping)
        if isinstance(obj, Mapping):
            return cls(_mapping_from_object_map(obj))
        if isinstance(obj, list):
            mapping = {}
            for item in obj:
                spec, object_id = field_spec_from_dict(item, require_object=True)
                mapping.setdefault(object_id, []).append(spec)  # type: ignore[arg-type]
            return cls(mapping)
        raise ValueError(f"unsupported layout JSON shape: {type(obj).__name__}")


def _mapping_from_object_map(obj_map: Any) -> dict[int, tuple[FieldSpec, ...]]:
    if not isinstance(obj_map, Mapping):
        raise ValueError("layout 'objects' must be an object mapping id -> field list")
    mapping: dict[int, tuple[FieldSpec, ...]] = {}
    for key, specs in obj_map.items():
        object_id = int(key)
        if not isinstance(specs, list):
            raise ValueError(f"layout for object {object_id} must be a list of field specs")
        mapping[object_id] = tuple(field_spec_from_dict(item) for item in specs)
    return mapping


def field_spec_from_dict(
    item: Any, require_object: bool = False
) -> tuple[FieldSpec, int | None]:
    """Parse one field spec dict.

    Returns ``(FieldSpec, object_id)``; ``object_id`` is only present when the
    dict carries an ``object``/``object_id`` key (flat layouts).
    """
    if not isinstance(item, dict):
        raise ValueError(f"field spec must be an object, got {item!r}")
    if "name" not in item:
        raise ValueError(f"field spec is missing 'name': {item!r}")
    if "offset" not in item:
        raise ValueError(f"field {item.get('name')!r} is missing 'offset'")

    size = item.get("size", item.get("width"))
    if size is None:
        raise ValueError(f"field {item['name']!r} is missing 'size' (or 'width')")

    kind = FieldKind.coerce(item.get("kind", "bytes"))
    spec = FieldSpec(
        name=str(item["name"]),
        offset=int(item["offset"]),
        size=int(size),
        kind=kind,
        endian=str(item.get("endian", "little")),
        base=str(item.get("base", "package")),
        note=item.get("note") or item.get("description"),
    )
    object_id: int | None = None
    if "object" in item:
        object_id = int(item["object"])
    elif "object_id" in item:
        object_id = int(item["object_id"])
    if require_object and object_id is None:
        raise ValueError(f"flat field spec {spec.name!r} must declare 'object'")
    return spec, object_id


def layout_from_json(text: str | bytes) -> Layout:
    return Layout.from_json(json.loads(text))


def load_layout_file(path: str | Path) -> Layout:
    return layout_from_json(Path(path).read_text(encoding="utf-8"))
