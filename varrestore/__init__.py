"""varrestore — reconstruct readable variable bits from a paused-process snapshot.

Public API overview
-------------------
Core entry points:

* :func:`restore_variable` / :func:`restore` / :func:`resolve_variable`
* :class:`Restorer`
* :class:`LocationTable`
* :class:`Snapshot`, :class:`RegisterFile`, :class:`MemoryMap`, :class:`MemoryChunk`

Declarative / JSON:

* :func:`scenario_from_dict`, :func:`load_scenario`,
  :func:`restore_from_dict`, :func:`restore_from_file`
* :func:`table_from_dict`, :func:`snapshot_from_dict`,
  :func:`expr_from_dict`, :func:`piece_from_dict`, :func:`entry_from_dict`,
  :func:`spec_from_dict`

Model types:

* Expressions: :class:`RegExpr`, :class:`MemExpr`, :class:`ConstExpr`,
  :class:`RegisterBase`, :class:`AddressBase`, :class:`Piece`,
  :class:`LocationRange`, :class:`LocationEntry`, :class:`VariableSpec`
* Results: :class:`VariableResult`, :class:`BitConflict`,
  :class:`ConflictOption`, :class:`SourceOrigin`, :class:`BitState`
* Helpers: :class:`Endianness`

Errors:

* :class:`VarRestoreError`, :class:`LocationNotFoundError`,
  :class:`AmbiguousLocationError`, :class:`InvalidLocationError`,
  :class:`SnapshotError`

The package uses only the Python standard library and targets Python 3.11.
"""

from __future__ import annotations

from .bitutils import Endianness, as_int, bit_mask, extract_bits
from .errors import (
    AmbiguousLocationError,
    InvalidLocationError,
    LocationNotFoundError,
    SnapshotError,
    VarRestoreError,
)
from .engine import (
    Restorer,
    SourceReading,
    evaluate_atomic,
    evaluate_entry,
    resolve_variable,
    restore,
    restore_variable,
)
from .loader import (
    entry_from_dict,
    expr_from_dict,
    load_scenario,
    piece_from_dict,
    restore_from_dict,
    restore_from_file,
    scenario_from_dict,
    snapshot_from_dict,
    spec_from_dict,
    table_from_dict,
)
from .model import (
    AddressBase,
    BitConflict,
    BitState,
    ConflictOption,
    ConstExpr,
    LocationEntry,
    LocationRange,
    MemExpr,
    Piece,
    RegExpr,
    RegisterBase,
    SourceOrigin,
    VariableResult,
    VariableSpec,
    normalize_inline_path,
)
from .snapshot import MemoryChunk, MemoryMap, MemoryRead, RegisterFile, Snapshot
from .table import LocationTable

__version__ = "1.0.0"

__all__ = [
    # version / helpers
    "__version__",
    "Endianness",
    "as_int",
    "bit_mask",
    "extract_bits",
    # errors
    "VarRestoreError",
    "LocationNotFoundError",
    "AmbiguousLocationError",
    "InvalidLocationError",
    "SnapshotError",
    # snapshot
    "Snapshot",
    "RegisterFile",
    "MemoryMap",
    "MemoryChunk",
    "MemoryRead",
    # model
    "RegExpr",
    "MemExpr",
    "ConstExpr",
    "RegisterBase",
    "AddressBase",
    "Piece",
    "LocationRange",
    "LocationEntry",
    "VariableSpec",
    "VariableResult",
    "BitConflict",
    "ConflictOption",
    "SourceOrigin",
    "BitState",
    "normalize_inline_path",
    # table / engine
    "LocationTable",
    "Restorer",
    "SourceReading",
    "evaluate_atomic",
    "evaluate_entry",
    "restore_variable",
    "restore",
    "resolve_variable",
    # loader
    "scenario_from_dict",
    "load_scenario",
    "restore_from_dict",
    "restore_from_file",
    "table_from_dict",
    "snapshot_from_dict",
    "expr_from_dict",
    "piece_from_dict",
    "entry_from_dict",
    "spec_from_dict",
]
