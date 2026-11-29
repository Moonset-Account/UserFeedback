"""Static isolation checking for declared device physical-memory windows.

Public API
----------
Model types
    :class:`DeviceWindow`, :class:`PageOwner`, :class:`SharedDeclaration`,
    :class:`PlatformConfig`
Errors
    :class:`IsolationInputError`
Analysis
    :func:`check_platform`, :func:`revoke_window`,
    :func:`expanded_page_range`, :func:`mapped_page_indexes`
Results
    :class:`CheckReport`, :class:`PageRecord`, :class:`PageMapping`,
    :class:`WindowCoverage`, :class:`MergedShare`, :class:`Finding`,
    :class:`RevocationResult`, :class:`PageChange`
Helpers
    :func:`format_flags`, :func:`parse_flags`, :func:`page_identity`,
    :func:`frame_identity`
"""

from .checker import (
    CheckReport,
    DevicePagePermission,
    Finding,
    MergedShare,
    PageChange,
    PageMapping,
    PageRecord,
    RevocationResult,
    WindowCoverage,
    check_platform,
    expanded_page_range,
    mapped_page_indexes,
    revoke_window,
)
from .model import (
    READ,
    WRITE,
    DeviceWindow,
    IsolationInputError,
    PageOwner,
    PlatformConfig,
    SharedDeclaration,
    flags_of,
    format_flags,
    frame_identity,
    page_identity,
    parse_flags,
)

__all__ = [
    "READ",
    "WRITE",
    "CheckReport",
    "DevicePagePermission",
    "DeviceWindow",
    "Finding",
    "IsolationInputError",
    "MergedShare",
    "PageChange",
    "PageMapping",
    "PageOwner",
    "PageRecord",
    "PlatformConfig",
    "RevocationResult",
    "SharedDeclaration",
    "WindowCoverage",
    "check_platform",
    "expanded_page_range",
    "flags_of",
    "format_flags",
    "frame_identity",
    "mapped_page_indexes",
    "page_identity",
    "parse_flags",
    "revoke_window",
]

__version__ = "1.0.0"
