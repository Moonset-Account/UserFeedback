"""Layout model and label resolution.

Design
------
* A payload (file) is identified by ``file_id``; a directory by ``dir_id``.
  Identities are stable across the whole replay.  A *move* -- which the service
  only ever expresses as a rename -- changes the ``(name, parent_id)`` entry an
  identity occupies, never the identity itself.
* Directory labels live on the directory *identity*, so a subtree that moves
  carries its own policy/label with it and does not reinterpret them through
  its new parent.
* ``policy`` decides how a directory's label reaches descendants:

  ``inherit``
      The label is a floor.  Every payload below the directory resolves to at
      least this secret, even if something nearer declares a weaker label.

  ``default``
      The label only seeds a payload that has no nearer declaration.  A nearer
      label -- the payload's own, or a nearer directory's -- wins even if it is
      weaker.

* Resolution always walks the *current* parent chain, so after a commit the
  answer reflects the actual post-commit path rather than an incremental
  adjustment of the previous answer.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .errors import ReplayError
from .labels import LabelSpace

INHERIT = "inherit"
DEFAULT = "default"
POLICIES = (INHERIT, DEFAULT)

# Where a resolution term came from.
KIND_SELF = "self"
KIND_INHERIT = "inherit"
KIND_DEFAULT = "default"

EntryKey = Tuple[str, str]  # (name, parent_id)


def _nonempty_str(value: object, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise ReplayError(f"{what} must be a non-empty string, got {value!r}")
    return value


def parse_policy(value: object, *, where: str = "policy") -> str:
    if not isinstance(value, str):
        raise ReplayError(f"{where}: policy must be a string, got {value!r}")
    token = value.strip().lower()
    if token not in POLICIES:
        raise ReplayError(f"{where}: unknown policy {value!r}; expected one of {list(POLICIES)}")
    return token


@dataclass(frozen=True)
class ListFile:
    """A payload: a stable identity plus an optional own label."""

    file_id: str
    label: Optional[str] = None

    def __post_init__(self) -> None:
        _nonempty_str(self.file_id, "file id")
        if self.label is not None and not isinstance(self.label, str):
            raise ReplayError(f"file {self.file_id!r}: own label must be a string")


@dataclass(frozen=True)
class ListDir:
    """A directory identity with its current entry and label policy."""

    dir_id: str
    name: str
    parent_id: str
    policy: str = DEFAULT
    label: Optional[str] = None

    def __post_init__(self) -> None:
        _nonempty_str(self.dir_id, "dir id")
        _nonempty_str(self.name, "dir name")
        _nonempty_str(self.parent_id, "dir parent")
        object.__setattr__(self, "policy", parse_policy(self.policy))
        if self.label is not None and not isinstance(self.label, str):
            raise ReplayError(f"dir {self.dir_id!r}: label must be a string")

    @property
    def key(self) -> EntryKey:
        return (self.name, self.parent_id)


@dataclass(frozen=True)
class Entry:
    kind: str  # "file" | "dir"
    ident: str

    def __post_init__(self) -> None:
        if self.kind not in ("file", "dir"):
            raise ReplayError(f"unknown entry kind {self.kind!r}")


@dataclass(frozen=True)
class Term:
    """One clause contributing to a payload's resolved label.

    ``origin_id`` is a directory identity or ``"self"`` for the payload's own
    label.  ``binding`` records whether this clause moved the final value.
    """

    origin_id: str
    kind: str
    label: str
    binding: bool
    where: str = ""

    @property
    def key(self) -> Tuple[str, str]:
        return (self.origin_id, self.kind)

    def as_dict(self) -> dict:
        return {
            "origin": self.origin_id,
            "kind": self.kind,
            "label": self.label,
            "binding": self.binding,
            "where": self.where,
        }


@dataclass(frozen=True)
class ResolvedLabel:
    label: Optional[str]
    terms: Tuple[Term, ...]

    def term_keys(self) -> frozenset:
        return frozenset(t.key for t in self.terms)

    def binding_terms(self) -> Tuple[Term, ...]:
        return tuple(t for t in self.terms if t.binding)

    def as_dict(self) -> dict:
        return {"label": self.label, "terms": [t.as_dict() for t in self.terms]}


class Layout:
    """An immutable, validated snapshot of the directory tree plus payloads."""

    __slots__ = ("root_id", "root_policy", "root_label", "dirs", "files", "entries")

    def __init__(
        self,
        *,
        root_id: str,
        root_policy: str,
        root_label: Optional[str],
        dirs: Dict[str, ListDir],
        files: Dict[str, ListFile],
        entries: Dict[EntryKey, Entry],
    ) -> None:
        object.__setattr__(self, "root_id", root_id)
        object.__setattr__(self, "root_policy", root_policy)
        object.__setattr__(self, "root_label", root_label)
        object.__setattr__(self, "dirs", dirs)
        object.__setattr__(self, "files", files)
        object.__setattr__(self, "entries", entries)
        self.validate()

    # -- construction ---------------------------------------------------------
    @classmethod
    def build(
        cls,
        root_id: str,
        *,
        root_policy: str = DEFAULT,
        root_label: Optional[str] = None,
        dirs: Iterable[ListDir] = (),
        files: Iterable[Tuple[ListFile, str, str]] = (),
    ) -> "Layout":
        """Build from directory specs and ``(file, name, parent_id)`` triples."""
        _nonempty_str(root_id, "root id")
        policy = parse_policy(root_policy, where="root policy")
        if root_label is not None and not isinstance(root_label, str):
            raise ReplayError("root label must be a string when set")

        dmap: Dict[str, ListDir] = {}
        for d in dirs:
            if d.dir_id in dmap:
                raise ReplayError(f"duplicate directory identity {d.dir_id!r}")
            dmap[d.dir_id] = d

        fmap: Dict[str, ListFile] = {}
        entries: Dict[EntryKey, Entry] = {}
        for d in dmap.values():
            key = d.key
            if key in entries:
                raise ReplayError(f"duplicate entry {key!r}")
            entries[key] = Entry("dir", d.dir_id)
        for f, name, parent in files:
            if f.file_id in fmap:
                raise ReplayError(f"duplicate file identity {f.file_id!r}")
            fmap[f.file_id] = f
            _nonempty_str(name, "file name")
            key = (name, parent)
            if key in entries:
                raise ReplayError(f"duplicate entry {key!r}")
            entries[key] = Entry("file", f.file_id)

        return cls(
            root_id=root_id,
            root_policy=policy,
            root_label=root_label,
            dirs=dmap,
            files=fmap,
            entries=entries,
        )

    # -- validation -----------------------------------------------------------
    def validate(self) -> "Layout":
        root = self.root_id
        for d in self.dirs.values():
            if d.dir_id == root:
                raise ReplayError("the root identity cannot also be a listed directory")
            if d.parent_id != root and d.parent_id not in self.dirs:
                raise ReplayError(f"directory {d.dir_id!r} has unknown parent {d.parent_id!r}")
        for key, ent in self.entries.items():
            if key[1] != root and key[1] not in self.dirs:
                raise ReplayError(f"entry {key!r} has unknown parent {key[1]!r}")
            if ent.kind == "file" and ent.ident not in self.files:
                raise ReplayError(f"entry {key!r} points at unknown file {ent.ident!r}")
            if ent.kind == "dir" and ent.ident not in self.dirs:
                raise ReplayError(f"entry {key!r} points at unknown dir {ent.ident!r}")

        # cycle-free parent graph
        for did in self.dirs:
            seen: set = set()
            cur = did
            while cur != root:
                if cur in seen:
                    raise ReplayError(f"directory cycle at {cur!r}")
                seen.add(cur)
                if cur not in self.dirs:
                    raise ReplayError(f"dangling directory identity {cur!r}")
                cur = self.dirs[cur].parent_id

        # every identity occupies exactly one entry
        counts: Dict[Tuple[str, str], int] = {}
        for ent in self.entries.values():
            k = (ent.kind, ent.ident)
            counts[k] = counts.get(k, 0) + 1
        for (kind, ident), n in counts.items():
            if n != 1:
                raise ReplayError(f"{kind} identity {ident!r} occupies {n} entries")
        # every directory identity has an entry and vice versa
        for did in self.dirs:
            if (did not in {e.ident for e in self.entries.values() if e.kind == "dir"}):
                raise ReplayError(f"directory {did!r} has no entry")
        return self

    # -- basic queries --------------------------------------------------------
    def entry_of_identity(self, kind: str, ident: str) -> EntryKey:
        for key, ent in self.entries.items():
            if ent.kind == kind and ent.ident == ident:
                return key
        raise ReplayError(f"unknown {kind} identity {ident!r}")

    def entry_of_file(self, file_id: str) -> EntryKey:
        return self.entry_of_identity("file", file_id)

    def entry_of_dir(self, dir_id: str) -> EntryKey:
        if dir_id == self.root_id:
            raise ReplayError("the root has no movable entry")
        return self.entry_of_identity("dir", dir_id)

    def name_of(self, kind: str, ident: str) -> str:
        if kind == "dir" and ident == self.root_id:
            return ""
        return self.entry_of_identity(kind, ident)[0]

    def parent_of(self, kind: str, ident: str) -> Optional[str]:
        if kind == "dir" and ident == self.root_id:
            return None
        return self.entry_of_identity(kind, ident)[1]

    def parent_chain(self, parent_id: str) -> List[str]:
        """Directory identities from ``parent_id`` up to and including the root."""
        chain: List[str] = []
        cur = parent_id
        seen: set = set()
        while True:
            if cur in seen:
                raise ReplayError(f"directory cycle at {cur!r}")
            seen.add(cur)
            chain.append(cur)
            if cur == self.root_id:
                break
            cur = self.dirs[cur].parent_id
        return chain

    def path_of_dir(self, dir_id: str) -> Tuple[str, ...]:
        if dir_id == self.root_id:
            return ()
        names: List[str] = []
        cur = dir_id
        seen: set = set()
        while cur != self.root_id:
            if cur in seen:
                raise ReplayError(f"directory cycle at {cur!r}")
            seen.add(cur)
            d = self.dirs[cur]
            names.append(d.name)
            cur = d.parent_id
        return tuple(reversed(names))

    def abs_name(self, dir_id: str) -> str:
        names = self.path_of_dir(dir_id)
        return "/" + "/".join(names)

    def abs_name_of_entry(self, key: EntryKey) -> str:
        parent = key[1]
        parent_path = self.abs_name(parent)
        if parent == self.root_id:
            return "/" + key[0]
        return parent_path + "/" + key[0]

    def dir_policy_label(self, dir_id: str) -> Tuple[str, Optional[str]]:
        if dir_id == self.root_id:
            return self.root_policy, self.root_label
        d = self.dirs[dir_id]
        return d.policy, d.label

    # -- path resolution ------------------------------------------------------
    def resolve_dir_path(self, path: str) -> str:
        """Resolve an absolute directory path to a directory identity."""
        parts = _split_path(path)
        cur = self.root_id
        for name in parts:
            key = (name, cur)
            ent = self.entries.get(key)
            if ent is None:
                raise ReplayError(f"path {path!r}: {name!r} not found under {self.abs_name(cur)!r}")
            if ent.kind != "dir":
                raise ReplayError(f"path {path!r}: {name!r} is not a directory")
            cur = ent.ident
        return cur

    def resolve_entry_path(self, path: str) -> Tuple[str, str, EntryKey]:
        """Resolve an absolute path to ``(kind, ident, key)`` for any entry."""
        parts = _split_path(path)
        if not parts:
            raise ReplayError("the root directory is not a movable entry")
        parent = self.resolve_dir_path("/" + "/".join(parts[:-1]))
        key = (parts[-1], parent)
        ent = self.entries.get(key)
        if ent is None:
            raise ReplayError(f"path {path!r} does not name an existing entry")
        return ent.kind, ent.ident, key

    def subtree_ids(self, dir_id: str) -> List[str]:
        """All directory identities at or below ``dir_id`` (including itself)."""
        out = [dir_id]
        frontier = [dir_id]
        while frontier:
            cur = frontier.pop()
            for d in self.dirs.values():
                if d.parent_id == cur:
                    out.append(d.dir_id)
                    frontier.append(d.dir_id)
        return out

    # -- resolution -----------------------------------------------------------
    def resolve(self, file_id: str, space: LabelSpace) -> ResolvedLabel:
        key = self.entry_of_file(file_id)
        own = self.files[file_id]
        resolved: Optional[str] = None
        terms: List[Term] = []

        if own.label is not None:
            resolved = space.check(own.label, where=f"file {file_id!r}")
            terms.append(Term("self", KIND_SELF, own.label, True, self.abs_name_of_entry(key)))

        for did in self.parent_chain(key[1]):
            policy, label = self.dir_policy_label(did)
            if label is None:
                continue
            space.check(label, where=f"directory {did!r}")
            where = "/" if did == self.root_id else self.abs_name(did)
            if policy == INHERIT:
                if resolved is None or space.stronger(label, resolved):
                    resolved = label
                    binding = True
                else:
                    binding = False
                terms.append(Term(did, KIND_INHERIT, label, binding, where))
            else:  # default: only seeds a payload that has no nearer label
                if resolved is None:
                    resolved = label
                    binding = True
                else:
                    binding = False
                terms.append(Term(did, KIND_DEFAULT, label, binding, where))
        return ResolvedLabel(resolved, tuple(terms))

    # -- derivation -----------------------------------------------------------
    def clone(self) -> "Layout":
        return copy.deepcopy(self)

    def derive(
        self,
        *,
        dirs: Optional[Dict[str, ListDir]] = None,
        entries: Optional[Dict[EntryKey, Entry]] = None,
    ) -> "Layout":
        return Layout(
            root_id=self.root_id,
            root_policy=self.root_policy,
            root_label=self.root_label,
            dirs=dict(self.dirs if dirs is None else dirs),
            files=dict(self.files),
            entries=dict(self.entries if entries is None else entries),
        )


def _split_path(path: str) -> List[str]:
    if not isinstance(path, str):
        raise ReplayError(f"path must be a string, got {path!r}")
    if not path.startswith("/"):
        raise ReplayError(f"path must be absolute, got {path!r}")
    parts = [p for p in path.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise ReplayError(f"path must not contain '.' or '..': {path!r}")
    return parts
