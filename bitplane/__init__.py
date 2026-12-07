"""Bit-plane index module for signed fixed-width integer columns.

A column of signed integers of width ``w`` bits is stored as ``w`` bit
planes, one machine word (64 bits) per plane per block, together with a
null bitmap.  All operations work directly on the planes: range tests and
signed addition are performed word-at-a-time (64 rows in parallel) with a
bit-serial ripple carry, never materialising a Python int per stored row.
"""

from .core import (
    WORD_BITS,
    MASK,
    ALL,
    ANY,
    ROLLBACK,
    NULLIFY,
    ArithmeticOverflowError,
    OpStats,
    Range,
    Predicate,
    BitPlaneColumn,
    BitPlaneTable,
)

__all__ = [
    "WORD_BITS",
    "MASK",
    "ALL",
    "ANY",
    "ROLLBACK",
    "NULLIFY",
    "ArithmeticOverflowError",
    "OpStats",
    "Range",
    "Predicate",
    "BitPlaneColumn",
    "BitPlaneTable",
]
