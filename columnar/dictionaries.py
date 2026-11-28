"""Dictionary encodings for the columnar in-memory store.

Two dictionary flavours exist:

* :class:`LocalDictionary` -- one per batch, codes assigned in encounter order.
* :class:`GlobalDictionary` -- built by a merge, one code per logical value,
  codes assigned in sorted order of the decoded values.

Missing values are represented by the ``NULL`` sentinel, which is a value
distinct from every real payload -- in particular from the empty string.
"""
from __future__ import annotations

__all__ = ["NULL", "is_null", "sort_key", "LocalDictionary", "GlobalDictionary"]


class _NullType:
    """Singleton sentinel for missing values.

    ``NULL is NULL`` always holds, and ``NULL != ""`` (and any other value).
    A constant hash is used so behaviour does not depend on hash randomization.
    """

    _instance: "_NullType | None" = None

    def __new__(cls) -> "_NullType":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return "NULL"

    def __eq__(self, other: object) -> bool:
        return self is other

    def __ne__(self, other: object) -> bool:
        return self is not other

    def __hash__(self) -> int:
        return 0x4E554C4C  # "NULL"


NULL = _NullType()


def is_null(value: object) -> bool:
    """Return True iff *value* is the missing-value sentinel."""
    return value is NULL


def sort_key(value: object) -> tuple:
    """Total order used by the global dictionary.

    The key is derived from the *decoded logical value* (what a reader's
    snapshot would show), never from any local code.  Ordering:

        NULL  <  numbers (int/float)  <  strings

    The empty string is an ordinary string, so it sorts after NULL and
    before any non-empty string -- it never collides with NULL.
    """
    if value is NULL:
        return (0, 0.0, "")
    if isinstance(value, bool):
        raise TypeError("bool values are not supported")
    if isinstance(value, (int, float)):
        return (1, float(value), "")
    if isinstance(value, str):
        return (2, 0.0, value)
    raise TypeError(f"unsupported value type: {type(value)!r}")


class LocalDictionary:
    """Per-batch dictionary.  Codes are assigned in encounter order."""

    def __init__(self, values=()):
        self._values: list = []
        self._index: dict = {}
        for v in values:
            self.encode(v)

    def encode(self, value) -> int:
        """Return the code for *value*, allocating a new one if unseen."""
        code = self._index.get(value)
        if code is None:
            code = len(self._values)
            self._values.append(value)
            self._index[value] = code
        return code

    def decode(self, code: int):
        """Return the value stored under *code*."""
        return self._values[code]

    def __len__(self) -> int:
        return len(self._values)

    @property
    def values(self) -> tuple:
        """All values in code order."""
        return tuple(self._values)


class GlobalDictionary:
    """Merged dictionary: one code per logical value, codes in sorted order.

    Built from the *decoded values* of the reader-visible snapshot, so the
    same logical value appearing in several batches receives exactly one
    code, and ``NULL`` never collides with ``""``.
    """

    def __init__(self, values):
        self._values = sorted(set(values), key=sort_key)
        self._index = {v: i for i, v in enumerate(self._values)}

    def encode(self, value) -> int:
        """Return the global code for *value* (must be a known value)."""
        return self._index[value]

    def decode(self, code: int):
        """Return the value stored under *code*."""
        return self._values[code]

    def __len__(self) -> int:
        return len(self._values)

    @property
    def values(self) -> tuple:
        """All values in code order (sorted by :func:`sort_key`)."""
        return tuple(self._values)
