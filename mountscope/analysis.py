"""Inspect virtual paths and decide writes.

A virtual path is resolved by taking the deepest active mount root covering it
and looking the remaining relative path up in the root's host source, with the
writable upper layer overlaid on top.  A mask (an empty host directory supplied
as an occluder) hides everything at and below its virtual position.

Two write questions are answered separately, as the task requires:

* **Creating a new file** -- the file does not exist in the effective view, so
  it lands in the temporary upper layer.  This never touches the host tree and
  is allowed at any active, unmasked, read-write-reachable position whose
  parent directory exists.  A read-only mount does not disable this: the upper
  layer exists precisely to accept new files over a read-only source.
* **Rewriting an existing host file** -- the file exists in the host tree and
  the write would land on a host node.  It is allowed only when the mount is
  read-write *and* the host node is not declared read-only.

A file that exists only in the upper layer is rewritten in the upper layer, so
it belongs to the first question.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .model import (
    KIND_DIR,
    KIND_FILE,
    KIND_MISSING,
    LAYER_HOST,
    LAYER_MASK,
    LAYER_NONE,
    LAYER_UPPER,
    MODE_AUTO,
    MODE_CREATE,
    MODE_OVERWRITE,
    MODES,
    WRITES_HOST,
    WRITES_NONE,
    WRITES_UPPER,
    AliasComparison,
    AliasGroup,
    Decision,
    InputError,
    Inspection,
    Mask,
    MountRoot,
    Resolution,
    Scenario,
    ScenarioReport,
    ancestors,
    is_under,
    join_path,
    normalize_path,
    relative_path,
)
from .resolve import covering_mask, covering_root, resolve

# Decision codes -------------------------------------------------------------
CREATE_IN_UPPER = "create_in_upper"
OVERWRITE_UPPER = "overwrite_upper"
OVERWRITE_HOST = "overwrite_host"

DENY_NO_MOUNT = "no_mount"
DENY_MASKED = "masked"
DENY_DIRECTORY = "directory"
DENY_PARENT_NOT_DIRECTORY = "parent_not_directory"
DENY_PARENT_MISSING = "parent_missing"
DENY_READ_ONLY_MOUNT = "read_only_mount"
DENY_HOST_READ_ONLY = "host_read_only"
DENY_NOTHING_TO_OVERWRITE = "nothing_to_overwrite"
DENY_ALREADY_EXISTS = "already_exists"

DEFAULT_MODES = (MODE_AUTO, MODE_CREATE, MODE_OVERWRITE)


# ---------------------------------------------------------------------------
# Effective-object lookup
# ---------------------------------------------------------------------------


def _lookup(
    scenario: Scenario, virtual_path: str, root: MountRoot
) -> Tuple[str, str, str, bool, bool, bool]:
    """Look one virtual path up under ``root``.

    Returns ``(kind, layer, host_path, exists_in_host, exists_in_upper,
    implicit_dir)``.  The upper layer shadows the host layer at the same
    virtual path.
    """
    rel = relative_path(virtual_path, root.path)
    host_path = join_path(root.source, rel)
    upper_kind = scenario.upper_kind(virtual_path)
    host_kind = scenario.host_kind(host_path)

    if upper_kind == KIND_FILE:
        return (KIND_FILE, LAYER_UPPER, host_path, host_kind is not None, True, False)
    if upper_kind == KIND_DIR:
        return (
            KIND_DIR,
            LAYER_UPPER,
            host_path,
            host_kind is not None,
            True,
            host_kind is None,
        )
    if host_kind == KIND_FILE:
        return (KIND_FILE, LAYER_HOST, host_path, True, False, False)
    if host_kind == KIND_DIR:
        explicit = host_path in scenario.tree
        return (KIND_DIR, LAYER_HOST, host_path, True, False, not explicit)
    return (KIND_MISSING, LAYER_NONE, host_path, False, False, False)


def _effective_kind(scenario: Scenario, virtual_path: str, root: MountRoot) -> str:
    return _lookup(scenario, virtual_path, root)[0]


def _parent_problem(
    scenario: Scenario, virtual_path: str, root: MountRoot
) -> Tuple[Optional[str], Optional[str]]:
    """Return ``(kind, culprit)`` for the first broken ancestor of a target.

    ``kind`` is ``"file"`` when an ancestor is a file, ``"missing"`` when an
    ancestor directory does not exist at all, or ``None`` when every ancestor
    up to the mount root is a directory.
    """
    chain: List[str] = []
    for ancestor in ancestors(virtual_path):
        if ancestor == root.path:
            break
        if not is_under(ancestor, root.path):
            break
        chain.append(ancestor)
    for ancestor in reversed(chain):
        kind = _effective_kind(scenario, ancestor, root)
        if kind == KIND_FILE:
            return "file", ancestor
        if kind == KIND_MISSING:
            return "missing", ancestor
    return None, None


# ---------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------


def inspect_path(scenario: Scenario, virtual_path: str) -> Inspection:
    """Report the effective object at ``virtual_path`` and its writability."""
    virtual_path = normalize_path(virtual_path)
    resolution = resolve(scenario)
    root = covering_root(scenario, virtual_path)

    if root is None:
        return Inspection(
            virtual_path=virtual_path,
            found=False,
            kind=KIND_MISSING,
            layer=LAYER_NONE,
            root=None,
            mount_order=None,
            source=None,
            root_read_only=None,
            host_path=virtual_path,
            exists_in_host=False,
            exists_in_upper=False,
            implicit_dir=False,
            masked_by=None,
            host_read_only=False,
            writable=False,
            write_code=DENY_NO_MOUNT,
            write_reason=(
                "no active mount root covers this virtual path; the position "
                "lies outside every declared mount"
            ),
        )

    mask = covering_mask(resolution, virtual_path)
    if mask is not None:
        return _masked_inspection(scenario, virtual_path, root, mask)

    kind, layer, host_path, in_host, in_upper, implicit = _lookup(
        scenario, virtual_path, root
    )
    host_read_only = scenario.host_is_read_only(host_path)
    writable, code, reason = _verdict(
        scenario, virtual_path, root, kind, layer, host_path, host_read_only
    )
    return Inspection(
        virtual_path=virtual_path,
        found=kind != KIND_MISSING,
        kind=kind,
        layer=layer,
        root=root.path,
        mount_order=root.mount_order,
        source=root.source,
        root_read_only=root.read_only,
        host_path=host_path,
        exists_in_host=in_host,
        exists_in_upper=in_upper,
        implicit_dir=implicit,
        masked_by=None,
        host_read_only=host_read_only,
        writable=writable,
        write_code=code,
        write_reason=reason,
    )


def _masked_inspection(
    scenario: Scenario,
    virtual_path: str,
    root: MountRoot,
    mask: Mask,
) -> Inspection:
    at_mask = virtual_path == mask.path
    host_path = join_path(root.source, relative_path(virtual_path, root.path))
    return Inspection(
        virtual_path=virtual_path,
        found=at_mask,
        kind=KIND_DIR if at_mask else KIND_MISSING,
        layer=LAYER_MASK,
        root=root.path,
        mount_order=root.mount_order,
        source=root.source,
        root_read_only=True,
        host_path=host_path,
        exists_in_host=False,
        exists_in_upper=False,
        implicit_dir=at_mask,
        masked_by=mask.path,
        host_read_only=False,
        writable=False,
        write_code=DENY_MASKED,
        write_reason=(
            f"an empty directory is placed at {mask.path!r}; everything at and "
            "below it is hidden and read-only"
        ),
    )


# ---------------------------------------------------------------------------
# Writability
# ---------------------------------------------------------------------------


def _verdict(
    scenario: Scenario,
    virtual_path: str,
    root: MountRoot,
    kind: str,
    layer: str,
    host_path: str,
    host_read_only: bool,
) -> Tuple[bool, str, str]:
    """Return ``(writable, code, reason)`` for an unmasked path."""
    if kind == KIND_DIR or virtual_path == root.path:
        return (
            False,
            DENY_DIRECTORY,
            f"{virtual_path!r} is a directory; writes are judged at file "
            "positions",
        )

    if kind == KIND_MISSING:
        problem, culprit = _parent_problem(scenario, virtual_path, root)
        if problem == "file":
            return (
                False,
                DENY_PARENT_NOT_DIRECTORY,
                f"the ancestor {culprit!r} is a file, so nothing can exist "
                "below it",
            )
        if problem == "missing":
            return (
                False,
                DENY_PARENT_MISSING,
                f"the ancestor directory {culprit!r} does not exist, so a file "
                "cannot be created below it",
            )
        # New files always land in the writable temporary upper layer, which is
        # independent of whether the host content is read-only.  This is one of
        # the two separate questions the task asks.
        return (
            True,
            CREATE_IN_UPPER,
            f"nothing exists at {virtual_path!r}; a new file is created in the "
            "temporary upper layer and no host node is touched"
            + (
                " (the host content is read-only, but the upper layer is "
                "writable)"
                if root.read_only
                else ""
            ),
        )

    if layer == LAYER_UPPER:
        # The file already lives in the upper layer, so replacing it never
        # touches a host node and is governed by the upper layer, not by the
        # read-only state of the host source.
        return (
            True,
            OVERWRITE_UPPER,
            f"the existing file at {virtual_path!r} is replaced in the "
            "temporary upper layer; no host node is modified",
        )

    # Host-backed file.
    if host_read_only:
        return (
            False,
            DENY_HOST_READ_ONLY,
            f"the host node {host_path!r} is declared not writable, so it "
            "cannot be rewritten through any mount",
        )
    if root.read_only:
        return (
            False,
            DENY_READ_ONLY_MOUNT,
            f"the mount of {root.source!r} at {root.path!r} is read-only, so "
            f"the host file {host_path!r} cannot be rewritten through it; a "
            "new file in the upper layer would still be possible",
        )
    return (
        True,
        OVERWRITE_HOST,
        f"the host file {host_path!r} may be rewritten in place through the "
        f"read-write mount of {root.source!r} at {root.path!r}",
    )


# ---------------------------------------------------------------------------
# Write decisions
# ---------------------------------------------------------------------------


def decide_write(
    scenario: Scenario, virtual_path: str, mode: str = MODE_AUTO
) -> Decision:
    """Decide a write request at ``virtual_path``.

    ``mode`` is ``"auto"`` (infer from the current object), ``"create"`` (a new
    file is requested, so the path must be unused) or ``"overwrite"`` (an
    existing file is replaced).
    """
    if mode not in MODES:
        raise InputError(f"mode must be one of {MODES}, got {mode!r}")
    inspection = inspect_path(scenario, virtual_path)

    if inspection.masked_by is not None:
        return _make_decision(
            inspection,
            mode,
            allowed=False,
            code=DENY_MASKED,
            reason=inspection.write_reason,
            writes_to=WRITES_NONE,
        )
    if inspection.root is None:
        return _make_decision(
            inspection,
            mode,
            allowed=False,
            code=DENY_NO_MOUNT,
            reason=inspection.write_reason,
            writes_to=WRITES_NONE,
        )
    if inspection.kind == KIND_DIR:
        return _make_decision(
            inspection,
            mode,
            allowed=False,
            code=DENY_DIRECTORY,
            reason=inspection.write_reason,
            writes_to=WRITES_NONE,
        )

    exists = inspection.kind == KIND_FILE
    if mode == MODE_CREATE and exists:
        return _make_decision(
            inspection,
            mode,
            allowed=False,
            code=DENY_ALREADY_EXISTS,
            reason=(
                f"an object already exists at {inspection.virtual_path!r}; "
                "create requires an unused path"
            ),
            writes_to=WRITES_NONE,
        )
    if mode == MODE_OVERWRITE and not exists:
        return _make_decision(
            inspection,
            mode,
            allowed=False,
            code=DENY_NOTHING_TO_OVERWRITE,
            reason=(
                f"nothing exists at {inspection.virtual_path!r}; overwrite "
                "requires an existing file"
            ),
            writes_to=WRITES_NONE,
        )

    if inspection.write_code in (DENY_PARENT_NOT_DIRECTORY, DENY_PARENT_MISSING):
        return _make_decision(
            inspection,
            mode,
            allowed=False,
            code=inspection.write_code,
            reason=inspection.write_reason,
            writes_to=WRITES_NONE,
        )

    if inspection.writable:
        if inspection.kind == KIND_MISSING:
            code, writes_to = CREATE_IN_UPPER, WRITES_UPPER
            reason = (
                f"nothing exists at {inspection.virtual_path!r}; a new file is "
                "created in the temporary upper layer"
            )
        elif inspection.layer == LAYER_UPPER:
            code, writes_to = OVERWRITE_UPPER, WRITES_UPPER
            reason = (
                f"the existing file at {inspection.virtual_path!r} is replaced "
                "in the temporary upper layer"
            )
        else:
            code, writes_to = OVERWRITE_HOST, WRITES_HOST
            reason = (
                f"the host file {inspection.host_path!r} is rewritten in place"
            )
        return _make_decision(
            inspection,
            mode,
            allowed=True,
            code=code,
            reason=reason,
            writes_to=writes_to,
        )

    return _make_decision(
        inspection,
        mode,
        allowed=False,
        code=inspection.write_code,
        reason=inspection.write_reason,
        writes_to=WRITES_NONE,
    )


def _make_decision(
    inspection: Inspection,
    mode: str,
    *,
    allowed: bool,
    code: str,
    reason: str,
    writes_to: str,
) -> Decision:
    if writes_to == WRITES_UPPER:
        target = f"upper:{inspection.virtual_path}"
    elif writes_to == WRITES_HOST:
        target = f"host:{inspection.host_path}"
    else:
        target = ""
    return Decision(
        virtual_path=inspection.virtual_path,
        mode=mode,
        allowed=allowed,
        code=code,
        reason=reason,
        kind=inspection.kind,
        layer=inspection.layer,
        host_path=inspection.host_path,
        target=target,
        writes_to=writes_to,
        root=inspection.root,
        mount_order=inspection.mount_order,
    )


def decide_modes(
    scenario: Scenario,
    virtual_path: str,
    modes: Sequence[str] = DEFAULT_MODES,
) -> Tuple[Decision, ...]:
    return tuple(decide_write(scenario, virtual_path, mode) for mode in modes)


# ---------------------------------------------------------------------------
# Aliases
# ---------------------------------------------------------------------------


def alias_groups(
    scenario: Scenario, virtual_paths: Iterable[str]
) -> Tuple[AliasGroup, ...]:
    """Group ``virtual_paths`` by the host object they reach.

    Two positions are aliases when they resolve to the same host path.  An
    upper-only, masked or missing position has no host object and is left out.
    """
    groups: Dict[str, List[str]] = {}
    order: List[str] = []
    for path in virtual_paths:
        inspection = inspect_path(scenario, path)
        key = inspection.alias_key()
        if key is None:
            continue
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(inspection.virtual_path)
    result = []
    for key in order:
        members = groups[key]
        if len(members) < 2:
            continue
        result.append(AliasGroup(host_path=key, virtual_paths=tuple(members)))
    return tuple(result)


def compare_paths(
    scenario: Scenario,
    left: str,
    right: str,
    modes: Sequence[str] = DEFAULT_MODES,
) -> AliasComparison:
    """Compare the effective object and write verdicts of two virtual paths."""
    left_inspection = inspect_path(scenario, left)
    right_inspection = inspect_path(scenario, right)
    left_decisions = decide_modes(scenario, left, modes)
    right_decisions = decide_modes(scenario, right, modes)

    left_key = left_inspection.alias_key()
    same_host_object = (
        left_key is not None and left_key == right_inspection.alias_key()
    )

    differences: List[str] = []
    for field_name in (
        "found",
        "kind",
        "layer",
        "root",
        "source",
        "root_read_only",
        "host_path",
        "masked_by",
        "writable",
        "write_code",
    ):
        if getattr(left_inspection, field_name) != getattr(
            right_inspection, field_name
        ):
            differences.append(field_name)

    return AliasComparison(
        left=left_inspection.virtual_path,
        right=right_inspection.virtual_path,
        same_host_object=same_host_object,
        same_effective_object=left_inspection.signature()
        == right_inspection.signature(),
        same_writable=left_inspection.writable == right_inspection.writable,
        differences=tuple(differences),
        left_inspection=left_inspection,
        right_inspection=right_inspection,
        left_decisions=left_decisions,
        right_decisions=right_decisions,
    )


# ---------------------------------------------------------------------------
# Whole-scenario analysis
# ---------------------------------------------------------------------------


def analyse(
    scenario: Scenario,
    *,
    modes: Sequence[str] = DEFAULT_MODES,
) -> ScenarioReport:
    """Compute inspections, decisions, alias groups and comparisons."""
    resolution = resolve(scenario)
    targets = tuple(inspect_path(scenario, path) for path in scenario.targets)
    decisions = {
        path: tuple(decide_write(scenario, path, mode) for mode in modes)
        for path in scenario.targets
    }
    groups = alias_groups(scenario, scenario.targets)

    if scenario.comparators:
        pairs = list(scenario.comparators)
    else:
        paths = list(scenario.targets)
        pairs = [
            (paths[i], paths[j])
            for i in range(len(paths))
            for j in range(i + 1, len(paths))
        ]
    comparisons = tuple(
        compare_paths(scenario, left, right, modes) for left, right in pairs
    )

    return ScenarioReport(
        scenario=scenario,
        resolution=resolution,
        targets=targets,
        decisions=decisions,
        aliases=groups,
        comparisons=comparisons,
        warnings=_warnings(scenario, resolution),
    )


def _warnings(scenario: Scenario, resolution: Resolution) -> Tuple[str, ...]:
    from .resolve import ineffective_propagations

    warnings: List[str] = []
    for issue in resolution.issues:
        warnings.append(
            f"mount rule {issue['mount_order']} at {issue['path']!r} is "
            f"{issue['status']}: {issue['reason']}"
        )
    for mask in resolution.masks:
        if not any(is_under(mask.path, root.path) for root in resolution.roots):
            warnings.append(
                f"occluder position {mask.path!r} does not lie inside any mount"
            )
    for entry in ineffective_propagations(scenario):
        warnings.append(
            f"mount rule {entry['mount_order']} propagates "
            f"{entry['propagated']!r}, but that rule does not own the nearest "
            "root above it, so the propagation has no effect"
        )
    return tuple(warnings)
