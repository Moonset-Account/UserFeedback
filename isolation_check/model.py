"""Declarative data model for the static device-memory isolation checker.

The model contains no code that maps memory, programs a device, or talks to a
machine.  It only records what a platform configuration *claims* about
physical memory, and the checker derives the page-level consequences.

Addresses are physical byte offsets.  Windows and frames are half-open
intervals ``[start, end)``.  A page is identified by its aligned physical
start address, so the same physical page reached through two different
translation offsets has one identity.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Optional, Tuple

READ = "r"
WRITE = "w"
VALID_FLAGS = frozenset({READ, WRITE})


class IsolationInputError(ValueError):
    """A declaration is malformed or internally inconsistent."""


def format_flags(flags) -> str:
    """Render permissions canonically as ``rw``, ``r``, ``w`` or ``-``."""
    flags = frozenset(flags)
    unknown = flags - VALID_FLAGS
    if unknown:
        raise IsolationInputError(
            "unknown permission flag(s): %s" % ", ".join(sorted(unknown))
        )
    text = (READ if READ in flags else "") + (WRITE if WRITE in flags else "")
    return text or "-"


def flags_of(text: str) -> frozenset:
    """Inverse of :func:`format_flags`; ``"-"`` yields the empty set."""
    if not isinstance(text, str):
        raise IsolationInputError("permission flags must be a string")
    if text == "-":
        return frozenset()
    unknown = frozenset(text) - VALID_FLAGS
    if unknown:
        raise IsolationInputError(
            "unknown permission flag(s): %s" % ", ".join(sorted(unknown))
        )
    return frozenset(text)


def parse_flags(text: str) -> frozenset:
    """Parse ``r``, ``w``, ``rw``, ``wr`` or ``-`` into a permission set."""
    if not isinstance(text, str):
        raise IsolationInputError("permission flags must be a string")
    if text == "-":
        return frozenset()
    if text not in ("r", "w", "rw", "wr", ""):
        raise IsolationInputError(
            "permission flags must be one of 'r', 'w', 'rw', 'wr' or '-'"
        )
    return frozenset(text)


def page_identity(page_start: int, page_size: int) -> str:
    """Stable identity for an aligned page, independent of any translation."""
    digest = hashlib.sha256(
        ("page:%x:%x" % (page_start, page_size)).encode("ascii")
    ).hexdigest()
    return "ph-" + digest[:16]


def frame_identity(frame_start: int, frame_end: int, page_size: int) -> str:
    """Stable identity for a physically contiguous frame."""
    digest = hashlib.sha256(
        ("frame:%x:%x:%x" % (frame_start, frame_end, page_size)).encode("ascii")
    ).hexdigest()
    return "fh-" + digest[:16]


def _require_int(value, label: str, minimum: Optional[int] = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise IsolationInputError("%s must be an integer" % label)
    if minimum is not None and value < minimum:
        raise IsolationInputError("%s must be >= %d" % (label, minimum))
    return value


@dataclass(frozen=True)
class DeviceWindow:
    """A half-open physical window claimed by one device.

    ``device`` is the device's owning identity on the platform; page owners
    use the same namespace.  ``translate`` is added to a platform-physical
    address to obtain the address the device sees, so it does not select or
    shift any pages, only the device's view of them.
    """

    name: str
    device: str
    start: int
    end: int
    read: bool = True
    write: bool = False
    translate: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise IsolationInputError("device window needs a non-empty name")
        if not isinstance(self.device, str) or not self.device:
            raise IsolationInputError("device window %s needs a device" % self.name)
        _require_int(self.start, "window %s start" % self.name, 0)
        _require_int(self.end, "window %s end" % self.name, 0)
        _require_int(self.translate, "window %s translate" % self.name)
        if self.end <= self.start:
            raise IsolationInputError(
                "window %s is empty or inverted: [%d, %d)"
                % (self.name, self.start, self.end)
            )
        if not isinstance(self.read, bool) or not isinstance(self.write, bool):
            raise IsolationInputError(
                "window %s permissions must be booleans" % self.name
            )
        if self.write and not self.read:
            raise IsolationInputError(
                "window %s requests write without read" % self.name
            )
        if not self.read:
            raise IsolationInputError(
                "window %s requests no permission; an inactive window cannot "
                "claim a physical range" % self.name
            )

    @property
    def flags(self) -> frozenset:
        result = set()
        if self.read:
            result.add(READ)
        if self.write:
            result.add(WRITE)
        return frozenset(result)

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def device_start(self) -> int:
        return self.start + self.translate

    @property
    def device_end(self) -> int:
        return self.end + self.translate


@dataclass(frozen=True)
class PageOwner:
    """Ownership of one or more whole aligned physical pages."""

    start: int
    end: int
    owner: str

    def __post_init__(self) -> None:
        if not isinstance(self.owner, str) or not self.owner:
            raise IsolationInputError("page owner needs a non-empty name")
        _require_int(self.start, "owner %s start" % self.owner, 0)
        _require_int(self.end, "owner %s end" % self.owner, 0)
        if self.end <= self.start:
            raise IsolationInputError(
                "owner %s has an empty or inverted range [%d, %d)"
                % (self.owner, self.start, self.end)
            )

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class SharedDeclaration:
    """An explicit read-only sharing declaration by one device.

    Declarations are merged into one sharing agreement only when they name
    the *same physical frame* and the *same purpose*.  A merged agreement
    lets exactly its participant devices read the frame's pages; it never
    grants write access.
    """

    device: str
    frame_start: int
    frame_end: int
    purpose: str
    read_only: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.device, str) or not self.device:
            raise IsolationInputError("shared declaration needs a device")
        if not isinstance(self.purpose, str) or not self.purpose:
            raise IsolationInputError(
                "shared declaration for %s needs a sharing purpose" % self.device
            )
        _require_int(self.frame_start, "shared frame start", 0)
        _require_int(self.frame_end, "shared frame end", 0)
        if self.frame_end <= self.frame_start:
            raise IsolationInputError(
                "shared frame for %s is empty or inverted: [%d, %d)"
                % (self.device, self.frame_start, self.frame_end)
            )
        if not self.read_only:
            raise IsolationInputError(
                "shared declaration for %s is not read-only; read-write "
                "sharing is rejected" % self.device
            )

    @property
    def frame_size(self) -> int:
        return self.frame_end - self.frame_start

    @property
    def key(self) -> Tuple[int, int, str]:
        return (self.frame_start, self.frame_end, self.purpose)


@dataclass(frozen=True)
class PlatformConfig:
    """A complete platform declaration handed to the checker."""

    page_size: int
    windows: Tuple[DeviceWindow, ...] = ()
    page_owners: Tuple[PageOwner, ...] = ()
    shared_declarations: Tuple[SharedDeclaration, ...] = ()

    def __post_init__(self) -> None:
        _require_int(self.page_size, "page_size")
        if self.page_size <= 0 or self.page_size & (self.page_size - 1):
            raise IsolationInputError("page_size must be a positive power of two")

    @classmethod
    def from_dict(cls, data: dict) -> "PlatformConfig":
        if not isinstance(data, dict):
            raise IsolationInputError("configuration must be a mapping")
        try:
            windows = tuple(
                DeviceWindow(
                    name=w["name"],
                    device=w["device"],
                    start=w["start"],
                    end=w["end"],
                    read=w.get("read", True),
                    write=w.get("write", False),
                    translate=w.get("translate", 0),
                )
                for w in data.get("windows", ())
            )
            owners = tuple(
                PageOwner(start=o["start"], end=o["end"], owner=o["owner"])
                for o in data.get("page_owners", ())
            )
            shared = tuple(
                SharedDeclaration(
                    device=s["device"],
                    frame_start=s["frame_start"],
                    frame_end=s["frame_end"],
                    purpose=s["purpose"],
                    read_only=s.get("read_only", True),
                )
                for s in data.get("shared_declarations", ())
            )
            return cls(
                page_size=data["page_size"],
                windows=windows,
                page_owners=owners,
                shared_declarations=shared,
            )
        except KeyError as exc:
            raise IsolationInputError("missing configuration key: %s" % exc) from exc

    @classmethod
    def from_json_file(cls, path: str) -> "PlatformConfig":
        """Load a configuration from a local JSON file."""
        with open(path, "r", encoding="utf-8") as handle:
            try:
                data = json.load(handle)
            except json.JSONDecodeError as exc:
                raise IsolationInputError("invalid JSON: %s" % exc) from exc
        return cls.from_dict(data)

    def to_dict(self) -> dict:
        return {
            "page_size": self.page_size,
            "windows": [
                {
                    "name": w.name,
                    "device": w.device,
                    "start": w.start,
                    "end": w.end,
                    "read": w.read,
                    "write": w.write,
                    "translate": w.translate,
                }
                for w in self.windows
            ],
            "page_owners": [
                {"start": o.start, "end": o.end, "owner": o.owner}
                for o in self.page_owners
            ],
            "shared_declarations": [
                {
                    "device": s.device,
                    "frame_start": s.frame_start,
                    "frame_end": s.frame_end,
                    "purpose": s.purpose,
                    "read_only": s.read_only,
                }
                for s in self.shared_declarations
            ],
        }
