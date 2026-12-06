"""pseudonym_perm — versioned reversible pseudonym numbering.

Public API overview
-------------------
>>> from pseudonym_perm import PseudonymLibrary, ReservedNumberError
>>> lib = PseudonymLibrary()
>>> lib.add_version("v1", lo=100, hi=109, reserved=[100, 104, 108],
...                 key=b"local-synthetic-key")
VersionConfig(...)
>>> pseudo = lib.encode("v1", 101)
>>> lib.decode("v1", pseudo)
101
>>> record = lib.export_record("v1", 101)
>>> lib.restore_record(record)
101

The package is stdlib-only (Python 3.11).  See ``README.md`` for the full
specification, the byte-order rules, the small-domain verification table and
the recorded test scope.
"""

from __future__ import annotations

from .domain import LicenseDomain, smallest_even_width
from .errors import (
    DomainConfigurationError,
    ExportFormatError,
    NumberOutOfRangeError,
    PseudonymError,
    ReservedNumberError,
    UnknownVersionError,
    VersionExistsError,
)
from .feistel import (
    ROUNDS,
    WalkResult,
    feistel_forward,
    feistel_inverse,
    forward_walk,
    reverse_walk,
    round_mask,
    round_message,
)
from .table import (
    DEMO_HI,
    DEMO_KEY,
    DEMO_LO,
    DEMO_RESERVED,
    DEMO_VERSION,
    TableRow,
    build_demo_library,
    build_mask_rows,
    build_table_rows,
    render_csv,
    render_markdown,
)
from .versioning import (
    EXPORT_FORMAT,
    VERSIONS_FILE_FORMAT,
    PseudonymLibrary,
    VersionConfig,
)

__version__ = "1.0.0"

__all__ = [
    # main facade
    "PseudonymLibrary",
    "VersionConfig",
    "LicenseDomain",
    "smallest_even_width",
    # errors
    "PseudonymError",
    "DomainConfigurationError",
    "NumberOutOfRangeError",
    "ReservedNumberError",
    "UnknownVersionError",
    "VersionExistsError",
    "ExportFormatError",
    # primitives (also useful for independent verification)
    "ROUNDS",
    "WalkResult",
    "round_message",
    "round_mask",
    "feistel_forward",
    "feistel_inverse",
    "forward_walk",
    "reverse_walk",
    # demo table
    "DEMO_VERSION",
    "DEMO_LO",
    "DEMO_HI",
    "DEMO_RESERVED",
    "DEMO_KEY",
    "TableRow",
    "build_demo_library",
    "build_table_rows",
    "build_mask_rows",
    "render_markdown",
    "render_csv",
    # record formats
    "EXPORT_FORMAT",
    "VERSIONS_FILE_FORMAT",
]
