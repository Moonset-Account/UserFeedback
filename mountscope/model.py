"""Immutable value objects and pure path helpers for :mod:`mountscope`.

Nothing here touches the filesystem: paths are plain strings that are
normalised and compared lexically, so results are deterministic and the module
is safe to use on data produced elsewhere.

Two kinds of path appear throughout:

* **host path** -- a position in the host path tree supplied as input;
* **virtual path** -- a position the application sees after the ordered mount
  rules have been applied.

A mount rule maps a host directory (its ``source``) onto one or more virtual
paths (its ``targets``).  The writable temporary upper layer is addressed by
virtual path, because that is how the application addresses files.

Write model
-----------

Two questions are answered separately, mirroring a union mount with copy-up:

* **Creating a new file** -- the file does not exist in the effective view, so
  it lands in the temporary upper layer.  This never touches the host tree, so
  it needs no host permission: it is allowed at any active, unmasked position
  whose parent directory exists, regardless of whether the host content is
  read-only.
* **Rewriting an existing host file** -- the file exists in the host tree and
  the write would land on a host node.  It is allowed only when the mount is
  read-write *and* the host node is not declared read-only.

A file that exists only in the upper layer is rewritten in the upper layer, so
it belongs to the first question.  The upper layer is what makes a read-only
sample usably writable at a scratch position.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

# Object kinds
KIND_DIR = "dir"
KIND_FILE = "file"
KIND_MISSING = "missing"
KIND_NAMES = frozenset({KIND_DIR, KIND_FILE})

# Layers -- where the effective object comes from
LAYER_HOST = "host"
LAYER_UPPER = "upper"
LAYER_MASK = "mask"
LAYER_NONE = "none"

# Where an allowed write physically lands
WRITES_HOST = "host"
WRITES_UPPER = "upper"
WRITES_NONE = "none"

# Write modes
MODE_AUTO = "auto"
MODE_CREATE = "create"
MODE_OVERWRITE = "overwrite"
MODES = (MODE_AUTO, MODE_CREATE, MODE_OVERWRITE)


class InputError(ValueError):
    """Raised when the scenario data violates the documented contract.

    Policy outcomes -- a superseded mount, a covered child mount, a masked
    position, a refused write -- are *not* errors; they are reported as data.
    Only structurally impossible or self-contradictory scenarios raise.
    """


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def normalize_path(raw: object, *, allow_root: bool = True) -> str:
    """Return the canonical absolute POSIX form of ``raw``.

    Accepted form: ``/segment/segment`` with no empty, ``.`` or ``..``
    segments, no trailing slash, no backslash and no NUL.  The root is ``/``.
    """
    if not isinstance(raw, str):
        raise InputError(f"path must be a string, got {type(raw).__name__}")
    if not raw.startswith("/"):
        raise InputError(f"path must be absolute: {raw!r}")
    if "\x00" in raw:
        raise InputError(f"path must not contain NUL: {raw!r}")
    if "\\" in raw or "//" in raw:
        raise InputError(f"path must be a normalised POSIX path: {raw!r}")
    if raw == "/":
        if not allow_root:
            raise InputError("the root path '/' is not accepted here")
        return "/"
    if raw.endswith("/"):
        raise InputError(f"path must not carry a trailing slash: {raw!r}")
    for part in raw[1:].split("/"):
        if part in ("", ".", ".."):
            raise InputError(f"path must not contain {part!r} segments: {raw!r}")
    return raw


def is_under(path: str, prefix: str) -> bool:
    """True when ``path`` equals ``prefix`` or lives below it."""
    if prefix == "/":
        return True
    return path == prefix or path.startswith(prefix + "/")


def is_strictly_under(path: str, prefix: str) -> bool:
    return path != prefix and is_under(path, prefix)


def relative_path(path: str, base: str) -> str:
    """Return ``path`` expressed relative to ``base`` (``""`` when equal)."""
    if path == base:
        return ""
    if base == "/":
        return path[1:]
    return path[len(base) + 1 :]


def join_path(base: str, rel: str) -> str:
    if not rel:
        return base
    if base == "/":
        return "/" + rel
    return base + "/" + rel


def depth(path: str) -> int:
    return 0 if path == "/" else path.count("/")


def parent_path(path: str) -> Optional[str]:
    if path == "/":
        return None
    if path.count("/") == 1:
        return "/"
    return path[: path.rfind("/")]


def ancestors(path: str) -> Tuple[str, ...]:
    """All strict ancestors of ``path``, nearest first, ending with ``/``."""
    if path == "/":
        return ()
    parts = path[1:].split("/")
    result = []
    for index in range(len(parts) - 1, 0, -1):
        result.append("/" + "/".join(parts[:index]))
    result.append("/")
    return tuple(result)


def overlaps(left: str, right: str) -> bool:
    return is_under(left, right) or is_under(right, left)


# ---------------------------------------------------------------------------
# Input records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One node of the host path tree."""

    path: str
    kind: str


@dataclass(frozen=True)
class Mount:
    """One ordered mount rule.

    ``order`` is the position in the input sequence.  ``priority`` is the
    input-specified precedence: a rule with a greater ``(priority, order)`` is
    applied later and therefore wins.  ``priority`` defaults to ``order`` at
    parse time, so plain input order is the default rule.

    ``targets`` are the virtual paths at which ``source`` becomes a namespace
    root.  ``propagates`` names buried targets of other rules that stay visible
    when this rule is applied over their parent -- the only way a child mount
    survives a later remount of its parent.

    ``read_only`` describes the *host content* exposed through the mount: when
    true, an existing host file cannot be rewritten.  It does not disable the
    temporary upper layer, which exists precisely to accept new files without
    touching the read-only source.  The two write questions are therefore
    judged independently:

    * a new file (or an upper-layer replacement) needs a writable upper layer,
      which every mount provides;
    * a host-file rewrite needs a read-write mount *and* a host node that is
      not declared read-only.
    """

    order: int
    source: str
    targets: Tuple[str, ...]
    priority: int
    read_only: bool = True
    propagates: Tuple[str, ...] = ()
    label: str = ""

    @property
    def application_key(self) -> Tuple[int, int]:
        return (self.priority, self.order)


@dataclass(frozen=True)
class UpperFile:
    """A file present in the writable temporary upper layer (a virtual path)."""

    path: str
    content: str = ""


@dataclass(frozen=True)
class Scenario:
    """A fully validated, immutable scenario.

    Build one with :func:`mountscope.parser.parse_scenario` or
    :func:`mountscope.load_scenario`.
    """

    targets: Tuple[str, ...]
    mounts: Tuple[Mount, ...]
    tree: Dict[str, Entry] = field(default_factory=dict)
    hosts_ro: Tuple[str, ...] = ()
    occluders: Tuple[str, ...] = ()
    upper: Dict[str, UpperFile] = field(default_factory=dict)
    comparators: Tuple[Tuple[str, str], ...] = ()
    label: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "tree", dict(self.tree))
        object.__setattr__(self, "upper", dict(self.upper))

    # Host views ------------------------------------------------------------
    def host_kind(self, host_path: str) -> Optional[str]:
        """Kind at a host path, including directories implied by descendants."""
        entry = self.tree.get(host_path)
        if entry is not None:
            return entry.kind
        if any(is_under(other, host_path) for other in self.tree):
            return KIND_DIR
        return None

    def host_is_read_only(self, host_path: str) -> bool:
        """True when the node itself, or an ancestor, is a non-writable node."""
        return any(is_under(host_path, node) for node in self.hosts_ro)

    # Upper views -----------------------------------------------------------
    def upper_kind(self, virtual_path: str) -> Optional[str]:
        """Kind at a virtual path as seen through the upper layer only."""
        if virtual_path in self.upper:
            return KIND_FILE
        if any(is_under(other, virtual_path) for other in self.upper):
            return KIND_DIR
        return None

    def mount_by_order(self, order: int) -> Mount:
        for mount in self.mounts:
            if mount.order == order:
                return mount
        raise KeyError(order)


# ---------------------------------------------------------------------------
# Output records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MountRoot:
    """A resolved mount root -- one per ``(mount, target)`` pair."""

    path: str
    mount_order: int
    source: str
    read_only: bool
    active: bool
    status: str
    reason: str
    priority: int = 0
    label: str = ""

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "mount_order": self.mount_order,
            "source": self.source,
            "read_only": self.read_only,
            "active": self.active,
            "status": self.status,
            "reason": self.reason,
            "priority": self.priority,
            "label": self.label,
        }


@dataclass(frozen=True)
class Mask:
    """An empty host directory exposed at a virtual path to hide content.

    Masks are derived from ``occluders``: an empty host directory below a mount
    source appears at the matching virtual path under every target of that
    mount.  At and below a mask the empty directory is all that exists: host
    content, the upper layer and any mount root at or below that position are
    hidden.  The mask always wins; it is an explicit administrative occlusion.
    """

    path: str
    host_path: str
    mount_order: int

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "host_path": self.host_path,
            "mount_order": self.mount_order,
        }


@dataclass(frozen=True)
class Inspection:
    """The effective object seen at one virtual path, plus writability."""

    virtual_path: str
    found: bool
    kind: str
    layer: str
    root: Optional[str]
    mount_order: Optional[int]
    source: Optional[str]
    root_read_only: Optional[bool]
    host_path: str
    exists_in_host: bool
    exists_in_upper: bool
    implicit_dir: bool
    masked_by: Optional[str]
    host_read_only: bool
    writable: bool
    write_code: str
    write_reason: str

    def to_dict(self) -> dict:
        return {
            "virtual_path": self.virtual_path,
            "found": self.found,
            "kind": self.kind,
            "layer": self.layer,
            "root": self.root,
            "mount_order": self.mount_order,
            "source": self.source,
            "root_read_only": self.root_read_only,
            "host_path": self.host_path,
            "exists_in_host": self.exists_in_host,
            "exists_in_upper": self.exists_in_upper,
            "implicit_dir": self.implicit_dir,
            "masked_by": self.masked_by,
            "host_read_only": self.host_read_only,
            "writable": self.writable,
            "write_code": self.write_code,
            "write_reason": self.write_reason,
        }

    def signature(self) -> tuple:
        """Fields that identify the effective object, ignoring writability."""
        return (self.found, self.kind, self.layer, self.host_path)

    def alias_key(self) -> Optional[str]:
        """Host object this position reaches, if any.

        Two positions with the same alias key reach the same host object, even
        when an upper file shadows it at one of them.  Masked, upper-only and
        missing positions have no host object and return ``None``.
        """
        if not self.found or self.masked_by is not None:
            return None
        if not self.exists_in_host:
            return None
        return self.host_path


@dataclass(frozen=True)
class Decision:
    """The verdict for one write request at one virtual path."""

    virtual_path: str
    mode: str
    allowed: bool
    code: str
    reason: str
    kind: str
    layer: str
    host_path: str
    target: str
    writes_to: str
    root: Optional[str]
    mount_order: Optional[int]

    @property
    def changes_host(self) -> bool:
        return self.allowed and self.writes_to == WRITES_HOST

    def to_dict(self) -> dict:
        return {
            "virtual_path": self.virtual_path,
            "mode": self.mode,
            "allowed": self.allowed,
            "code": self.code,
            "reason": self.reason,
            "kind": self.kind,
            "layer": self.layer,
            "host_path": self.host_path,
            "target": self.target,
            "writes_to": self.writes_to,
            "changes_host": self.changes_host,
            "root": self.root,
            "mount_order": self.mount_order,
        }


@dataclass(frozen=True)
class Resolution:
    """Outcome of mount resolution for a scenario."""

    roots: Tuple[MountRoot, ...]
    issues: Tuple[dict, ...]
    masks: Tuple[Mask, ...] = ()

    def active_roots(self) -> Tuple[MountRoot, ...]:
        return tuple(root for root in self.roots if root.active)

    def to_dict(self) -> dict:
        return {
            "roots": [root.to_dict() for root in self.roots],
            "issues": [dict(issue) for issue in self.issues],
            "masks": [mask.to_dict() for mask in self.masks],
        }


@dataclass(frozen=True)
class AliasGroup:
    """Virtual paths among the inspected set that reach one host object."""

    host_path: str
    virtual_paths: Tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "host_path": self.host_path,
            "virtual_paths": list(self.virtual_paths),
        }


@dataclass(frozen=True)
class AliasComparison:
    """Side-by-side inspection and permission check of two virtual paths."""

    left: str
    right: str
    same_host_object: bool
    same_effective_object: bool
    same_writable: bool
    differences: Tuple[str, ...]
    left_inspection: Inspection
    right_inspection: Inspection
    left_decisions: Tuple[Decision, ...]
    right_decisions: Tuple[Decision, ...]

    def to_dict(self) -> dict:
        return {
            "left": self.left,
            "right": self.right,
            "same_host_object": self.same_host_object,
            "same_effective_object": self.same_effective_object,
            "same_writable": self.same_writable,
            "differences": list(self.differences),
            "left_inspection": self.left_inspection.to_dict(),
            "right_inspection": self.right_inspection.to_dict(),
            "left_decisions": [d.to_dict() for d in self.left_decisions],
            "right_decisions": [d.to_dict() for d in self.right_decisions],
        }


@dataclass(frozen=True)
class ScenarioReport:
    """Everything computed for one scenario."""

    scenario: Scenario
    resolution: Resolution
    targets: Tuple[Inspection, ...]
    decisions: Dict[str, Tuple[Decision, ...]]
    aliases: Tuple[AliasGroup, ...]
    comparisons: Tuple[AliasComparison, ...]
    warnings: Tuple[str, ...] = ()

    def inspection(self, virtual_path: str) -> Inspection:
        for item in self.targets:
            if item.virtual_path == virtual_path:
                return item
        raise KeyError(virtual_path)

    def to_dict(self) -> dict:
        return {
            "label": self.scenario.label,
            "targets": [item.to_dict() for item in self.targets],
            "decisions": {
                path: [d.to_dict() for d in decisions]
                for path, decisions in self.decisions.items()
            },
            "mounts": self.resolution.to_dict(),
            "aliases": [group.to_dict() for group in self.aliases],
            "comparisons": [item.to_dict() for item in self.comparisons],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class TargetDelta:
    """What changed at one virtual path between two scenarios."""

    virtual_path: str
    before: Optional[Inspection]
    after: Optional[Inspection]
    changed: Tuple[str, ...]
    before_decisions: Tuple[Decision, ...]
    after_decisions: Tuple[Decision, ...]

    def to_dict(self) -> dict:
        return {
            "virtual_path": self.virtual_path,
            "before": self.before.to_dict() if self.before else None,
            "after": self.after.to_dict() if self.after else None,
            "changed": list(self.changed),
            "before_decisions": [d.to_dict() for d in self.before_decisions],
            "after_decisions": [d.to_dict() for d in self.after_decisions],
        }


@dataclass(frozen=True)
class ChangeReport:
    """Before/after comparison of two scenarios."""

    before: ScenarioReport
    after: ScenarioReport
    deltas: Tuple[TargetDelta, ...]
    alias_changes: Tuple[dict, ...]

    def changed_paths(self) -> Tuple[str, ...]:
        return tuple(delta.virtual_path for delta in self.deltas if delta.changed)

    def to_dict(self) -> dict:
        return {
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "deltas": [delta.to_dict() for delta in self.deltas],
            "alias_changes": [dict(change) for change in self.alias_changes],
            "changed_paths": list(self.changed_paths()),
        }
