"""Validate a scenario mapping into an immutable :class:`~mountscope.model.Scenario`.

The parser is strict: a structurally invalid input raises
:class:`~mountscope.model.InputError` rather than falling back to a guess.
Everything that is a *policy* outcome -- a superseded mount, a covered child
mount, a masked position, a refused write -- is valid input and is reported as
data by the analysis layer.

Accepted input mapping::

    {
      "targets":     ["/work/a", "/work/b"],          # virtual positions
      "hosts":       [{"path": "/srv/sample", "kind": "dir"}, ...],
      "mounts":      [{"source": "/srv/sample",
                       "targets": ["/work/a"],
                       "read_only": True,
                       "priority": 0,               # optional, defaults to order
                       "propagates": []}, ...],     # ordered
      "hosts_ro":    ["/srv/sample/notes.txt"],       # non-writable host nodes
      "occluders":   ["/srv/sample/private"],         # empty host dirs for masking
      "upper":       [{"path": "/work/a/new.txt", "content": ""}],
      "comparators": [["/work/a", "/work/b"]],        # pairs to compare
      "label":       "optional description"
    }

The host tree may use the alternative spellings ``tree`` (for ``hosts``) and
``hosts_ro``/``readonly`` for not-writable nodes; see :data:`_ALLOWED_SCENARIO_KEYS`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import (
    KIND_DIR,
    KIND_FILE,
    KIND_NAMES,
    Entry,
    InputError,
    Mount,
    Scenario,
    UpperFile,
    ancestors,
    is_strictly_under,
    is_under,
    join_path,
    normalize_path,
    relative_path,
)


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------


def _mapping(raw: Any, what: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise InputError(f"{what} must be a mapping, got {type(raw).__name__}")
    return raw


def _sequence(raw: Any, what: str) -> Sequence[Any]:
    if raw is None:
        return ()
    if isinstance(raw, (str, bytes, dict)) or not isinstance(raw, (list, tuple)):
        raise InputError(f"{what} must be a list")
    return raw


def _reject_unknown(raw: Dict[str, Any], allowed: frozenset, what: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise InputError(f"{what} has unknown keys: {', '.join(unknown)}")


def _path(raw: Any, what: str, *, allow_root: bool = True) -> str:
    try:
        return normalize_path(raw, allow_root=allow_root)
    except InputError as exc:
        raise InputError(f"{what}: {exc}") from None


def _path_list(raw: Any, what: str, *, allow_root: bool = True) -> Tuple[str, ...]:
    result: List[str] = []
    seen = set()
    for index, value in enumerate(_sequence(raw, what)):
        path = _path(value, f"{what}[{index}]", allow_root=allow_root)
        if path in seen:
            raise InputError(f"{what} contains duplicate path {path!r}")
        seen.add(path)
        result.append(path)
    return tuple(result)


def _integer(raw: Any, what: str) -> int:
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise InputError(f"{what} must be an integer")
    return raw


# ---------------------------------------------------------------------------
# Host tree
# ---------------------------------------------------------------------------


def _parse_tree(raw: Any) -> Dict[str, Entry]:
    tree: Dict[str, Entry] = {}
    for index, item in enumerate(_sequence(raw, "hosts")):
        item = _mapping(item, f"hosts[{index}]")
        _reject_unknown(item, frozenset({"path", "kind"}), f"hosts[{index}]")
        if "path" not in item:
            raise InputError(f"hosts[{index}] is missing 'path'")
        path = _path(item["path"], f"hosts[{index}].path")
        kind = item.get("kind")
        if kind not in KIND_NAMES:
            raise InputError(
                f"hosts[{index}].kind must be 'dir' or 'file', got {kind!r}"
            )
        if path in tree:
            raise InputError(f"duplicate host path {path!r}")
        tree[path] = Entry(path=path, kind=kind)

    for path, entry in tree.items():
        if entry.kind != KIND_FILE:
            continue
        for other_path in tree:
            if is_strictly_under(other_path, path):
                raise InputError(f"host file {path!r} cannot contain {other_path!r}")
    return tree


def _tree_kind(tree: Dict[str, Entry], path: str) -> Optional[str]:
    entry = tree.get(path)
    if entry is not None:
        return entry.kind
    if any(is_under(other, path) for other in tree):
        return KIND_DIR
    return None


# ---------------------------------------------------------------------------
# Mounts
# ---------------------------------------------------------------------------


def _parse_mounts(raw: Any) -> Tuple[Mount, ...]:
    mounts: List[Mount] = []
    declared: Dict[str, List[int]] = {}

    for order, item in enumerate(_sequence(raw, "mounts")):
        item = _mapping(item, f"mounts[{order}]")
        _reject_unknown(
            item,
            frozenset(
                {"source", "targets", "read_only", "priority", "propagates", "label"}
            ),
            f"mounts[{order}]",
        )
        if "targets" not in item:
            raise InputError(f"mounts[{order}] is missing 'targets'")
        targets = _path_list(item["targets"], f"mounts[{order}].targets")
        if not targets:
            raise InputError(f"mounts[{order}].targets must name at least one path")
        for target in targets:
            if target == "/":
                raise InputError(f"mounts[{order}] may not mount over the root '/'")
            declared.setdefault(target, []).append(order)
        for i, left in enumerate(targets):
            for right in targets[i + 1 :]:
                if is_under(left, right) or is_under(right, left):
                    raise InputError(
                        f"mounts[{order}] has overlapping targets {left!r} and "
                        f"{right!r}"
                    )

        if "source" not in item:
            raise InputError(f"mounts[{order}] is missing 'source'")
        source = _path(item["source"], f"mounts[{order}].source")

        read_only = item.get("read_only", True)
        if not isinstance(read_only, bool):
            raise InputError(f"mounts[{order}].read_only must be a boolean")

        priority = order
        if "priority" in item:
            priority = _integer(item["priority"], f"mounts[{order}].priority")

        propagates = _path_list(item.get("propagates"), f"mounts[{order}].propagates")
        for propagated in propagates:
            if propagated in targets:
                raise InputError(
                    f"mounts[{order}] cannot propagate its own target {propagated!r}"
                )
            if not any(is_strictly_under(propagated, target) for target in targets):
                raise InputError(
                    f"mounts[{order}].propagates names {propagated!r}, which is "
                    "not below any of this mount's targets"
                )

        label = item.get("label", "")
        if not isinstance(label, str):
            raise InputError(f"mounts[{order}].label must be a string")

        mounts.append(
            Mount(
                order=order,
                source=source,
                targets=targets,
                priority=priority,
                read_only=read_only,
                propagates=propagates,
                label=label,
            )
        )

    for mount in mounts:
        for propagated in mount.propagates:
            if not any(owner != mount.order for owner in declared.get(propagated, ())):
                raise InputError(
                    f"mounts[{mount.order}].propagates names {propagated!r}, "
                    "which is not the target of another mount"
                )
    return tuple(mounts)


# ---------------------------------------------------------------------------
# Scenario
# ---------------------------------------------------------------------------


_ALLOWED_SCENARIO_KEYS = frozenset(
    {
        "targets",
        "hosts",
        "tree",
        "mounts",
        "hosts_ro",
        "readonly",
        "occluders",
        "upper",
        "comparators",
        "label",
    }
)


def parse_scenario(raw: Any) -> Scenario:
    """Validate ``raw`` and return an immutable :class:`Scenario`.

    Raises :class:`InputError` on any structural violation.  The mount
    topology (sources exist, propagation points at real targets) is validated
    here as well.
    """
    raw = _mapping(raw, "scenario")
    _reject_unknown(raw, _ALLOWED_SCENARIO_KEYS, "scenario")

    if "targets" not in raw:
        raise InputError("scenario is missing 'targets'")
    targets = _path_list(raw["targets"], "targets")
    if not targets:
        raise InputError("targets must name at least one virtual path")

    if "hosts" in raw and "tree" in raw:
        raise InputError("scenario must use either 'hosts' or 'tree', not both")
    tree = _parse_tree(raw.get("hosts", raw.get("tree", ())))

    if "hosts_ro" in raw and "readonly" in raw:
        raise InputError("scenario must use either 'hosts_ro' or 'readonly'")
    mounts = _parse_mounts(raw.get("mounts", ()))
    if not mounts:
        raise InputError("scenario must declare at least one mount")

    for mount in mounts:
        kind = _tree_kind(tree, mount.source)
        if kind is None:
            raise InputError(
                f"mounts[{mount.order}] sources {mount.source!r}, which is not "
                "present in the host tree"
            )
        if kind != KIND_DIR:
            raise InputError(
                f"mounts[{mount.order}] sources {mount.source!r}, which is a "
                "file; a mount source must be a directory"
            )

    hosts_ro = _path_list(
        raw.get("hosts_ro", raw.get("readonly")), "hosts_ro"
    )
    for path in hosts_ro:
        if _tree_kind(tree, path) is None:
            raise InputError(
                f"hosts_ro path {path!r} is not present in the host tree"
            )

    occluders = _path_list(raw.get("occluders"), "occluders")
    for path in occluders:
        entry = tree.get(path)
        if entry is None:
            raise InputError(
                f"occluder {path!r} is not an explicit node of the host tree"
            )
        if entry.kind != KIND_DIR:
            raise InputError(f"occluder {path!r} must be a host directory")
        if any(is_strictly_under(other, path) for other in tree):
            raise InputError(
                f"occluder {path!r} must be an empty directory but has host "
                "descendants"
            )
        if not any(is_strictly_under(path, mount.source) for mount in mounts):
            raise InputError(
                f"occluder {path!r} is not below any mount source, so it can "
                "never be exposed at a virtual position"
            )

    upper: Dict[str, UpperFile] = {}
    for index, item in enumerate(_sequence(raw.get("upper"), "upper")):
        item = _mapping(item, f"upper[{index}]")
        _reject_unknown(item, frozenset({"path", "content"}), f"upper[{index}]")
        if "path" not in item:
            raise InputError(f"upper[{index}] is missing 'path'")
        path = _path(item["path"], f"upper[{index}].path", allow_root=False)
        content = item.get("content", "")
        if not isinstance(content, str):
            raise InputError(f"upper[{index}].content must be a string")
        if path in upper:
            raise InputError(f"duplicate upper path {path!r}")
        for other in upper:
            if is_strictly_under(path, other) or is_strictly_under(other, path):
                raise InputError(
                    f"upper entries {path!r} and {other!r} conflict (one would "
                    "have to be both a file and a directory)"
                )
        upper[path] = UpperFile(path=path, content=content)

    comparators = _parse_comparators(raw.get("comparators"), targets)

    label = raw.get("label", "")
    if not isinstance(label, str):
        raise InputError("label must be a string")

    scenario = Scenario(
        targets=targets,
        mounts=mounts,
        tree=tree,
        hosts_ro=hosts_ro,
        occluders=occluders,
        upper=upper,
        comparators=comparators,
        label=label,
    )
    _validate_upper_overlay(scenario)
    return scenario


def _validate_upper_overlay(scenario: Scenario) -> None:
    """Check upper-layer entries against the virtual positions they occupy.

    The upper layer is addressed by virtual path, so this can only be done
    after the mount topology is known.
    """
    from .model import KIND_DIR, KIND_FILE, is_strictly_under, is_under
    from .resolve import covering_root, covering_mask, resolve

    resolution = resolve(scenario)
    for virtual_path in scenario.upper:
        mask = covering_mask(resolution, virtual_path)
        if mask is not None:
            # Valid but unreachable: the mask wins and the upper file is hidden.
            # ``analyse`` reports it as a warning rather than refusing the data.
            continue
        root = covering_root(scenario, virtual_path)
        if root is None:
            raise InputError(
                f"upper file {virtual_path!r} is not covered by any active mount"
            )
        host_path = join_path(
            root.source, relative_path(virtual_path, root.path)
        )
        if scenario.host_kind(host_path) == KIND_DIR:
            raise InputError(
                f"upper file {virtual_path!r} would replace the host directory "
                f"{host_path!r}"
            )
        for ancestor in virtual_path_ancestors(virtual_path):
            if ancestor == root.path:
                break
            ancestor_host = join_path(
                root.source, relative_path(ancestor, root.path)
            )
            if scenario.host_kind(ancestor_host) == KIND_FILE:
                raise InputError(
                    f"upper file {virtual_path!r} lives below the host file "
                    f"{ancestor_host!r}"
                )


def virtual_path_ancestors(path: str):
    """Strict ancestors of a virtual path, nearest first, ending with '/'."""
    return ancestors(path)


def _parse_comparators(
    raw: Any, targets: Tuple[str, ...]
) -> Tuple[Tuple[str, str], ...]:
    if raw is None:
        return ()
    items = _sequence(raw, "comparators")
    pairs: List[Tuple[str, str]] = []
    for index, item in enumerate(items):
        if isinstance(item, dict):
            _reject_unknown(item, frozenset({"left", "right"}), f"comparators[{index}]")
            if "left" not in item or "right" not in item:
                raise InputError(f"comparators[{index}] needs both 'left' and 'right'")
            left = _path(item["left"], f"comparators[{index}].left")
            right = _path(item["right"], f"comparators[{index}].right")
        else:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise InputError(
                    f"comparators[{index}] must be a two-element list of paths"
                )
            left = _path(item[0], f"comparators[{index}][0]")
            right = _path(item[1], f"comparators[{index}][1]")
        if left == right:
            raise InputError(f"comparators[{index}] compares {left!r} with itself")
        for side_name, side in (("left", left), ("right", right)):
            if side not in targets:
                raise InputError(
                    f"comparators[{index}].{side_name} {side!r} is not one of "
                    "the declared targets"
                )
        pairs.append((left, right))
    return tuple(pairs)
