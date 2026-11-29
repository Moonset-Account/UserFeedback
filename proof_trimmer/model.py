"""Typed, validated data model for a purely offline acceptance-proof graph.

A *proof package* is the only node type.  It declares the component digests it
attests, the institution that witnessed it, the acceptance checks it covers,
the prerequisite packages its proof builds on, and the disclosure level it may
be released at.  A *version* names the acceptance checks that must be
demonstrated and, per check, how many independent witnesses are required.
*Group relations* say which institutions are not mutually independent.

The on-disk format is plain JSON (see :mod:`proof_trimmer.loader`).  Everything
downstream of :func:`parse_graph` works on frozen dataclasses, so ordering never
leaks into results and any malformed input fails loudly with
:class:`TrimmingError` instead of producing a silently wrong closure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Tuple

from .disclosure import DISCLOSURE_ORDER, check_level

SCHEMA_VERSION = 1


class TrimmingError(ValueError):
    """Raised when the graph, a version, or a graph reference is invalid."""


@dataclass(frozen=True)
class Package:
    id: str
    size: int
    components: Tuple[str, ...]
    role: Tuple[str, ...]
    institution: str
    covers: Tuple[str, ...]
    prereqs: Tuple[str, ...]
    disclosure: str
    note: str = ""


@dataclass(frozen=True)
class Version:
    id: str
    required_checks: Tuple[str, ...]
    min_witnesses: Mapping[str, int]

    def minimum_for(self, check: str) -> int:
        return self.min_witnesses.get(check, 1)


@dataclass(frozen=True)
class Graph:
    packages: Mapping[str, Package]
    versions: Mapping[str, Version]
    # group id -> institutions in that group; institutions not listed here are
    # treated as their own singleton group, i.e. independent of everyone else.
    groups: Mapping[str, Tuple[str, ...]]
    schema_version: int = SCHEMA_VERSION
    # institution -> group token, derived from ``groups`` by __post_init__.
    _group_tokens: Mapping[str, str] = field(
        default_factory=dict, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        tokens: Dict[str, str] = {}
        for group_id, institutions in self.groups.items():
            for institution in institutions:
                tokens[institution] = f"group:{group_id}"
        object.__setattr__(self, "_group_tokens", tokens)

    def version_ids(self) -> Tuple[str, ...]:
        return tuple(sorted(self.versions))

    def package_ids(self) -> Tuple[str, ...]:
        return tuple(sorted(self.packages))

    def group_of(self, institution: str) -> str:
        """Return the independence-group token for ``institution``.

        Tokens are namespaced so an explicit group id can never collide with the
        synthetic singleton group of an ungrouped institution.
        """
        return self._group_tokens.get(institution, f"solo:{institution}")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise TrimmingError(message)


def _expect_keys(
    raw: Mapping[str, Any], required: set[str], optional: set[str], where: str
) -> None:
    actual = set(raw)
    missing = required - actual
    extra = actual - required - optional
    if missing:
        raise TrimmingError(f"{where}: missing field(s) {sorted(missing)}")
    if extra:
        raise TrimmingError(f"{where}: unknown field(s) {sorted(extra)}")


def _as_str(raw: Any, where: str) -> str:
    _require(isinstance(raw, str) and raw != "", f"{where} must be a non-empty string")
    return raw


def _as_str_tuple(raw: Any, where: str, *, allow_empty: bool = True) -> Tuple[str, ...]:
    _require(isinstance(raw, list), f"{where} must be a list of strings")
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        _require(
            isinstance(item, str) and item != "",
            f"{where} must contain non-empty strings",
        )
        _require(item not in seen, f"{where} contains duplicate entry {item!r}")
        seen.add(item)
        result.append(item)
    if not allow_empty:
        _require(result, f"{where} must not be empty")
    return tuple(result)


def _parse_package(raw: Any, index: int) -> Package:
    where = f"packages[{index}]"
    _require(isinstance(raw, Mapping), f"{where} must be an object")
    _expect_keys(
        raw,
        {
            "id",
            "size",
            "components",
            "institution",
            "covers",
            "prereqs",
            "disclosure",
        },
        {"note", "role"},
        where,
    )
    package_id = _as_str(raw["id"], f"{where}.id")
    size = raw["size"]
    _require(
        isinstance(size, int) and not isinstance(size, bool) and size >= 0,
        f"{where}.size must be a non-negative integer",
    )
    note = raw.get("note", "")
    _require(isinstance(note, str), f"{where}.note must be a string")
    return Package(
        id=package_id,
        size=size,
        components=_as_str_tuple(raw["components"], f"{where}.components"),
        role=_as_str_tuple(raw.get("role", []), f"{where}.role"),
        institution=_as_str(raw["institution"], f"{where}.institution"),
        covers=_as_str_tuple(raw["covers"], f"{where}.covers"),
        prereqs=_as_str_tuple(raw["prereqs"], f"{where}.prereqs"),
        disclosure=check_level(raw["disclosure"], f"{where}.disclosure"),
        note=note,
    )


def _parse_version(raw: Any, index: int) -> Version:
    where = f"versions[{index}]"
    _require(isinstance(raw, Mapping), f"{where} must be an object")
    _expect_keys(raw, {"id", "required_checks"}, {"min_witnesses"}, where)
    required = _as_str_tuple(
        raw["required_checks"], f"{where}.required_checks", allow_empty=False
    )
    raw_min = raw.get("min_witnesses", {})
    _require(isinstance(raw_min, Mapping), f"{where}.min_witnesses must be an object")
    min_witnesses: Dict[str, int] = {}
    for check, count in raw_min.items():
        _require(
            isinstance(check, str) and check != "",
            f"{where}.min_witnesses keys must be non-empty strings",
        )
        _require(
            check in required,
            f"{where}.min_witnesses names {check!r} which is not a required check",
        )
        _require(
            isinstance(count, int) and not isinstance(count, bool) and count >= 1,
            f"{where}.min_witnesses[{check!r}] must be an integer >= 1",
        )
        min_witnesses[check] = count
    return Version(
        id=_as_str(raw["id"], f"{where}.id"),
        required_checks=required,
        min_witnesses=min_witnesses,
    )


def _parse_groups(raw: Any) -> Dict[str, Tuple[str, ...]]:
    _require(isinstance(raw, Mapping), "groups must be an object")
    groups: Dict[str, Tuple[str, ...]] = {}
    owner: Dict[str, str] = {}
    for group_id, institutions_raw in raw.items():
        _require(
            isinstance(group_id, str) and group_id != "",
            "group ids must be non-empty strings",
        )
        institutions = _as_str_tuple(
            institutions_raw, f"groups[{group_id!r}]", allow_empty=False
        )
        for institution in institutions:
            existing = owner.get(institution)
            _require(
                existing is None,
                f"institution {institution!r} belongs to both group "
                f"{existing!r} and {group_id!r}",
            )
            owner[institution] = group_id
        groups[group_id] = institutions
    return groups


def parse_graph(raw: Any) -> Graph:
    """Validate ``raw`` (an already-decoded JSON object) into a :class:`Graph`."""
    _require(isinstance(raw, Mapping), "graph must be a JSON object")
    _expect_keys(raw, {"schema_version", "packages", "versions"}, {"groups"}, "graph")

    version_num = raw["schema_version"]
    _require(
        isinstance(version_num, int) and not isinstance(version_num, bool),
        "graph.schema_version must be an integer",
    )
    _require(
        version_num == SCHEMA_VERSION,
        f"graph.schema_version {version_num} is not supported "
        f"(expected {SCHEMA_VERSION})",
    )

    for key in ("packages", "versions"):
        _require(isinstance(raw[key], list), f"graph.{key} must be a list")

    packages: Dict[str, Package] = {}
    for index, raw_package in enumerate(raw["packages"]):
        package = _parse_package(raw_package, index)
        _require(package.id not in packages, f"duplicate package id {package.id!r}")
        packages[package.id] = package

    versions: Dict[str, Version] = {}
    for index, raw_version in enumerate(raw["versions"]):
        version = _parse_version(raw_version, index)
        _require(version.id not in versions, f"duplicate version id {version.id!r}")
        versions[version.id] = version

    groups = _parse_groups(raw.get("groups", {}))

    for package in packages.values():
        for prereq in package.prereqs:
            _require(
                prereq in packages,
                f"package {package.id!r} has unknown prerequisite {prereq!r}",
            )
        # Cycles -- including self references -- are deliberately allowed: the
        # closure code is cycle-safe and the spec requires them to be handled.

    # Group members that no package uses are inert: the graph may be a subset
    # of a larger release graph, in which case a group simply lists institutions
    # that happen not to appear here.

    return Graph(packages=packages, versions=versions, groups=groups)


__all__ = [
    "DISCLOSURE_ORDER",
    "Graph",
    "Package",
    "TrimmingError",
    "Version",
    "parse_graph",
]
