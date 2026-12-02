"""Acyclic weighted-state index over a read-only, byte-sorted object directory.

The index is a minimized deterministic acyclic automaton (a weighted DAWG):

* Every byte key maps to a unique root-to-terminal path.
* Edges carry a *non-negative* weight increment; the root stores the common
  base offset (the minimum offset reachable from the whole index).
* The full offset of a key is

      root.base + sum(edge increments along the path) + terminal tail value

  where the terminal tail value is zero for a non-terminal state.
* For every non-empty prefix, the minimum offset reachable below that prefix
  is pushed as far forward as possible: the edge entering the prefix carries
  (minimum below prefix) - (minimum below the parent prefix), so every
  increment and every terminal tail value is non-negative.
* States are shared *only* when their terminal tail value and all byte edges
  (target state, increment) are identical, giving a canonical, reproducible
  representation.

Construction uses an incremental Daciuk-style algorithm over keys supplied
in lexicographic byte order: states belonging to fully built suffixes are
frozen and interned by their structural signature, so equal suffixes collapse
to a single shared state.
"""

from .index import OffsetIndex, LoadedOffsetIndex

__all__ = ["OffsetIndex", "LoadedOffsetIndex"]
