"""JSON persistence for shard indexes.

Indexes are stored as a single JSON object with base64 payloads.  The format
is self describing: ``load_index`` validates every table and needs no reference
to the original shard.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
from typing import List, Sequence

from .errors import IndexFormatError

__all__ = ["encode_lengths", "decode_lengths", "dump_index", "load_index", "read_json"]


def encode_lengths(lengths: Sequence[int]) -> str:
    """Gap-encode record lengths (small numbers afterwards) and base64 them."""
    gaps: List[int] = []
    previous = 0
    for value in lengths:
        if value < 0:
            raise ValueError("record lengths must be non-negative")
        gaps.append(value - previous)
        previous = value
    text = ",".join(str(v) for v in gaps)
    return base64.b64encode(text.encode("ascii")).decode("ascii")


def decode_lengths(encoded: str) -> List[int]:
    try:
        raw = base64.b64decode(encoded.encode("ascii"), validate=True)
        parts = raw.decode("ascii").split(",")
        values = [int(p) for p in parts if p != ""]
    except (ValueError, UnicodeDecodeError) as exc:  # binascii.Error is a ValueError
        raise IndexFormatError(f"malformed length table: {exc}") from exc
    lengths: List[int] = []
    running = 0
    for gap in values:
        running += gap
        if running < 0:
            raise IndexFormatError("length table underflows")
        lengths.append(running)
    return lengths


def dump_index(index, path: str) -> None:
    """Atomically write ``index`` to ``path`` as JSON."""
    data = index.to_dict()
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".logindex-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise IndexFormatError(f"cannot read index: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise IndexFormatError(f"index is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise IndexFormatError("index root must be a JSON object")
    return data


def load_index(path: str):
    from .shard import ShardIndex

    return ShardIndex.from_dict(read_json(path))
