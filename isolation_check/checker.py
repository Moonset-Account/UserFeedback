"""Static isolation analysis over declared physical memory windows.

The checker never touches a device or real memory.  It consumes a
:class:`~isolation_check.model.PlatformConfig` -- the half-open physical
windows each device declares, the page size, each window's translation
offset, the per-page owner, and any explicit read-only sharing -- and derives
the page-level consequences:

* the *coverage* of every window, expanded outward to whole pages;
* the *permissions* each aligned page actually ends up with, per device and
  in total, and the subset that ownership/sharing rules allow;
* *conflicting declarations*, including a window edge whose outward
  rounding reaches into a page owned by a neighbouring device; and
* the same analysis after a window's permission is revoked, so a review can
  show that a page covered by three partial windows loses exactly the
  revoked window's access.

Only defensive, local verification is implemented here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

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
)

_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}

# ``revocations`` maps a window name to the page indexes on which its grant is
# withdrawn.  ``None`` means "every page the window maps".
Revocations = Mapping[str, Optional[Iterable[int]]]


# ---------------------------------------------------------------------------
# Alignment helpers
# ---------------------------------------------------------------------------


def _align_down(address: int, page_size: int) -> int:
    return address - (address % page_size)


def _align_up(address: int, page_size: int) -> int:
    return _align_down(address + page_size - 1, page_size)


def expanded_page_range(window: DeviceWindow, page_size: int) -> Tuple[int, int]:
    """Aligned ``[first_page_start, end_exclusive)`` the window maps.

    The window is expanded outward to whole pages because a hardware mapping
    addresses whole pages.  A window whose end is one byte into a page
    therefore maps that entire page; that outward rounding is exactly the
    edge hazard the checker reports.
    """
    return _align_down(window.start, page_size), _align_up(window.end, page_size)


def mapped_page_indexes(window: DeviceWindow, page_size: int) -> List[int]:
    first, after_last = expanded_page_range(window, page_size)
    return list(range(first // page_size, after_last // page_size))


def _covered_bytes(window: DeviceWindow, page_start: int, page_size: int) -> int:
    lo = max(window.start, page_start)
    hi = min(window.end, page_start + page_size)
    return max(0, hi - lo)


def _union_bytes(intervals: Iterable[Tuple[int, int]]) -> int:
    total = 0
    current_start: Optional[int] = None
    current_end = 0
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if current_start is None or start > current_end:
            if current_start is not None:
                total += current_end - current_start
            current_start, current_end = start, end
        else:
            current_end = max(current_end, end)
    if current_start is not None:
        total += current_end - current_start
    return total


# ---------------------------------------------------------------------------
# Ownership
# ---------------------------------------------------------------------------


class _OwnerIndex:
    """Aligned page -> owning device, with duplicate/overlap detection."""

    def __init__(self, owners: Sequence[PageOwner], page_size: int) -> None:
        self.page_size = page_size
        self._by_page: Dict[int, str] = {}
        for owner in owners:
            if owner.start % page_size or owner.end % page_size:
                raise IsolationInputError(
                    "owner %s range [%d, %d) is not aligned to page size %d; "
                    "ownership must be declared per aligned page"
                    % (owner.owner, owner.start, owner.end, page_size)
                )
            for page_start in range(owner.start, owner.end, page_size):
                previous = self._by_page.get(page_start)
                if previous is not None and previous != owner.owner:
                    raise IsolationInputError(
                        "page at %d is claimed by both %s and %s; every page "
                        "must have exactly one owner"
                        % (page_start, previous, owner.owner)
                    )
                self._by_page[page_start] = owner.owner

    def owner_of(self, page_start: int) -> Optional[str]:
        return self._by_page.get(page_start)


# ---------------------------------------------------------------------------
# Result records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WindowCoverage:
    """The pages one device window actually maps."""

    name: str
    device: str
    declared_start: int
    declared_end: int
    translate: int
    read: bool
    write: bool
    first_page: int
    last_page: int
    page_count: int
    page_size: int

    @property
    def declared_flags(self) -> str:
        flags = set()
        if self.read:
            flags.add(READ)
        if self.write:
            flags.add(WRITE)
        return format_flags(flags)

    @property
    def declared_bytes(self) -> int:
        return self.declared_end - self.declared_start

    @property
    def mapped_bytes(self) -> int:
        return self.page_count * self.page_size

    def device_range(self) -> Tuple[int, int]:
        return (
            self.declared_start + self.translate,
            self.declared_end + self.translate,
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "device": self.device,
            "declared_start": self.declared_start,
            "declared_end": self.declared_end,
            "translate": self.translate,
            "declared_flags": self.declared_flags,
            "declared_bytes": self.declared_bytes,
            "mapped_bytes": self.mapped_bytes,
            "first_page": self.first_page,
            "last_page": self.last_page,
            "page_count": self.page_count,
            "device_range": list(self.device_range()),
        }


@dataclass(frozen=True)
class PageMapping:
    """One window's view of one aligned page."""

    window: str
    device: str
    declared_flags: str
    active: bool
    covered_bytes: int
    is_partial: bool
    owner_is_foreign: bool
    device_start: int
    device_end: int

    @property
    def effective_flags(self) -> str:
        return self.declared_flags if self.active else "-"

    @property
    def device_range(self) -> Tuple[int, int]:
        """The part of this page as seen through the window's translation."""
        return (self.device_start, self.device_end)

    def to_dict(self) -> dict:
        return {
            "window": self.window,
            "device": self.device,
            "declared_flags": self.declared_flags,
            "effective_flags": self.effective_flags,
            "active": self.active,
            "covered_bytes": self.covered_bytes,
            "is_partial": self.is_partial,
            "owner_is_foreign": self.owner_is_foreign,
            "device_range": [self.device_start, self.device_end],
        }


@dataclass(frozen=True)
class DevicePagePermission:
    """What one device may actually do with one page, and whether it may."""

    device: str
    effective_flags: str
    allowed_flags: str
    excess_flags: str
    is_owner: bool
    is_shared: bool
    windows: Tuple[str, ...]

    @property
    def can_read(self) -> bool:
        return READ in self.effective_flags

    @property
    def can_write(self) -> bool:
        return WRITE in self.effective_flags

    @property
    def is_unauthorised(self) -> bool:
        return self.excess_flags != "-"

    def to_dict(self) -> dict:
        return {
            "device": self.device,
            "effective_flags": self.effective_flags,
            "allowed_flags": self.allowed_flags,
            "excess_flags": self.excess_flags,
            "is_owner": self.is_owner,
            "is_shared": self.is_shared,
            "windows": list(self.windows),
        }


@dataclass(frozen=True)
class PageRecord:
    """The derived state of one aligned physical page."""

    index: int
    start: int
    end: int
    hash: str
    owner: Optional[str]
    mappings: Tuple[PageMapping, ...]
    effective_flags: str
    allowed_flags: str
    excess_flags: str
    shared_devices: Tuple[str, ...]
    revoked_windows: Tuple[str, ...]
    undeclared_bytes: int
    device_permissions: Tuple[DevicePagePermission, ...] = ()

    @property
    def readable(self) -> bool:
        return READ in self.effective_flags

    @property
    def writable(self) -> bool:
        return WRITE in self.effective_flags

    @property
    def active_mappings(self) -> Tuple[PageMapping, ...]:
        return tuple(m for m in self.mappings if m.active)

    @property
    def mapped(self) -> bool:
        return bool(self.active_mappings)

    @property
    def device_flags(self) -> Tuple[Tuple[str, str], ...]:
        return tuple(
            (perm.device, perm.effective_flags) for perm in self.device_permissions
        )

    @property
    def unauthorised_devices(self) -> Tuple[str, ...]:
        return tuple(
            perm.device for perm in self.device_permissions if perm.is_unauthorised
        )

    def permission_for(self, device: str) -> DevicePagePermission:
        for permission in self.device_permissions:
            if permission.device == device:
                return permission
        raise IsolationInputError(
            "device %r has no active mapping of page %d" % (device, self.index)
        )

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "start": self.start,
            "end": self.end,
            "hash": self.hash,
            "owner": self.owner,
            "mappings": [m.to_dict() for m in self.mappings],
            "device_flags": [list(pair) for pair in self.device_flags],
            "device_permissions": [p.to_dict() for p in self.device_permissions],
            "effective_flags": self.effective_flags,
            "allowed_flags": self.allowed_flags,
            "excess_flags": self.excess_flags,
            "shared_devices": list(self.shared_devices),
            "revoked_windows": list(self.revoked_windows),
            "undeclared_bytes": self.undeclared_bytes,
        }


@dataclass(frozen=True)
class MergedShare:
    """A read-only sharing agreement: same frame identity and same purpose."""

    frame_start: int
    frame_end: int
    purpose: str
    devices: Tuple[str, ...]
    pages: Tuple[int, ...]
    identity: str

    def to_dict(self) -> dict:
        return {
            "identity": self.identity,
            "frame_start": self.frame_start,
            "frame_end": self.frame_end,
            "purpose": self.purpose,
            "devices": list(self.devices),
            "pages": list(self.pages),
        }


@dataclass(frozen=True)
class Finding:
    """One conflict, warning, or informational note."""

    code: str
    severity: str
    message: str
    pages: Tuple[int, ...] = ()
    windows: Tuple[str, ...] = ()
    devices: Tuple[str, ...] = ()
    owners: Tuple[str, ...] = ()

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    def key(self) -> tuple:
        return (self.code, self.severity, self.pages, self.windows, self.devices, self.owners)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "pages": list(self.pages),
            "windows": list(self.windows),
            "devices": list(self.devices),
            "owners": list(self.owners),
        }


@dataclass(frozen=True)
class CheckReport:
    """Full result of checking one platform configuration."""

    report_version: int
    page_size: int
    pages: Tuple[PageRecord, ...]
    windows: Tuple[WindowCoverage, ...]
    shares: Tuple[MergedShare, ...]
    findings: Tuple[Finding, ...]
    revocations: Mapping[str, Optional[FrozenSet[int]]] = field(default_factory=dict)

    @property
    def errors(self) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity == "error")

    @property
    def warnings(self) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity == "warning")

    @property
    def is_isolated(self) -> bool:
        return not self.errors

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page(self, index: int) -> PageRecord:
        """Return the record for page *index* (not the tuple offset).

        Pages are numbered by their position in physical memory, so page 3
        exists at index 3 even when the config starts at page 3.
        """
        if index < 0:
            raise IsolationInputError("page index %d is negative" % index)
        for record in self.pages:
            if record.index == index:
                return record
        raise IsolationInputError(
            "page index %d is not covered by any window (covered: %s)"
            % (index, ", ".join(str(p.index) for p in self.pages) or "none")
        )

    def page_by_address(self, address: int) -> PageRecord:
        if address < 0:
            raise IsolationInputError("negative physical address")
        return self.page(address // self.page_size)

    def page_by_hash(self, value: str) -> PageRecord:
        for record in self.pages:
            if record.hash == value:
                return record
        raise IsolationInputError("unknown page hash %r" % value)

    def codes(self) -> Tuple[str, ...]:
        return tuple(sorted({f.code for f in self.findings}))

    def findings_with(self, code: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.code == code)

    @property
    def writable_pages(self) -> Tuple[int, ...]:
        return tuple(p.index for p in self.pages if p.writable)

    @property
    def readable_pages(self) -> Tuple[int, ...]:
        return tuple(p.index for p in self.pages if p.readable)

    def to_dict(self) -> dict:
        return {
            "report_version": self.report_version,
            "page_size": self.page_size,
            "pages": [p.to_dict() for p in self.pages],
            "windows": [w.to_dict() for w in self.windows],
            "shares": [s.to_dict() for s in self.shares],
            "findings": [f.to_dict() for f in self.findings],
            "revocations": {
                name: {"all": True} if pages is None else {"pages": sorted(pages)}
                for name, pages in self.revocations.items()
            },
            "summary": {
                "pages": self.page_count,
                "errors": len(self.errors),
                "warnings": len(self.warnings),
                "isolated": self.is_isolated,
            },
        }

    def render_text(self) -> str:
        lines = [
            "page_size=%d pages=%d errors=%d warnings=%d isolated=%s"
            % (
                self.page_size,
                self.page_count,
                len(self.errors),
                len(self.warnings),
                self.is_isolated,
            )
        ]
        for window in self.windows:
            lines.append(
                "window %s[%s] phys=[%d,%d) dev=[%d,%d) pages=%d-%d flags=%s"
                % (
                    window.name,
                    window.device,
                    window.declared_start,
                    window.declared_end,
                    window.declared_start + window.translate,
                    window.declared_end + window.translate,
                    window.first_page,
                    window.last_page,
                    window.declared_flags,
                )
            )
        for page in self.pages:
            lines.append(
                "page %d [%d,%d) %s owner=%s effective=%s allowed=%s excess=%s "
                "windows=%s"
                % (
                    page.index,
                    page.start,
                    page.end,
                    page.hash,
                    page.owner or "-",
                    page.effective_flags,
                    page.allowed_flags,
                    page.excess_flags,
                    ",".join(
                        "%s:%s" % (m.window, m.effective_flags) for m in page.mappings
                    )
                    or "-",
                )
            )
        for finding in self.findings:
            lines.append("%s %s: %s" % (finding.severity, finding.code, finding.message))
        return "\n".join(lines)


@dataclass(frozen=True)
class PageChange:
    """Before/after view of one page across a revocation."""

    index: int
    hash: str
    owner: Optional[str]
    before_effective_flags: str
    after_effective_flags: str
    before_allowed_flags: str
    after_allowed_flags: str
    lost_flags: str
    gained_flags: str
    before_windows: Tuple[str, ...]
    after_windows: Tuple[str, ...]
    became_unmapped: bool
    revoked_window_before_flags: str = "-"
    revoked_window_after_flags: str = "-"
    revoked_window_lost_flags: str = "-"
    device_before_flags: str = "-"
    device_after_flags: str = "-"
    device_lost_flags: str = "-"

    @property
    def lost_write(self) -> bool:
        return (
            WRITE in self.before_effective_flags
            and WRITE not in self.after_effective_flags
        )

    @property
    def lost_read(self) -> bool:
        return (
            READ in self.before_effective_flags
            and READ not in self.after_effective_flags
        )

    @property
    def revoked_window_lost_write(self) -> bool:
        return (
            WRITE in self.revoked_window_before_flags
            and WRITE not in self.revoked_window_after_flags
        )

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "hash": self.hash,
            "owner": self.owner,
            "before_effective_flags": self.before_effective_flags,
            "after_effective_flags": self.after_effective_flags,
            "before_allowed_flags": self.before_allowed_flags,
            "after_allowed_flags": self.after_allowed_flags,
            "lost_flags": self.lost_flags,
            "gained_flags": self.gained_flags,
            "before_windows": list(self.before_windows),
            "after_windows": list(self.after_windows),
            "lost_write": self.lost_write,
            "lost_read": self.lost_read,
            "became_unmapped": self.became_unmapped,
            "revoked_window_before_flags": self.revoked_window_before_flags,
            "revoked_window_after_flags": self.revoked_window_after_flags,
            "revoked_window_lost_flags": self.revoked_window_lost_flags,
            "revoked_window_lost_write": self.revoked_window_lost_write,
            "device_before_flags": self.device_before_flags,
            "device_after_flags": self.device_after_flags,
            "device_lost_flags": self.device_lost_flags,
        }


@dataclass(frozen=True)
class RevocationResult:
    """Outcome of withdrawing one window's permission and re-checking."""

    window: str
    revoked_pages: Optional[Tuple[int, ...]]
    affected_page_indexes: Tuple[int, ...]
    page_changes: Tuple[PageChange, ...]
    before: CheckReport
    after: CheckReport
    resolved_findings: Tuple[Finding, ...]
    remaining_findings: Tuple[Finding, ...]
    new_findings: Tuple[Finding, ...]

    @property
    def is_isolated_after(self) -> bool:
        return self.after.is_isolated

    @property
    def fully_unmapped_pages(self) -> Tuple[int, ...]:
        return tuple(c.index for c in self.page_changes if c.became_unmapped)

    @property
    def still_writable_pages(self) -> Tuple[int, ...]:
        return tuple(
            c.index for c in self.page_changes if WRITE in c.after_effective_flags
        )

    @property
    def lost_write_pages(self) -> Tuple[int, ...]:
        return tuple(c.index for c in self.page_changes if c.lost_write)

    def to_dict(self) -> dict:
        return {
            "window": self.window,
            "revoked_pages": (
                None if self.revoked_pages is None else list(self.revoked_pages)
            ),
            "affected_page_indexes": list(self.affected_page_indexes),
            "page_changes": [c.to_dict() for c in self.page_changes],
            "resolved_findings": [f.to_dict() for f in self.resolved_findings],
            "remaining_findings": [f.to_dict() for f in self.remaining_findings],
            "new_findings": [f.to_dict() for f in self.new_findings],
            "after": self.after.to_dict(),
        }


# ---------------------------------------------------------------------------
# Sharing analysis
# ---------------------------------------------------------------------------


def _merge_shares(
    config: PlatformConfig,
    owner_index: _OwnerIndex,
    windows_by_device: Mapping[str, Tuple[DeviceWindow, ...]],
    revoked: Mapping[str, FrozenSet[int]],
) -> Tuple[Tuple[MergedShare, ...], Dict[Tuple[int, str], Tuple[dict, ...]], List[Finding]]:
    """Merge read-only declarations into per-(frame, purpose) agreements.

    Two declarations merge only when they name the same physical frame (the
    same frame identity) *and* the same purpose.  A lone declaration is
    unmergeable and is reported rather than silently granting read access.
    """
    page_size = config.page_size
    findings: List[Finding] = []
    shares: List[MergedShare] = []
    grants: Dict[Tuple[int, str], List[dict]] = {}

    grouped: Dict[Tuple[int, int, str], List[SharedDeclaration]] = {}
    for decl in config.shared_declarations:
        if decl.device not in windows_by_device:
            findings.append(
                Finding(
                    code="SHARE_UNKNOWN_DEVICE",
                    severity="error",
                    message=(
                        "shared declaration for %r does not match any device window"
                        % decl.device
                    ),
                    devices=(decl.device,),
                )
            )
            continue
        if decl.frame_start % page_size or decl.frame_end % page_size:
            findings.append(
                Finding(
                    code="SHARE_UNALIGNED_FRAME",
                    severity="error",
                    message=(
                        "shared frame for %s [%d, %d) is not aligned to page size %d"
                        % (decl.device, decl.frame_start, decl.frame_end, page_size)
                    ),
                    devices=(decl.device,),
                )
            )
            continue
        grouped.setdefault(decl.key, []).append(decl)

    # One device declaring the same frame for several purposes is ambiguous:
    # the declarations are grouped per purpose, so none of them can merge with
    # themselves and the merge result is easy to misread.  Declarations with
    # different purposes by *different* devices are not flagged as a purpose
    # conflict; they are simply kept in separate groups and, if lone, surface
    # as SHARE_UNMERGEABLE.
    purposes_by_device_frame: Dict[Tuple[str, int, int], set] = {}
    for decl in config.shared_declarations:
        if decl.device in windows_by_device and not (
            decl.frame_start % page_size or decl.frame_end % page_size
        ):
            purposes_by_device_frame.setdefault(
                (decl.device, decl.frame_start, decl.frame_end), set()
            ).add(decl.purpose)
    for (device, frame_start, frame_end), purposes in sorted(
        purposes_by_device_frame.items()
    ):
        if len(purposes) > 1:
            identity = frame_identity(frame_start, frame_end, page_size)
            findings.append(
                Finding(
                    code="SHARE_PURPOSE_MISMATCH",
                    severity="error",
                    message=(
                        "device %s declares frame %s [%d, %d) for different "
                        "purposes %s; only declarations with one common purpose "
                        "may merge, so none of these do"
                        % (
                            device,
                            identity,
                            frame_start,
                            frame_end,
                            ", ".join(sorted(repr(p) for p in purposes)),
                        )
                    ),
                    pages=tuple(range(frame_start // page_size, frame_end // page_size)),
                    devices=(device,),
                )
            )

    # The same physical range can only be shared through one frame identity.
    # Overlapping but distinct frames with the same purpose are reported as a
    # warning: they are not merged, and the overlap invites a mistaken merge.
    seen_by_purpose: Dict[str, List[Tuple[int, int]]] = {}
    for decl in config.shared_declarations:
        if decl.device not in windows_by_device or (
            decl.frame_start % page_size or decl.frame_end % page_size
        ):
            continue
        frames = seen_by_purpose.setdefault(decl.purpose, [])
        if (decl.frame_start, decl.frame_end) not in frames:
            frames.append((decl.frame_start, decl.frame_end))
    for purpose, frames in sorted(seen_by_purpose.items()):
        for index, (start_a, end_a) in enumerate(frames):
            for start_b, end_b in frames[index + 1:]:
                if start_a < end_b and start_b < end_a:
                    findings.append(
                        Finding(
                            code="SHARE_FRAME_MISMATCH",
                            severity="warning",
                            message=(
                                "shared frames [%d, %d) and [%d, %d) overlap for "
                                "purpose %r without being the same frame identity; "
                                "they cannot be merged"
                                % (start_a, end_a, start_b, end_b, purpose)
                            ),
                            pages=tuple(
                                range(
                                    min(start_a, start_b) // page_size,
                                    -(-max(end_a, end_b) // page_size),
                                )
                            ),
                        )
                    )

    for (frame_start, frame_end, purpose), decls in sorted(grouped.items()):
        identity = frame_identity(frame_start, frame_end, page_size)
        pages = tuple(range(frame_start // page_size, frame_end // page_size))
        devices = tuple(sorted({d.device for d in decls}))
        owners = {owner_index.owner_of(p * page_size) for p in pages}
        block_merge = False

        if None in owners:
            block_merge = True
            findings.append(
                Finding(
                    code="SHARE_UNOWNED_FRAME",
                    severity="error",
                    message=(
                        "shared frame %s [%d, %d) purpose %r includes pages with "
                        "no declared owner" % (identity, frame_start, frame_end, purpose)
                    ),
                    pages=pages,
                    devices=devices,
                )
            )
        if len(owners - {None}) > 1:
            block_merge = True
            findings.append(
                Finding(
                    code="SHARE_CROSS_OWNER_FRAME",
                    severity="error",
                    message=(
                        "shared frame %s [%d, %d) purpose %r spans owners %s"
                        % (
                            identity,
                            frame_start,
                            frame_end,
                            purpose,
                            ", ".join(sorted(o for o in owners if o)),
                        )
                    ),
                    pages=pages,
                    devices=devices,
                    owners=tuple(sorted(o for o in owners if o)),
                )
            )

        if len(devices) < 2:
            block_merge = True
            findings.append(
                Finding(
                    code="SHARE_UNMERGEABLE",
                    severity="error",
                    message=(
                        "read-only sharing of frame %s [%d, %d) for purpose %r has "
                        "only device %s; a second distinct declaration on the same "
                        "frame and purpose is required, so no read grant is issued"
                        % (
                            identity,
                            frame_start,
                            frame_end,
                            purpose,
                            devices[0] if devices else "-",
                        )
                    ),
                    pages=pages,
                    devices=devices,
                )
            )

        for device in devices:
            # A device may describe the same frame with several windows, so
            # the requirement is that the union of its active windows covers
            # every frame page, not that one window does.
            active_window_pages: Dict[str, set] = {}
            for window in windows_by_device.get(device, ()):
                window_pages = set(mapped_page_indexes(window, page_size))
                revoked_pages = revoked.get(window.name)
                if revoked_pages is not None:
                    window_pages -= set(revoked_pages)
                if window_pages:
                    active_window_pages[window.name] = window_pages
            device_pages: set = set()
            for window_pages in active_window_pages.values():
                device_pages |= window_pages
            if not set(pages) <= device_pages:
                block_merge = True
                missing = tuple(page for page in pages if page not in device_pages)
                findings.append(
                    Finding(
                        code="SHARE_DEVICE_NOT_MAPPED",
                        severity="error",
                        message=(
                            "device %s declares sharing of frame %s [%d, %d) "
                            "purpose %r but its active windows do not map "
                            "page(s) %s"
                            % (
                                device,
                                identity,
                                frame_start,
                                frame_end,
                                purpose,
                                ", ".join(str(p) for p in missing),
                            )
                        ),
                        pages=missing,
                        devices=(device,),
                    )
                )
                continue
            covering = [
                window
                for window in windows_by_device.get(device, ())
                if window.name in active_window_pages
                and active_window_pages[window.name] & set(pages)
            ]
            writable = [
                w.name
                for w in covering
                if w.write and device != owner_index.owner_of(pages[0] * page_size)
            ]
            if writable:
                # A read-only sharing declaration by a device that does not
                # own the frame, while that device asks to write it, is
                # contradictory.  The read grant is still recognised (so the
                # honest readers are not punished) and the write is left to
                # surface as excess permission.
                findings.append(
                    Finding(
                        code="SHARE_DEVICE_WRITABLE",
                        severity="error",
                        message=(
                            "device %s declares read-only sharing of frame %s "
                            "[%d, %d) purpose %r but does not own it and window(s) "
                            "%s request write"
                            % (
                                device,
                                identity,
                                frame_start,
                                frame_end,
                                purpose,
                                ", ".join(writable),
                            )
                        ),
                        pages=pages,
                        windows=tuple(writable),
                        devices=(device,),
                    )
                )

        if block_merge:
            continue

        shares.append(
            MergedShare(
                frame_start=frame_start,
                frame_end=frame_end,
                purpose=purpose,
                devices=devices,
                pages=pages,
                identity=identity,
            )
        )
        for page_index in pages:
            for device in devices:
                grants.setdefault((page_index, device), []).append(
                    {
                        "identity": identity,
                        "purpose": purpose,
                        "frame_start": frame_start,
                        "frame_end": frame_end,
                    }
                )

    frozen_grants = {
        key: tuple(sorted(items, key=lambda i: (i["identity"], i["purpose"])))
        for key, items in grants.items()
    }
    return tuple(shares), frozen_grants, findings


# ---------------------------------------------------------------------------
# Page derivation
# ---------------------------------------------------------------------------


def _derive_pages(
    config: PlatformConfig,
    owner_index: _OwnerIndex,
    grants: Mapping[Tuple[int, str], Tuple[dict, ...]],
    revoked: Mapping[str, FrozenSet[int]],
) -> Tuple[Tuple[PageRecord, ...], Tuple[WindowCoverage, ...]]:
    page_size = config.page_size
    per_page: Dict[int, List[DeviceWindow]] = {}
    coverage: List[WindowCoverage] = []

    for window in config.windows:
        pages = mapped_page_indexes(window, page_size)
        coverage.append(
            WindowCoverage(
                name=window.name,
                device=window.device,
                declared_start=window.start,
                declared_end=window.end,
                translate=window.translate,
                read=window.read,
                write=window.write,
                first_page=pages[0],
                last_page=pages[-1],
                page_count=len(pages),
                page_size=page_size,
            )
        )
        for page_index in pages:
            per_page.setdefault(page_index, []).append(window)

    records: List[PageRecord] = []
    for page_index in sorted(per_page):
        page_start = page_index * page_size
        page_end = page_start + page_size
        owner = owner_index.owner_of(page_start)
        mappings: List[PageMapping] = []
        revoked_here: List[str] = []
        covered_ranges: List[Tuple[int, int]] = []

        for window in per_page[page_index]:
            covered = _covered_bytes(window, page_start, page_size)
            revoked_pages = revoked.get(window.name)
            is_active = revoked_pages is None or page_index not in revoked_pages
            if not is_active:
                revoked_here.append(window.name)
            else:
                covered_ranges.append(
                    (max(window.start, page_start), min(window.end, page_end))
                )
            mappings.append(
                PageMapping(
                    window=window.name,
                    device=window.device,
                    declared_flags=format_flags(window.flags),
                    active=is_active,
                    covered_bytes=covered,
                    is_partial=covered < page_size,
                    owner_is_foreign=owner is not None and owner != window.device,
                    device_start=max(window.start, page_start) + window.translate,
                    device_end=min(window.end, page_end) + window.translate,
                )
            )

        # Permissions are tracked per device, not as one union, because a
        # device's write must not be excused by the owner's write on the same
        # page.  Only the device's own grant decides whether it is allowed.
        effective_by_device: Dict[str, set] = {}
        allowed_by_device: Dict[str, set] = {}
        windows_by_device: Dict[str, List[str]] = {}
        for mapping in mappings:
            if not mapping.active:
                continue
            windows_by_device.setdefault(mapping.device, []).append(mapping.window)
            flags = set(flags_of(mapping.declared_flags))
            effective_by_device.setdefault(mapping.device, set()).update(flags)
            if owner is not None and mapping.device == owner:
                allowed_by_device.setdefault(mapping.device, set()).update(flags)
            elif owner is not None and (page_index, mapping.device) in grants:
                # A merged read-only agreement permits reads only.
                allowed_by_device.setdefault(mapping.device, set()).update(flags & {READ})
        effective = set().union(*effective_by_device.values()) if effective_by_device else set()
        allowed = set().union(*allowed_by_device.values()) if allowed_by_device else set()
        excess = set()
        for device, flags in effective_by_device.items():
            excess |= flags - allowed_by_device.get(device, set())
        device_permissions = tuple(
            DevicePagePermission(
                device=device,
                effective_flags=format_flags(flags),
                allowed_flags=format_flags(allowed_by_device.get(device, set())),
                excess_flags=format_flags(flags - allowed_by_device.get(device, set())),
                is_owner=owner is not None and device == owner,
                is_shared=(page_index, device) in grants,
                windows=tuple(sorted(windows_by_device[device])),
            )
            for device, flags in sorted(effective_by_device.items())
        )
        shared_devices = tuple(
            sorted(
                {
                    mapping.device
                    for mapping in mappings
                    if mapping.active and (page_index, mapping.device) in grants
                }
            )
        )
        records.append(
            PageRecord(
                index=page_index,
                start=page_start,
                end=page_end,
                hash=page_identity(page_start, page_size),
                owner=owner,
                mappings=tuple(mappings),
                effective_flags=format_flags(effective),
                allowed_flags=format_flags(allowed),
                excess_flags=format_flags(excess),
                shared_devices=shared_devices,
                revoked_windows=tuple(sorted(set(revoked_here))),
                undeclared_bytes=page_size - _union_bytes(covered_ranges),
                device_permissions=device_permissions,
            )
        )

    return tuple(records), tuple(coverage)


# ---------------------------------------------------------------------------
# Conflict findings
# ---------------------------------------------------------------------------


def _window_findings(
    config: PlatformConfig,
    owner_index: _OwnerIndex,
    grants: Mapping[Tuple[int, str], Tuple[dict, ...]],
    revoked: Mapping[str, FrozenSet[int]],
) -> List[Finding]:
    page_size = config.page_size
    findings: List[Finding] = []

    for window in config.windows:
        revoked_pages = revoked.get(window.name)
        active_pages = [
            p
            for p in mapped_page_indexes(window, page_size)
            if revoked_pages is None or p not in revoked_pages
        ]
        if not active_pages:
            continue

        foreign_owners: Dict[str, List[int]] = {}
        for page_index in active_pages:
            page_start = page_index * page_size
            owner = owner_index.owner_of(page_start)
            covered = _covered_bytes(window, page_start, page_size)
            shared = (page_index, window.device) in grants

            if owner is None:
                findings.append(
                    Finding(
                        code="WINDOW_MAPS_UNOWNED_PAGE",
                        severity="error",
                        message=(
                            "window %s maps page %d which has no declared owner"
                            % (window.name, page_index)
                        ),
                        pages=(page_index,),
                        windows=(window.name,),
                        devices=(window.device,),
                    )
                )
                continue

            if owner != window.device and not shared:
                foreign_owners.setdefault(owner, []).append(page_index)
                if covered >= page_size:
                    code = "WINDOW_FOREIGN_PAGE"
                    detail = "maps the whole page"
                else:
                    code = "WINDOW_EDGE_INTO_FOREIGN_PAGE"
                    detail = (
                        "declares only %d of %d bytes; the outward rounding of the "
                        "window edge maps the whole page" % (covered, page_size)
                    )
                findings.append(
                    Finding(
                        code=code,
                        severity="error",
                        message=(
                            "window %s (device %s) reaches page %d owned by %s and %s"
                            % (
                                window.name,
                                window.device,
                                page_index,
                                owner,
                                detail,
                            )
                        ),
                        pages=(page_index,),
                        windows=(window.name,),
                        devices=(window.device, owner),
                        owners=(owner,),
                    )
                )
            elif owner == window.device and covered < page_size:
                findings.append(
                    Finding(
                        code="WINDOW_EDGE_ROUNDS_OUT",
                        severity="warning",
                        message=(
                            "window %s declares %d of %d bytes of its own page %d; "
                            "alignment rounds the mapping outward to the whole page"
                            % (window.name, covered, page_size, page_index)
                        ),
                        pages=(page_index,),
                        windows=(window.name,),
                        devices=(window.device,),
                    )
                )

        if foreign_owners:
            findings.append(
                Finding(
                    code="WINDOW_CROSSES_OWNER",
                    severity="error",
                    message=(
                        "window %s spans pages owned by %s"
                        % (window.name, ", ".join(sorted(foreign_owners)))
                    ),
                    pages=tuple(
                        sorted(p for pages in foreign_owners.values() for p in pages)
                    ),
                    windows=(window.name,),
                    devices=(window.device, *sorted(foreign_owners)),
                    owners=tuple(sorted(foreign_owners)),
                )
            )

    return findings


def _page_findings(records: Sequence[PageRecord]) -> List[Finding]:
    findings: List[Finding] = []
    for record in records:
        if record.excess_flags != "-" and record.owner is not None:
            # Only devices whose *own* grant is short are named; a device's
            # write is never excused by another device's permission.
            offenders = [
                permission
                for permission in record.device_permissions
                if permission.is_unauthorised
            ]
            excess_windows = tuple(
                sorted({w for perm in offenders for w in perm.windows})
            )
            excess_devices = tuple(perm.device for perm in offenders)
            findings.append(
                Finding(
                    code="PAGE_FOREIGN_ACCESS",
                    severity="error",
                    message=(
                        "page %d (%s) owned by %s is accessed by non-owning "
                        "device(s) %s without permission; the unpermitted flags "
                        "are %s"
                        % (
                            record.index,
                            record.hash,
                            record.owner,
                            ", ".join(excess_devices) or "-",
                            record.excess_flags,
                        )
                    ),
                    pages=(record.index,),
                    windows=excess_windows,
                    devices=excess_devices,
                    owners=(record.owner,),
                )
            )
            write_offenders = [
                permission
                for permission in offenders
                if WRITE in permission.excess_flags
            ]
            if write_offenders:
                findings.append(
                    Finding(
                        code="PAGE_FOREIGN_WRITE",
                        severity="error",
                        message=(
                            "page %d (%s) is writable by device(s) %s that do not "
                            "own it and hold no read-write grant"
                            % (
                                record.index,
                                record.hash,
                                ", ".join(p.device for p in write_offenders),
                            )
                        ),
                        pages=(record.index,),
                        windows=tuple(
                            sorted({w for p in write_offenders for w in p.windows})
                        ),
                        devices=tuple(p.device for p in write_offenders),
                        owners=(record.owner,),
                    )
                )

        if record.owner is None and record.mapped:
            # Already reported per window; keep one page-level statement.
            findings.append(
                Finding(
                    code="PAGE_UNOWNED",
                    severity="error",
                    message="page %d (%s) is mapped but has no declared owner"
                    % (record.index, record.hash),
                    pages=(record.index,),
                    windows=tuple(sorted(m.window for m in record.active_mappings)),
                )
            )

        if not record.mapped and record.revoked_windows:
            findings.append(
                Finding(
                    code="PAGE_UNMAPPED_AFTER_REVOCATION",
                    severity="warning",
                    message=(
                        "page %d (%s) is no longer mapped after revoking %s"
                        % (record.index, record.hash, ", ".join(record.revoked_windows))
                    ),
                    pages=(record.index,),
                    windows=record.revoked_windows,
                    owners=(record.owner,) if record.owner else (),
                )
            )

        if len(record.active_mappings) > 1:
            findings.append(
                Finding(
                    code="PAGE_MULTI_WINDOW",
                    severity="info",
                    message=(
                        "page %d (%s) is reached through %d windows: %s"
                        % (
                            record.index,
                            record.hash,
                            len(record.active_mappings),
                            ", ".join(m.window for m in record.active_mappings),
                        )
                    ),
                    pages=(record.index,),
                    windows=tuple(m.window for m in record.active_mappings),
                    devices=tuple(sorted({m.device for m in record.active_mappings})),
                    owners=(record.owner,) if record.owner else (),
                )
            )

    return findings


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _dedupe(findings: Sequence[Finding]) -> List[Finding]:
    """Drop byte-identical findings produced from two paths."""
    seen = set()
    result = []
    for finding in findings:
        key = finding.key() + (finding.message,)
        if key in seen:
            continue
        seen.add(key)
        result.append(finding)
    return result


def _normalise_revocations(
    config: PlatformConfig, revocations: Optional[Revocations]
) -> Dict[str, FrozenSet[int]]:
    normalised: Dict[str, FrozenSet[int]] = {}
    if not revocations:
        return normalised
    by_name = {w.name: w for w in config.windows}
    for name, pages in revocations.items():
        if name not in by_name:
            raise IsolationInputError("unknown device window %r" % name)
        if pages is None:
            normalised[name] = frozenset(
                mapped_page_indexes(by_name[name], config.page_size)
            )
        else:
            page_set = frozenset(int(p) for p in pages)
            window_pages = set(
                mapped_page_indexes(by_name[name], config.page_size)
            )
            for page_index in page_set:
                if page_index < 0:
                    raise IsolationInputError(
                        "revocation page indexes must be non-negative"
                    )
                if page_index not in window_pages:
                    raise IsolationInputError(
                        "window %s does not map page %d, so it cannot be revoked "
                        "there" % (name, page_index)
                    )
            normalised[name] = page_set
    return normalised


def check_platform(
    config: PlatformConfig, revocations: Optional[Revocations] = None
) -> CheckReport:
    """Check a platform configuration, optionally with window revocations."""
    if not isinstance(config, PlatformConfig):
        raise IsolationInputError("check_platform expects a PlatformConfig")

    owner_index = _OwnerIndex(config.page_owners, config.page_size)
    normalised = _normalise_revocations(config, revocations)

    window_names = [w.name for w in config.windows]
    findings: List[Finding] = []
    for name in sorted({n for n in window_names if window_names.count(n) > 1}):
        findings.append(
            Finding(
                code="WINDOW_DUPLICATE_NAME",
                severity="error",
                message="device window name %r is declared more than once" % name,
                windows=(name,),
            )
        )

    windows_by_device: Dict[str, List[DeviceWindow]] = {}
    for window in config.windows:
        windows_by_device.setdefault(window.device, []).append(window)

    shares, grants, share_findings = _merge_shares(
        config,
        owner_index,
        {device: tuple(wins) for device, wins in windows_by_device.items()},
        normalised,
    )
    findings.extend(share_findings)

    records, coverage = _derive_pages(config, owner_index, grants, normalised)
    findings.extend(_window_findings(config, owner_index, grants, normalised))
    findings.extend(_page_findings(records))

    ordered = tuple(
        sorted(
            _dedupe(findings),
            key=lambda f: (
                _SEVERITY_RANK.get(f.severity, 99),
                f.code,
                f.pages,
                f.windows,
            ),
        )
    )
    return CheckReport(
        report_version=1,
        page_size=config.page_size,
        pages=records,
        windows=coverage,
        shares=shares,
        findings=ordered,
        revocations=normalised,
    )


def _window_flags(page: PageRecord, window_name: str) -> str:
    for mapping in page.mappings:
        if mapping.window == window_name:
            return mapping.effective_flags
    return "-"


def _device_flags(page: PageRecord, device: str) -> str:
    for candidate, flags in page.device_flags:
        if candidate == device:
            return flags
    return "-"


def revoke_window(
    config: PlatformConfig,
    window_name: str,
    pages: Optional[Iterable[int]] = None,
) -> RevocationResult:
    """Withdraw one window's permission and return a before/after review.

    ``pages=None`` revokes the window on every page it maps.  Passing page
    indexes revokes it only on those pages.  Only the named window loses its
    grant; every other window keeps its access, so the review shows exactly
    which page permissions disappear and which remain.
    """
    if not isinstance(config, PlatformConfig):
        raise IsolationInputError("revoke_window expects a PlatformConfig")
    by_name = {w.name: w for w in config.windows}
    if window_name not in by_name:
        raise IsolationInputError("unknown device window %r" % window_name)

    window = by_name[window_name]
    window_pages = mapped_page_indexes(window, config.page_size)
    if pages is None:
        revoked_pages: Optional[Tuple[int, ...]] = None
        affected = tuple(window_pages)
    else:
        revoked_pages = tuple(sorted({int(p) for p in pages}))
        for page_index in revoked_pages:
            if page_index < 0:
                raise IsolationInputError("revocation page indexes must be non-negative")
            if page_index not in window_pages:
                raise IsolationInputError(
                    "window %s does not map page %d" % (window_name, page_index)
                )
        affected = tuple(p for p in window_pages if p in set(revoked_pages))

    before = check_platform(config)
    after = check_platform(config, {window_name: revoked_pages})

    changes: List[PageChange] = []
    for page_index in affected:
        before_page = before.page(page_index)
        after_page = after.page(page_index)
        lost = flags_of(before_page.effective_flags) - flags_of(after_page.effective_flags)
        gained = flags_of(after_page.effective_flags) - flags_of(before_page.effective_flags)
        revoked_device = window.device
        changes.append(
            PageChange(
                index=page_index,
                hash=before_page.hash,
                owner=before_page.owner,
                before_effective_flags=before_page.effective_flags,
                after_effective_flags=after_page.effective_flags,
                before_allowed_flags=before_page.allowed_flags,
                after_allowed_flags=after_page.allowed_flags,
                lost_flags=format_flags(lost),
                gained_flags=format_flags(gained),
                before_windows=tuple(m.window for m in before_page.mappings),
                after_windows=tuple(m.window for m in after_page.mappings),
                became_unmapped=before_page.mapped and not after_page.mapped,
                revoked_window_before_flags=_window_flags(before_page, window_name),
                revoked_window_after_flags=_window_flags(after_page, window_name),
                revoked_window_lost_flags=format_flags(
                    flags_of(_window_flags(before_page, window_name))
                    - flags_of(_window_flags(after_page, window_name))
                ),
                device_before_flags=_device_flags(before_page, revoked_device),
                device_after_flags=_device_flags(after_page, revoked_device),
                device_lost_flags=format_flags(
                    flags_of(_device_flags(before_page, revoked_device))
                    - flags_of(_device_flags(after_page, revoked_device))
                ),
            )
        )

    before_keys = {f.key() for f in before.findings}
    after_keys = {f.key() for f in after.findings}
    resolved = tuple(f for f in before.findings if f.key() not in after_keys)
    remaining = tuple(f for f in after.findings if f.key() in before_keys)
    introduced = tuple(f for f in after.findings if f.key() not in before_keys)

    return RevocationResult(
        window=window_name,
        revoked_pages=revoked_pages,
        affected_page_indexes=affected,
        page_changes=tuple(changes),
        before=before,
        after=after,
        resolved_findings=resolved,
        remaining_findings=remaining,
        new_findings=introduced,
    )
