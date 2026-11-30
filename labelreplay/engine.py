"""Replay engine: apply commits, diff resolved labels, audit authorizations.

Commit semantics
----------------
* Moves are grouped per commit.  **Every path in a commit -- source and
  destination -- is interpreted against the pre-commit snapshot.**  This is what
  makes a same-commit subtree swap (``/a/b <-> /c/b``) well defined: both
  sources and both destination parents exist before the commit.
* Labels are then recomputed from scratch by walking each payload's *actual
  post-commit* parent chain.  Nothing is adjusted incrementally.
* Each commit is audited against the authorizations that are in force **at that
  commit's own timestamp**.  A later revocation therefore cannot rewrite an
  earlier audit; :meth:`ReplayResult.audit_at` re-selects the frozen audit of
  the last commit at or before the queried time.

A label decrease (a *downgrade*) is a declassification.  It is legitimate only
if an explicit downgrade authorization covers the payload and the resulting
label at the commit's timestamp.  Unauthorized downgrades are reported as
violations (and can be made fatal with ``strict=True``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .errors import ReplayError
from .labels import LabelSpace
from .model import (
    Entry,
    EntryKey,
    KIND_SELF,
    Layout,
    ListDir,
    ResolvedLabel,
    Term,
    _split_path,
)


# ---------------------------------------------------------------------------
# inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    """A rename: ``src`` becomes ``dst`` (both absolute paths, pre-commit view)."""

    src: str
    dst: str

    def as_dict(self) -> dict:
        return {"from": self.src, "to": self.dst}


@dataclass(frozen=True)
class Commit:
    commit_id: str
    time: object
    moves: Tuple[Move, ...]
    message: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.commit_id, str) or not self.commit_id:
            raise ReplayError("commit id must be a non-empty string")
        object.__setattr__(self, "moves", tuple(self.moves))
        for m in self.moves:
            if not isinstance(m, Move):
                raise ReplayError("commit moves must be Move instances")


@dataclass(frozen=True)
class Authorization:
    """An explicit downgrade permission.

    ``min_label`` is the *weakest* label the target is permitted to resolve to;
    a downgrade to ``new`` is covered when ``rank(new) >= rank(min_label)``.  The
    permission is in force on ``[effective_from, revoked_at)`` (``None`` bounds
    are open-ended).
    """

    auth_id: str
    target_kind: str  # "file" | "dir"
    target: str
    min_label: Optional[str]
    effective_from: object = None
    revoked_at: object = None
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.auth_id, str) or not self.auth_id:
            raise ReplayError("authorization id must be a non-empty string")
        if self.target_kind not in ("file", "dir"):
            raise ReplayError(f"authorization target kind must be 'file' or 'dir', got {self.target_kind!r}")
        if not isinstance(self.target, str) or not self.target:
            raise ReplayError("authorization target must be a non-empty string")

    def effective_at(self, when: object) -> bool:
        if self.revoked_at is not None and not (when < self.revoked_at):
            return False
        if self.effective_from is not None and when < self.effective_from:
            return False
        return True

    def as_dict(self) -> dict:
        return {
            "id": self.auth_id,
            "target_kind": self.target_kind,
            "target": self.target,
            "min_label": self.min_label,
            "effective_from": self.effective_from,
            "revoked_at": self.revoked_at,
            "note": self.note,
        }


# ---------------------------------------------------------------------------
# outputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FileChange:
    file_id: str
    old_label: Optional[str]
    new_label: Optional[str]
    direction: str  # none | upgrade | downgrade
    moved: bool  # the visible path changed
    old_path: Optional[str]
    new_path: Optional[str]
    lost_clauses: Tuple[Term, ...] = ()
    new_clauses: Tuple[Term, ...] = ()
    demoted_clauses: Tuple[Term, ...] = ()
    auth_required: bool = False
    authorized: bool = False
    authorized_by: Tuple[str, ...] = ()
    parent_identity_changed: bool = False  # its own (name, parent_id) entry changed

    @property
    def changed(self) -> bool:
        return self.old_label != self.new_label or self.moved or self.parent_identity_changed

    def as_dict(self) -> dict:
        return {
            "file_id": self.file_id,
            "old_label": self.old_label,
            "new_label": self.new_label,
            "direction": self.direction,
            "moved": self.moved,
            "parent_identity_changed": self.parent_identity_changed,
            "old_path": self.old_path,
            "new_path": self.new_path,
            "lost_clauses": [t.as_dict() for t in self.lost_clauses],
            "new_clauses": [t.as_dict() for t in self.new_clauses],
            "demoted_clauses": [t.as_dict() for t in self.demoted_clauses],
            "auth_required": self.auth_required,
            "authorized": self.authorized,
            "authorized_by": list(self.authorized_by),
        }


@dataclass(frozen=True)
class ParentIdentityChange:
    """A name that stayed the same while the parent *identity* changed.

    ``silent`` is set when the full path string is unchanged on both sides --
    the same names now resolve through a different parent identity.  That is
    the case a reviewer cannot see from the diff alone.
    """

    kind: str
    ident: str
    name: str
    old_parent: Optional[str]
    new_parent: Optional[str]
    old_path: str
    new_path: str
    old_parent_name: str = ""
    new_parent_name: str = ""

    @property
    def silent(self) -> bool:
        """The displayed path is identical on both sides but resolves through a
        different parent identity -- the change a path-based diff cannot show."""
        return self.old_path == self.new_path

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "id": self.ident,
            "name": self.name,
            "old_parent": self.old_parent,
            "new_parent": self.new_parent,
            "old_parent_name": self.old_parent_name,
            "new_parent_name": self.new_parent_name,
            "old_path": self.old_path,
            "new_path": self.new_path,
            "silent": self.silent,
        }


@dataclass(frozen=True)
class PathRebinding:
    """A path string that exists before and after but now names a different identity."""

    path: str
    before_kind: str
    before_id: str
    after_kind: str
    after_id: str

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "before": {"kind": self.before_kind, "id": self.before_id},
            "after": {"kind": self.after_kind, "id": self.after_id},
        }


@dataclass(frozen=True)
class CommitAudit:
    commit_id: str
    time: object
    message: str
    moves: Tuple[Move, ...]
    files: Tuple[FileChange, ...]
    parent_identity_changes: Tuple[ParentIdentityChange, ...]
    path_rebindings: Tuple[PathRebinding, ...]
    layout_before: Layout = field(repr=False, compare=False, default=None)
    layout_after: Layout = field(repr=False, compare=False, default=None)

    # -- convenience ----------------------------------------------------------
    @property
    def downgrades(self) -> Tuple[FileChange, ...]:
        return tuple(f for f in self.files if f.direction == "downgrade")

    @property
    def upgrades(self) -> Tuple[FileChange, ...]:
        return tuple(f for f in self.files if f.direction == "upgrade")

    @property
    def authorized_downgrades(self) -> Tuple[FileChange, ...]:
        return tuple(f for f in self.downgrades if f.authorized)

    @property
    def violations(self) -> Tuple[FileChange, ...]:
        return tuple(f for f in self.downgrades if not f.authorized)

    @property
    def silent_identity_changes(self) -> Tuple[ParentIdentityChange, ...]:
        """Identity changes whose displayed path is unchanged on both sides.

        In a consistent tree this is empty: an entry's path always follows its
        parent identity, so a parent-identity change necessarily moves the path.
        The genuinely invisible case is a *path rebinding* (see
        :attr:`CommitAudit.path_rebindings`), where a stable-looking path now
        names a different identity.
        """
        return tuple(c for c in self.parent_identity_changes if c.silent)

    @property
    def needs_review(self) -> bool:
        """A commit whose path-level view hides an identity-level change.

        Triggered by a path rebinding: a path string that exists before and
        after but now resolves to a different identity.  That is the change a
        name/path diff cannot show.  Ordinary moves, where the path string
        itself changes, are not a review trigger.
        """
        return bool(self.path_rebindings)

    def changed_files(self) -> Tuple[FileChange, ...]:
        return tuple(f for f in self.files if f.changed)

    def as_dict(self) -> dict:
        return {
            "commit_id": self.commit_id,
            "time": self.time,
            "message": self.message,
            "moves": [m.as_dict() for m in self.moves],
            "files": [f.as_dict() for f in self.files if f.changed],
            "downgrades": [f.file_id for f in self.downgrades],
            "authorized_downgrades": [f.file_id for f in self.authorized_downgrades],
            "violations": [f.file_id for f in self.violations],
            "parent_identity_changes": [c.as_dict() for c in self.parent_identity_changes],
            "path_rebindings": [r.as_dict() for r in self.path_rebindings],
            "needs_review": self.needs_review,
        }


@dataclass(frozen=True)
class ReplayResult:
    space: LabelSpace
    initial_layout: Layout = field(repr=False)
    audits: Tuple[CommitAudit, ...] = ()

    # -- state selection ------------------------------------------------------
    def _layout_after_at(self, when: object) -> Layout:
        chosen = self.initial_layout
        for audit in self.audits:  # audits are in non-decreasing time order
            if audit.time <= when:
                chosen = audit.layout_after
            else:
                break
        return chosen

    def layout_at(self, when: object) -> Layout:
        """The layout as of ``when`` (after the last commit at or before it)."""
        return self._layout_after_at(when)

    def label_at(self, file_id: str, when: object) -> Optional[str]:
        return self.layout_at(when).resolve(file_id, self.space).label

    def resolved_at(self, file_id: str, when: object) -> ResolvedLabel:
        return self.layout_at(when).resolve(file_id, self.space)

    def audit_at(self, when: object) -> Optional[CommitAudit]:
        """The frozen audit of the last commit at or before ``when``.

        The audit was computed with the authorizations that were in force at
        that commit's own timestamp, so later revocations never rewrite it.
        """
        chosen: Optional[CommitAudit] = None
        for audit in self.audits:
            if audit.time <= when:
                chosen = audit
            else:
                break
        return chosen

    # -- summaries ------------------------------------------------------------
    @property
    def final_layout(self) -> Layout:
        return self.audits[-1].layout_after if self.audits else self.initial_layout

    @property
    def all_violations(self) -> Tuple[Tuple[CommitAudit, FileChange], ...]:
        out: List[Tuple[CommitAudit, FileChange]] = []
        for audit in self.audits:
            for f in audit.violations:
                out.append((audit, f))
        return tuple(out)

    @property
    def review_commits(self) -> Tuple[CommitAudit, ...]:
        return tuple(a for a in self.audits if a.needs_review)

    def as_dict(self) -> dict:
        return {
            "labels": list(self.space.names),
            "commits": [a.as_dict() for a in self.audits],
            "final_labels": {
                fid: self.final_layout.resolve(fid, self.space).label
                for fid in sorted(self.final_layout.files)
            },
            "violations": [
                {"commit": a.commit_id, "file_id": f.file_id,
                 "old_label": f.old_label, "new_label": f.new_label}
                for a, f in self.all_violations
            ],
            "review_commits": [a.commit_id for a in self.review_commits],
        }


# ---------------------------------------------------------------------------
# applying a commit
# ---------------------------------------------------------------------------


def _resolve_dst_parent(layout: Layout, dst_parts: Sequence[str]) -> str:
    if not dst_parts:
        raise ReplayError("a move destination cannot be the root directory")
    parent_path = "/" + "/".join(dst_parts[:-1])
    return layout.resolve_dir_path(parent_path)


@dataclass
class _Plan:
    move: Move
    kind: str
    ident: str
    source_key: EntryKey
    target_key: EntryKey


def plan_commit(layout: Layout, commit: Commit) -> List[_Plan]:
    """Resolve every source and destination against the pre-commit layout."""
    if not commit.moves:
        return []
    plans: List[_Plan] = []
    seen_sources: Dict[EntryKey, Move] = {}
    seen_targets: Dict[EntryKey, Move] = {}
    for move in commit.moves:
        kind, ident, source_key = layout.resolve_entry_path(move.src)
        if source_key in seen_sources:
            raise ReplayError(
                f"commit {commit.commit_id!r}: {move.src!r} is a source of more than one move"
            )
        seen_sources[source_key] = move
        dst_parts = _split_path(move.dst)
        dst_parent = _resolve_dst_parent(layout, dst_parts)
        target_key = (dst_parts[-1], dst_parent)
        if target_key in seen_targets:
            raise ReplayError(
                f"commit {commit.commit_id!r}: two moves target {target_key!r}"
            )
        seen_targets[target_key] = move
        plans.append(_Plan(move, kind, ident, source_key, target_key))

    # A destination may overwrite a source that is moving away (a swap), but it
    # may not overwrite an entry that stays put.
    moving = set(seen_sources)
    for plan in plans:
        if plan.target_key in layout.entries and plan.target_key not in moving:
            raise ReplayError(
                f"commit {commit.commit_id!r}: destination {plan.move.dst!r} "
                f"is occupied by an entry that is not moving"
            )
    return plans


def apply_commit(layout: Layout, commit: Commit) -> Layout:
    plans = plan_commit(layout, commit)
    if not plans:
        return layout

    moving = {p.source_key for p in plans}
    new_entries: Dict[EntryKey, Entry] = {
        key: ent for key, ent in layout.entries.items() if key not in moving
    }
    new_dirs: Dict[str, ListDir] = dict(layout.dirs)
    for plan in plans:
        entry = layout.entries[plan.source_key]
        new_entries[plan.target_key] = entry
        if plan.kind == "dir":
            old = layout.dirs[plan.ident]
            new_dirs[plan.ident] = ListDir(
                dir_id=plan.ident,
                name=plan.target_key[0],
                parent_id=plan.target_key[1],
                policy=old.policy,
                label=old.label,
            )
    return layout.derive(dirs=new_dirs, entries=new_entries)


# ---------------------------------------------------------------------------
# authorization matching
# ---------------------------------------------------------------------------


def _file_matches_auth(auth: Authorization, file_id: str, layout: Layout) -> bool:
    if auth.target_kind == "file":
        return auth.target == file_id
    # dir-scoped: the payload must sit under that directory identity after the move
    try:
        key = layout.entry_of_file(file_id)
    except ReplayError:
        return False
    return auth.target in layout.parent_chain(key[1])


def _auth_covers(
    auth: Authorization,
    file_id: str,
    new_label: Optional[str],
    layout: Layout,
    space: LabelSpace,
) -> bool:
    if new_label is None or auth.min_label is None:
        return False
    if not _file_matches_auth(auth, file_id, layout):
        return False
    return space.rank(new_label) >= space.rank(auth.min_label)


def find_authorizations(
    authorizations: Sequence[Authorization],
    file_id: str,
    new_label: Optional[str],
    layout: Layout,
    space: LabelSpace,
    when: object,
) -> Tuple[str, ...]:
    hits = [
        a.auth_id
        for a in authorizations
        if a.effective_at(when) and _auth_covers(a, file_id, new_label, layout, space)
    ]
    return tuple(sorted(hits))


# ---------------------------------------------------------------------------
# auditing a commit
# ---------------------------------------------------------------------------


def _term_map(resolved: ResolvedLabel) -> Dict[Tuple[str, str], Term]:
    return {t.key: t for t in resolved.terms}


def _diff_terms(
    before: ResolvedLabel,
    after: ResolvedLabel,
    before_ancestors: set,
    after_ancestors: set,
) -> Tuple[Tuple[Term, ...], Tuple[Term, ...], Tuple[Term, ...]]:
    pre = _term_map(before)
    post = _term_map(after)

    lost: List[Term] = []
    for term in before.terms:
        if term.kind == KIND_SELF:
            continue
        if term.origin_id not in after_ancestors:
            lost.append(term)

    new: List[Term] = []
    for term in after.terms:
        if term.kind == KIND_SELF:
            continue
        if term.origin_id not in before_ancestors:
            new.append(term)

    demoted: List[Term] = []
    for term in before.terms:
        if term.kind == KIND_SELF or term.origin_id not in after_ancestors:
            continue
        counterpart = post.get(term.key)
        if counterpart is not None and term.binding and not counterpart.binding:
            demoted.append(term)

    return tuple(lost), tuple(new), tuple(demoted)


def audit_commit(
    commit: Commit,
    before: Layout,
    after: Layout,
    authorizations: Sequence[Authorization],
    space: LabelSpace,
) -> CommitAudit:
    changes: List[FileChange] = []
    for file_id in sorted(after.files):
        old = before.resolve(file_id, space)
        new = after.resolve(file_id, space)
        old_key = before.entry_of_file(file_id)
        new_key = after.entry_of_file(file_id)
        before_anc = set(before.parent_chain(old_key[1]))
        after_anc = set(after.parent_chain(new_key[1]))
        lost, gained, demoted = _diff_terms(old, new, before_anc, after_anc)
        direction = space.direction(old.label, new.label)
        auth_required = direction == "downgrade"
        authorized_by: Tuple[str, ...] = ()
        if auth_required:
            authorized_by = find_authorizations(
                authorizations, file_id, new.label, after, space, commit.time
            )
        authorized = (not auth_required) or bool(authorized_by)
        old_path = before.abs_name_of_entry(old_key)
        new_path = after.abs_name_of_entry(new_key)
        changes.append(
            FileChange(
                file_id=file_id,
                old_label=old.label,
                new_label=new.label,
                direction=direction,
                moved=old_path != new_path,
                old_path=old_path,
                new_path=new_path,
                lost_clauses=lost,
                new_clauses=gained,
                demoted_clauses=demoted,
                auth_required=auth_required,
                authorized=authorized,
                authorized_by=authorized_by,
                parent_identity_changed=old_key != new_key,
            )
        )

    parent_changes = detect_parent_identity_changes(before, after)
    rebindings = detect_path_rebindings(before, after)
    return CommitAudit(
        commit_id=commit.commit_id,
        time=commit.time,
        message=commit.message,
        moves=commit.moves,
        files=tuple(changes),
        parent_identity_changes=parent_changes,
        path_rebindings=rebindings,
        layout_before=before,
        layout_after=after,
    )


def detect_parent_identity_changes(before: Layout, after: Layout) -> Tuple[ParentIdentityChange, ...]:
    """Identities whose basename is unchanged while their parent identity changed."""
    out: List[ParentIdentityChange] = []
    before_by_id = _identity_map(before)
    after_by_id = _identity_map(after)
    for (kind, ident), (b_name, b_parent) in before_by_id.items():
        other = after_by_id.get((kind, ident))
        if other is None:
            continue
        a_name, a_parent = other
        if b_name == a_name and b_parent != a_parent:
            out.append(
                ParentIdentityChange(
                    kind=kind,
                    ident=ident,
                    name=b_name,
                    old_parent=b_parent,
                    new_parent=a_parent,
                    old_path=before.abs_name_of_entry((b_name, b_parent)),
                    new_path=after.abs_name_of_entry((a_name, a_parent)),
                    old_parent_name=before.name_of("dir", b_parent) if b_parent else "",
                    new_parent_name=after.name_of("dir", a_parent) if a_parent else "",
                )
            )
    out.sort(key=lambda c: (c.kind, c.ident))
    return tuple(out)


def detect_path_rebindings(before: Layout, after: Layout) -> Tuple[PathRebinding, ...]:
    """Paths that exist on both sides but point at a different identity."""
    b = _path_map(before)
    a = _path_map(after)
    out: List[PathRebinding] = []
    for path in sorted(set(b) & set(a)):
        (bk, bid) = b[path]
        (ak, aid) = a[path]
        if (bk, bid) != (ak, aid):
            out.append(PathRebinding(path, bk, bid, ak, aid))
    return tuple(out)


def _identity_map(layout: Layout) -> Dict[Tuple[str, str], Tuple[str, str]]:
    out: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for key, ent in layout.entries.items():
        out[(ent.kind, ent.ident)] = key
    return out


def _path_map(layout: Layout) -> Dict[str, Tuple[str, str]]:
    out: Dict[str, Tuple[str, str]] = {}
    for key, ent in layout.entries.items():
        out[layout.abs_name_of_entry(key)] = (ent.kind, ent.ident)
    return out


# ---------------------------------------------------------------------------
# top-level replay
# ---------------------------------------------------------------------------


class UnauthorizedDowngradeError(ReplayError):
    """Raised by ``strict`` replay when a downgrade has no covering authorization."""


def replay(
    initial_layout: Layout,
    space: LabelSpace,
    commits: Iterable[Commit],
    authorizations: Sequence[Authorization] = (),
    *,
    strict: bool = False,
) -> ReplayResult:
    commits = list(commits)
    previous_time = None
    layout = initial_layout
    audits: List[CommitAudit] = []
    for commit in commits:
        if previous_time is not None and commit.time < previous_time:
            raise ReplayError(
                f"commit {commit.commit_id!r} goes back in time "
                f"({commit.time!r} < {previous_time!r})"
            )
        previous_time = commit.time
        after = apply_commit(layout, commit)
        audit = audit_commit(commit, layout, after, authorizations, space)
        if strict and audit.violations:
            first = audit.violations[0]
            raise UnauthorizedDowngradeError(
                f"commit {commit.commit_id!r}: unauthorized downgrade of "
                f"{first.file_id!r} {first.old_label!r}->{first.new_label!r}"
            )
        audits.append(audit)
        layout = after
    return ReplayResult(space=space, initial_layout=initial_layout, audits=tuple(audits))
