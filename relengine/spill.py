"""Bounded-memory staging on local files.

The update cursor must run with a very small memory budget while still producing
the same plan and the same apply order.  This module provides two staging
containers:

* ``SpillList`` keeps at most ``budget`` records in memory and writes the rest
  to JSON-lines segment files in order.
* ``SpillSorter`` keeps at most ``budget`` records in memory, writes sorted
  runs, and merges runs pairwise (two records in memory at a time) into one
  sorted stream.

All files live inside a private temporary directory owned by a ``SpillSpace``.
Only scalars used by the engine are encoded: ``None``, ``bool``, ``int``,
``str`` and ``Decimal`` (plus tuples/lists/dicts of those).
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Iterator


# ---------------------------------------------------------------------------
# scalar codec (JSON lines, no pickle)


def _encode(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, Decimal):
        return {"$decimal": str(obj)}
    if isinstance(obj, float):
        raise TypeError("float values are not supported; use Decimal for exact keys")
    if isinstance(obj, tuple):
        return {"$tuple": [_encode(item) for item in obj]}
    if isinstance(obj, list):
        return {"$list": [_encode(item) for item in obj]}
    if isinstance(obj, dict):
        return {"$dict": [[_encode(key), _encode(value)] for key, value in obj.items()]}
    raise TypeError(f"cannot stage value of type {type(obj)!r}")


def _decode(obj: Any) -> Any:
    if isinstance(obj, list):
        return [_decode(item) for item in obj]
    if isinstance(obj, dict):
        if len(obj) == 1:
            if "$decimal" in obj:
                return Decimal(obj["$decimal"])
            if "$tuple" in obj:
                return tuple(_decode(item) for item in obj["$tuple"])
            if "$list" in obj:
                return [_decode(item) for item in obj["$list"]]
            if "$dict" in obj:
                return {_decode(key): _decode(value) for key, value in obj["$dict"]}
        raise ValueError(f"invalid encoded record: {obj!r}")
    return obj


@dataclass(frozen=True)
class StageStats:
    """Observable staging statistics for one container."""

    name: str
    records: int
    segments: int
    peak_in_memory: int


def _write_lines(path: Path, records: Iterable[Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(_encode(record), separators=(",", ":")))
            handle.write("\n")


def _read_lines(path: Path) -> Iterator[Any]:
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield _decode(json.loads(line))


class SpillSpace:
    """Owns a private temporary directory used for staged records.

    With no ``root`` the space lives in the system temporary directory, so a
    batch never litters the working tree; pass ``root`` to choose a location
    (useful when inspecting the staged segments).  ``close()`` removes it.
    """

    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            self._dir = Path(tempfile.mkdtemp(prefix="relengine-spill-"))
            self.root = self._dir
        else:
            root_path = Path(root)
            root_path.mkdir(parents=True, exist_ok=True)
            self.root = root_path
            self._dir = Path(tempfile.mkdtemp(prefix="relengine-spill-", dir=str(root_path)))
        self._closed = False
        self._tag_counter = 0

    @property
    def directory(self) -> Path:
        return self._dir

    @property
    def closed(self) -> bool:
        return self._closed

    def new_tag(self, base: str) -> str:
        self._tag_counter += 1
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in base)
        return f"{safe}-{self._tag_counter:04d}"

    def segment_path(self, tag: str, index: int) -> Path:
        if self._closed:
            raise RuntimeError("spill space is closed")
        return self._dir / f"{tag}-{index:08d}.jsonl"

    def remove(self, path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def file_count(self) -> int:
        if self._closed:
            return 0
        return sum(1 for _ in self._dir.glob("*.jsonl"))

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            shutil.rmtree(self._dir, ignore_errors=True)

    def __enter__(self) -> "SpillSpace":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


class SpillList:
    """Ordered staged list with bounded in-memory buffering."""

    def __init__(self, space: SpillSpace, budget: int, name: str) -> None:
        if budget < 2:
            raise ValueError("memory budget must be at least 2 records")
        self._space = space
        self._budget = budget
        self._name = name
        self._tag = space.new_tag(name)
        self._buffer: list[Any] = []
        self._segments = 0
        self._records = 0
        self._peak = 0
        self._finished = False

    def append(self, item: Any) -> None:
        if self._finished:
            raise RuntimeError("cannot append after finish")
        _encode(item)  # validate eagerly so a bad record never poisons a later flush
        self._buffer.append(item)
        self._records += 1
        self._peak = max(self._peak, len(self._buffer))
        if len(self._buffer) >= self._budget:
            self._flush()

    def _flush(self) -> None:
        if not self._buffer:
            return
        path = self._space.segment_path(self._tag, self._segments)
        _write_lines(path, self._buffer)
        self._segments += 1
        self._buffer.clear()

    def finish(self) -> None:
        if not self._finished:
            self._flush()
            self._finished = True

    def __len__(self) -> int:
        return self._records

    def _segment_items(self, index: int) -> Iterator[Any]:
        yield from _read_lines(self._space.segment_path(self._tag, index))

    def __iter__(self) -> Iterator[Any]:
        if not self._finished:
            raise RuntimeError("finish() the staged list before iterating")
        for index in range(self._segments):
            yield from self._segment_items(index)
        yield from self._buffer

    def iter_reverse(self) -> Iterator[Any]:
        if not self._finished:
            raise RuntimeError("finish() the staged list before iterating")
        yield from reversed(self._buffer)
        for index in range(self._segments - 1, -1, -1):
            items = list(self._segment_items(index))
            yield from reversed(items)

    def stats(self) -> StageStats:
        return StageStats(self._name, self._records, self._segments, self._peak)


class SpillSorter:
    """External sort with a bounded in-memory buffer and pairwise merges."""

    def __init__(self, space: SpillSpace, budget: int, name: str) -> None:
        if budget < 2:
            raise ValueError("memory budget must be at least 2 records")
        self._space = space
        self._budget = budget
        self._name = name
        self._tag = space.new_tag(name)
        self._buffer: list[tuple[tuple[Any, ...], int, Any]] = []
        self._next_seq = 0
        self._levels: dict[int, Path] = {}
        self._segments = 0
        self._records = 0
        self._peak = 0
        self._finished = False
        self._memory_mode = False
        self._final_path: Path | None = None

    def add(self, key: tuple[Any, ...], payload: Any) -> None:
        if self._finished:
            raise RuntimeError("cannot add after finish")
        if not isinstance(key, tuple):
            raise TypeError("sort key must be a tuple")
        record = (key, self._next_seq, payload)
        self._next_seq += 1
        self._buffer.append(record)
        self._records += 1
        self._peak = max(self._peak, len(self._buffer))
        if len(self._buffer) >= self._budget:
            self._flush_run()

    # -- runs ------------------------------------------------------------
    def _new_path(self) -> Path:
        path = self._space.segment_path(self._tag, self._segments)
        self._segments += 1
        return path

    def _flush_run(self) -> None:
        if not self._buffer:
            return
        self._buffer.sort(key=lambda record: (record[0], record[1]))
        path = self._new_path()
        _write_lines(path, self._buffer)
        self._buffer.clear()
        self._place_run(path)

    def _place_run(self, path: Path) -> None:
        level = 0
        while level in self._levels:
            other = self._levels.pop(level)
            path = self._merge_paths(other, path)
            level += 1
        self._levels[level] = path

    def _merge_paths(self, left: Path, right: Path) -> Path:
        self._peak = max(self._peak, 2)
        output = self._new_path()
        left_iter = iter(_read_lines(left))
        right_iter = iter(_read_lines(right))
        with output.open("w", encoding="utf-8") as handle:
            left_record = next(left_iter, None)
            right_record = next(right_iter, None)
            while left_record is not None or right_record is not None:
                if right_record is None:
                    chosen, source = left_record, left_iter
                elif left_record is None:
                    chosen, source = right_record, right_iter
                elif (left_record[0], left_record[1]) <= (right_record[0], right_record[1]):
                    chosen, source = left_record, left_iter
                else:
                    chosen, source = right_record, right_iter
                handle.write(json.dumps(_encode(chosen), separators=(",", ":")))
                handle.write("\n")
                if source is left_iter:
                    left_record = next(left_iter, None)
                else:
                    right_record = next(right_iter, None)
        self._space.remove(left)
        self._space.remove(right)
        return output

    def finish(self) -> None:
        if self._finished:
            return
        if not self._levels:
            self._buffer.sort(key=lambda record: (record[0], record[1]))
            self._memory_mode = True
            self._finished = True
            return
        if self._buffer:
            self._flush_run()
        paths = [self._levels[level] for level in sorted(self._levels)]
        self._levels.clear()
        while len(paths) > 1:
            merged: list[Path] = []
            index = 0
            while index + 1 < len(paths):
                merged.append(self._merge_paths(paths[index], paths[index + 1]))
                index += 2
            if index < len(paths):
                merged.append(paths[index])
            paths = merged
        self._final_path = paths[0] if paths else None
        self._finished = True

    def __iter__(self) -> Iterator[tuple[tuple[Any, ...], Any]]:
        if not self._finished:
            raise RuntimeError("finish() the sorter before iterating")
        if self._memory_mode:
            for key, _seq, payload in self._buffer:
                yield key, payload
            return
        if self._final_path is None:
            return
        for key, _seq, payload in _read_lines(self._final_path):
            yield key, payload

    def stats(self) -> StageStats:
        return StageStats(self._name, self._records, self._segments, self._peak)
