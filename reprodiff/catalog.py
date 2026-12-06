"""Object directory (catalog) for one package.

A catalog maps stable logical object numbers to physical byte ranges inside a
package.  It also resolves raw pointer addresses to every catalog object whose
range contains the address -- normally one hit, but several when multiple
directory entries alias the same physical object.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .model import CatalogEntry, TargetRef

__all__ = ["Catalog", "load_catalog_file", "catalog_from_json"]


class Catalog:
    """An ordered, unique collection of :class:`CatalogEntry`."""

    def __init__(self, entries: Iterable[CatalogEntry] = ()) -> None:
        ordered = tuple(entries)
        ids = [entry.logical_id for entry in ordered]
        duplicates = sorted({oid for oid in ids if ids.count(oid) > 1})
        if duplicates:
            raise ValueError(f"duplicate logical_id in catalog: {duplicates}")
        self._entries: tuple[CatalogEntry, ...] = ordered
        self._by_id: dict[int, CatalogEntry] = {e.logical_id: e for e in ordered}

    # -- basic access -------------------------------------------------------

    @property
    def entries(self) -> tuple[CatalogEntry, ...]:
        """Entries in directory (input) order."""
        return self._entries

    def get(self, logical_id: int) -> CatalogEntry | None:
        return self._by_id.get(logical_id)

    def __contains__(self, logical_id: object) -> bool:
        return logical_id in self._by_id

    def __len__(self) -> int:
        return len(self._entries)

    def ids(self) -> tuple[int, ...]:
        """Logical ids in directory order."""
        return tuple(self._by_id)

    def sorted_ids(self) -> list[int]:
        return sorted(self._by_id)

    # -- pointer resolution -------------------------------------------------

    def resolve(self, address: int) -> list[TargetRef]:
        """Resolve a package address to all containing objects.

        The match is half-open: ``offset <= address < offset + size``.
        Hits are returned in directory order.  Shared ranges produce multiple
        :class:`TargetRef` hits with different logical ids but the same
        in-object displacement.
        """
        hits: list[TargetRef] = []
        for entry in self._entries:
            if entry.offset <= address < entry.end:
                hits.append(TargetRef(entry.logical_id, address - entry.offset, entry))
        return hits

    # -- sharing / aliasing topology ---------------------------------------

    def share_groups(self) -> list[frozenset[int]]:
        """Logical-id groups that share the exact same physical range.

        Only groups with at least two entries are returned, in first-seen
        order of their physical range.
        """
        groups: dict[tuple[int, int], list[int]] = {}
        order: list[tuple[int, int]] = []
        for entry in self._entries:
            key = (entry.offset, entry.size)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(entry.logical_id)
        return [frozenset(groups[key]) for key in order if len(groups[key]) > 1]

    def share_edges(self) -> frozenset[tuple[int, int]]:
        """All unordered logical-id pairs backed by the same physical range."""
        edges: set[tuple[int, int]] = set()
        for group in self.share_groups():
            ids = sorted(group)
            for i, left_id in enumerate(ids):
                for right_id in ids[i + 1 :]:
                    edges.add((left_id, right_id))
        return frozenset(edges)

    def describe(self) -> str:
        parts = [f"catalog({len(self._entries)} entries)"]
        for entry in self._entries:
            name = f" {entry.name!r}" if entry.name else ""
            parts.append(
                f"  #{entry.logical_id}{name} @0x{entry.offset:x}+0x{entry.size:x}"
            )
        return "\n".join(parts)

    # -- serialisation ------------------------------------------------------

    @classmethod
    def from_json(cls, obj: Any) -> "Catalog":
        """Build a catalog from parsed JSON.

        Accepted shapes::

            {"entries": [{"logical_id": 1, "offset": 64, "size": 128,
                          "name": "root"}, ...]}

            [{"logical_id": 1, "offset": 64, "size": 128}, ...]

            {"1": {"offset": 64, "size": 128, "name": "root"},
             "2": [96, 32]}
        """
        if isinstance(obj, Catalog):
            return obj
        if isinstance(obj, dict) and "entries" in obj:
            raw_entries = obj["entries"]
            if not isinstance(raw_entries, list):
                raise ValueError("catalog JSON 'entries' must be a list")
            return cls(_entry_from_dict(item) for item in raw_entries)
        if isinstance(obj, list):
            return cls(_entry_from_dict(item) for item in obj)
        if isinstance(obj, dict):
            entries: list[CatalogEntry] = []
            for key, value in obj.items():
                logical_id = int(key)
                if isinstance(value, dict):
                    entries.append(_entry_from_dict({**value, "logical_id": logical_id}))
                elif isinstance(value, (list, tuple)) and len(value) in (2, 3):
                    offset, size = int(value[0]), int(value[1])
                    name = str(value[2]) if len(value) == 3 else None
                    entries.append(CatalogEntry(logical_id, offset, size, name))
                else:
                    raise ValueError(
                        f"catalog shorthand for object {key!r} must be "
                        "{{offset, size}} or [offset, size], got {value!r}"
                    )
            return cls(entries)
        raise ValueError(f"unsupported catalog JSON shape: {type(obj).__name__}")


def _entry_from_dict(item: Any) -> CatalogEntry:
    if not isinstance(item, dict):
        raise ValueError(f"catalog entry must be an object, got {item!r}")
    if "logical_id" not in item and "id" in item:
        item = {**item, "logical_id": item["id"]}
    if "logical_id" not in item:
        raise ValueError(f"catalog entry is missing 'logical_id': {item!r}")
    if "offset" not in item or "size" not in item:
        raise ValueError(f"catalog entry {item.get('logical_id')!r} needs 'offset' and 'size'")
    name = item.get("name")
    return CatalogEntry(
        logical_id=int(item["logical_id"]),
        offset=int(item["offset"]),
        size=int(item["size"]),
        name=str(name) if name is not None else None,
    )


def catalog_from_json(text: str | bytes) -> Catalog:
    """Parse a catalog from a JSON string/bytes."""
    return Catalog.from_json(json.loads(text))


def load_catalog_file(path: str | Path) -> Catalog:
    """Load a catalog from a UTF-8 JSON file."""
    return catalog_from_json(Path(path).read_text(encoding="utf-8"))
