"""Resolve ordered mount rules into mount roots and masking directories.

Three rules (all taken from the task statement):

1. **Same-path priority.**  Rules that claim the same virtual path are ordered
   by ``(priority, order)``; the greatest wins.  ``priority`` defaults to the
   input position, so plain input order is the default rule.  Losers at an
   identical path are *superseded* and contribute nothing.
2. **Parent override with explicit propagation.**  When a newer rule mounts
   over the parent of an older rule's target, the older target is buried.  It
   reappears only when the newer rule names it in ``propagates``; there is no
   implicit descendant survival.  A rule applied after the root that contains
   it nests normally and simply becomes a deeper visible root.
3. **Masking with an empty directory.**  An occluder is an empty host
   directory below a mount source.  Every visible root exposes it at the
   matching virtual path as an empty directory.  That empty directory hides
   host content and the upper layer at and below its position, and it masks
   every root at or below that position.  A mask is applied last and always
   wins; it is an explicit administrative occlusion.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from .model import (
    KIND_FILE,
    InputError,
    Mask,
    Mount,
    MountRoot,
    Resolution,
    Scenario,
    ancestors,
    depth,
    is_strictly_under,
    is_under,
    join_path,
    relative_path,
)

STATUS_ACTIVE = "active"
STATUS_PROPAGATED = "propagated"
STATUS_SUPERSEDED = "superseded"
STATUS_COVERED = "covered"
STATUS_MASKED = "masked"

VISIBLE_STATUSES = frozenset({STATUS_ACTIVE, STATUS_PROPAGATED})


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def resolve(scenario: Scenario) -> Resolution:
    """Resolve ``scenario`` into mount roots, masks and an issue list."""
    claims = _claims_by_path(scenario)
    winners = {path: _winner(contenders) for path, contenders in claims.items()}

    cache: Dict[str, Tuple[bool, str, str]] = {}
    for path in sorted(claims, key=lambda item: depth(item)):
        _status(path, claims, winners, cache)

    roots: List[MountRoot] = []
    visible: List[Tuple[str, Mount]] = []
    for path in sorted(claims, key=lambda item: (depth(item), item)):
        chosen = winners[path]
        active, status, reason = cache[path]
        if active:
            visible.append((path, chosen))
        for mount in sorted(claims[path], key=lambda item: item.order):
            if mount is chosen:
                roots.append(
                    _root(path, mount, active, status, reason)
                )
            else:
                roots.append(
                    _root(
                        path,
                        mount,
                        False,
                        STATUS_SUPERSEDED,
                        f"superseded at the same path by the rule applied with "
                        f"priority {chosen.priority} (input position {chosen.order})",
                    )
                )

    masks = _derive_masks(scenario, visible)

    # Apply masks last: a root at or below a mask is hidden.
    masked: List[MountRoot] = []
    for root in roots:
        if root.active and _covering_mask(masks, root.path) is not None:
            mask = _covering_mask(masks, root.path)
            masked.append(
                MountRoot(
                    path=root.path,
                    mount_order=root.mount_order,
                    source=root.source,
                    read_only=root.read_only,
                    active=False,
                    status=STATUS_MASKED,
                    reason=(
                        f"hidden by the empty directory at {mask.path!r} "
                        f"exposed by mount rule {mask.mount_order}"
                    ),
                    priority=root.priority,
                    label=root.label,
                )
            )
        else:
            masked.append(root)
    roots = masked

    roots.sort(key=lambda root: (root.path, root.mount_order))
    issues = tuple(
        {
            "path": root.path,
            "mount_order": root.mount_order,
            "status": root.status,
            "reason": root.reason,
        }
        for root in roots
        if not root.active
    )
    return Resolution(roots=tuple(roots), issues=issues, masks=masks)


# ---------------------------------------------------------------------------
# Visibility
# ---------------------------------------------------------------------------


def _claims_by_path(scenario: Scenario) -> Dict[str, List[Mount]]:
    claims: Dict[str, List[Mount]] = {}
    for mount in scenario.mounts:
        for target in mount.targets:
            claims.setdefault(target, []).append(mount)
    return claims


def _winner(contenders: Sequence[Mount]) -> Mount:
    return max(contenders, key=lambda mount: mount.application_key)


def _status(
    path: str,
    claims: Dict[str, List[Mount]],
    winners: Dict[str, Mount],
    cache: Dict[str, Tuple[bool, str, str]],
) -> Tuple[bool, str, str]:
    """Return ``(active, status, reason)`` for the winner at ``path``."""
    if path in cache:
        return cache[path]
    chosen = winners[path]
    result = _evaluate(path, chosen, claims, winners, cache)
    cache[path] = result
    return result


def _evaluate(
    path: str,
    chosen: Mount,
    claims: Dict[str, List[Mount]],
    winners: Dict[str, Mount],
    cache: Dict[str, Tuple[bool, str, str]],
) -> Tuple[bool, str, str]:
    # Walk up to the nearest visible claimed ancestor.  That ancestor decides
    # whether this rule is buried or nests inside it.
    for ancestor in ancestors(path):
        if ancestor not in claims:
            continue
        ancestor_active, _, _ = _status(ancestor, claims, winners, cache)
        if not ancestor_active:
            continue
        parent = winners[ancestor]
        if parent.application_key > chosen.application_key:
            if path in parent.propagates:
                return (
                    True,
                    STATUS_PROPAGATED,
                    f"explicitly propagated by the newer mount of "
                    f"{parent.source!r} at {ancestor!r}",
                )
            return (
                False,
                STATUS_COVERED,
                f"covered by the newer mount of {parent.source!r} at "
                f"{ancestor!r}; the newer mount does not propagate this target",
            )
        break
    return (
        True,
        STATUS_ACTIVE,
        f"active: the mount of {chosen.source!r} is applied at this path "
        + ("as read-only" if chosen.read_only else "as read-write"),
    )


def _root(
    path: str, mount: Mount, active: bool, status: str, reason: str
) -> MountRoot:
    return MountRoot(
        path=path,
        mount_order=mount.order,
        source=mount.source,
        read_only=mount.read_only,
        active=active,
        status=status,
        reason=reason,
        priority=mount.priority,
        label=mount.label,
    )


# ---------------------------------------------------------------------------
# Masks
# ---------------------------------------------------------------------------


def _derive_masks(
    scenario: Scenario, visible: Sequence[Tuple[str, Mount]]
) -> Tuple[Mask, ...]:
    by_path: Dict[str, Mask] = {}
    for path, mount in visible:
        for occluder in scenario.occluders:
            if not is_strictly_under(occluder, mount.source):
                continue
            mask_path = join_path(path, relative_path(occluder, mount.source))
            if mask_path not in by_path:
                by_path[mask_path] = Mask(
                    path=mask_path,
                    host_path=occluder,
                    mount_order=mount.order,
                )
    return tuple(
        sorted(by_path.values(), key=lambda mask: (depth(mask.path), mask.path))
    )


def _covering_mask(masks: Sequence[Mask], virtual_path: str) -> Optional[Mask]:
    """Shallowest mask at or above ``virtual_path``.

    The shallowest mask is the one the application sees: an empty directory
    hides everything below it, including any deeper mask.
    """
    best: Optional[Mask] = None
    for mask in masks:
        if is_under(virtual_path, mask.path):
            if best is None or depth(mask.path) < depth(best.path):
                best = mask
    return best


def covering_mask(resolution: Resolution, virtual_path: str) -> Optional[Mask]:
    return _covering_mask(resolution.masks, virtual_path)


# ---------------------------------------------------------------------------
# Root queries
# ---------------------------------------------------------------------------


def roots_covering(resolution: Resolution, virtual_path: str) -> List[MountRoot]:
    """Active roots covering ``virtual_path``, deepest and newest first."""
    covering = [
        root
        for root in resolution.roots
        if root.active and is_under(virtual_path, root.path)
    ]
    covering.sort(
        key=lambda root: (depth(root.path), root.priority, root.mount_order),
        reverse=True,
    )
    return covering


def covering_root(scenario: Scenario, virtual_path: str) -> Optional[MountRoot]:
    """Deepest active root covering ``virtual_path`` (newest wins a tie)."""
    covering = roots_covering(resolve(scenario), virtual_path)
    return covering[0] if covering else None


def root_exactly_at(scenario: Scenario, path: str) -> Optional[MountRoot]:
    for root in resolve(scenario).roots:
        if root.active and root.path == path:
            return root
    return None


def ineffective_propagations(scenario: Scenario) -> Tuple[dict, ...]:
    """Propagation entries that do not actually keep anything visible.

    A ``propagates`` entry only matters when the declaring rule is the nearest
    visible root above the named path *and* that rule is newer than the rule it
    would otherwise bury.  Otherwise the entry is a no-op and is worth
    surfacing, because it signals a mistaken belief about the topology.
    """
    claims = _claims_by_path(scenario)
    winners = {path: _winner(contenders) for path, contenders in claims.items()}
    cache: Dict[str, Tuple[bool, str, str]] = {}
    for path in sorted(claims, key=lambda item: depth(item)):
        _status(path, claims, winners, cache)

    results: List[dict] = []
    for mount in scenario.mounts:
        for propagated in mount.propagates:
            if propagated not in claims:
                continue
            owner: Optional[str] = None
            for ancestor in ancestors(propagated):
                if ancestor not in claims:
                    continue
                active, _, _ = _status(ancestor, claims, winners, cache)
                if not active:
                    continue
                owner = ancestor
                break
            declaring_is_owner = owner is not None and winners[owner] is mount
            buries = (
                declaring_is_owner
                and winners[propagated].application_key < mount.application_key
            )
            if not (declaring_is_owner and buries):
                results.append(
                    {
                        "mount_order": mount.order,
                        "propagated": propagated,
                        "nearest_root": owner,
                        "nearest_root_order": (
                            winners[owner].order if owner is not None else None
                        ),
                    }
                )
    return tuple(results)


# ---------------------------------------------------------------------------
# Validation that needs the mount topology
# ---------------------------------------------------------------------------


def validate_topology(scenario: Scenario) -> None:
    """Raise :class:`InputError` for a self-contradictory mount topology."""
    for mount in scenario.mounts:
        kind = scenario.host_kind(mount.source)
        if kind is None:
            raise InputError(
                f"mount rule {mount.order} sources {mount.source!r}, which is "
                "not present in the host tree"
            )
        if kind == KIND_FILE:
            raise InputError(
                f"mount rule {mount.order} sources {mount.source!r}, which is a "
                "file; a mount source must be a directory"
            )
        for target in mount.targets:
            if target == "/":
                raise InputError(f"mount rule {mount.order} targets the root '/'")
        for i, left in enumerate(mount.targets):
            for right in mount.targets[i + 1 :]:
                if is_under(left, right) or is_under(right, left):
                    raise InputError(
                        f"mount rule {mount.order} has overlapping targets "
                        f"{left!r} and {right!r}"
                    )

    for mount in scenario.mounts:
        for propagated in mount.propagates:
            if not any(
                other.order != mount.order
                and any(
                    propagated == target or is_strictly_under(propagated, target)
                    for target in other.targets
                )
                for other in scenario.mounts
            ):
                raise InputError(
                    f"mount rule {mount.order} propagates {propagated!r}, which "
                    "is not the target (or below a target) of another rule"
                )
