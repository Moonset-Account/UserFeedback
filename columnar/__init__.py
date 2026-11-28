"""Columnar in-memory store with dictionary merging and a cursor layer.

Public API:

* ``NULL`` / ``is_null`` -- missing-value sentinel, distinct from ``""``.
* ``LocalDictionary`` / ``GlobalDictionary`` -- code <-> value mappings.
* ``Store`` -- batches, versions, ``merge()``, ``reclaim()``.
* ``Cursor`` / ``CodeRef`` -- code-first iteration with late decoding.
* ``MergeInterrupted`` -- raised by a partially applied (interrupted) merge.
"""
from .dictionaries import (
    NULL,
    GlobalDictionary,
    LocalDictionary,
    is_null,
    sort_key,
)
from .store import Batch, BatchEpoch, MergeInterrupted, Store
from .cursor import CodeRef, Cursor

__all__ = [
    "NULL",
    "is_null",
    "sort_key",
    "LocalDictionary",
    "GlobalDictionary",
    "Store",
    "Batch",
    "BatchEpoch",
    "MergeInterrupted",
    "Cursor",
    "CodeRef",
]
