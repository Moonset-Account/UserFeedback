# labelreplay — static directory-label replay for rename-only moves

A small, dependency-free Python (3.11.6) library that **replays** how a
confidentiality label attached to a directory layout evolves across a sequence
of commits in an internal file service. The service never moves a file by
inode; it expresses every change as a **rename**, i.e. an update to the
`(name, parent)` entry where an object lives. This module answers, for every file
and every commit:

* what its label was **before** the commit and what it is **after**;
* which label clauses **lost their source** because of the move;
* which label changes are **downgrades actually covered by an explicit
  authorization** in force at the commit's timestamp;
* which commits changed an object's **parent identity while its name stayed the
  same** — including path-level changes a name-based diff cannot see.

## The label model

A directory label is governed by a `policy` of exactly two kinds:

| policy    | meaning |
|-----------|---------|
| `inherit` | The label is a **floor**. Every payload below the directory resolves to *at least* this secret, even if something nearer declares something weaker. |
| `default` | The label only **seeds** a payload that has no nearer label. The payload's own label, or a nearer directory's label, wins even if it is weaker. |

Equivalently: `inherit` **forces down**, `default` only supplies a **fallback**.
The confidentiality order is an explicit weakest→strongest list (default:
`["public", "internal", "confidential", "secret"]`); "unlabelled" (`None`) is
weaker than every declared label.

Labels resolve by walking each payload's **current parent chain**. After a
commit nothing is adjusted incrementally: the chain is re-read from scratch, so
the answer is always what the *post-commit* tree predicts.

## Commit semantics

1. **Sources are resolved against the pre-commit snapshot.** Every `from` and
   `to` path in a commit is looked up *before* the commit is applied. This makes
   a same-commit subtree swap (`/A/x <-> /B/x`) well defined: both sources exist
   before the commit even though the result needs both to move.
2. **Labels are recomputed on the post-commit path**, never patched.
3. **Authorization is time-bound.** Each downgrade is judged against the
   authorizations in force at *that commit's own timestamp*
   (`effective_from <= t < revoked_at`). Because each commit's audit is frozen at
   replay time, a **later revocation never rewrites an earlier query**:
   `ReplayResult.audit_at(t)` returns the audit computed when that commit ran, and
   `label_at(file, t)` returns the label as of `t`.

## Public API

```python
from labelreplay import (
    LabelSpace, Layout, ListDir, ListFile,
    Move, Commit, Authorization, replay, load_scenario,
    ReplayError, LabelError, UnauthorizedDowngradeError,
)
```

Inputs

* `LabelSpace(names)` — ordered labels, weakest first.
* `ListFile(file_id, label=None)` — a payload identity with an optional own label.
* `ListDir(dir_id, name, parent_id, policy="default", label=None)` — a directory
  *identity* with its current entry and policy. Moving it changes `name`/
  `parent_id`; `dir_id`, `policy` and `label` travel with the identity.
* `Layout.build(root_id, root_policy=..., root_label=..., dirs=[...], files=[(ListFile, name, parent), ...])`
  — an immutable, validated snapshot.
* `Move(src, dst)` — absolute paths, interpreted pre-commit.
* `Commit(commit_id, time, moves, message="")` — one atomic rename group.
* `Authorization(auth_id, target_kind, target, min_label, effective_from=None, revoked_at=None)`
  — an explicit downgrade permission. `target_kind` is `"file"` (covers that
  `file_id`) or `"dir"` (covers every payload under that `dir_id` after the
  move). The permission covers a downgrade to `new` when
  `rank(new) >= rank(min_label)`.

Top-level call

```python
result = replay(initial_layout, space, commits, authorizations=(), strict=False)
```

* `strict=True` raises `UnauthorizedDowngradeError` on the first unauthorized
  downgrade instead of recording it.

`ReplayResult` — timeline and summaries

* `layout_at(t)`, `resolved_at(file_id, t)`, `label_at(file_id, t)` — state at a time.
* `audit_at(t)` — the **frozen** audit of the last commit at/before `t`
  (history is not recomputed when authorizations later change).
* `final_layout`, `all_violations`, `review_commits`, `as_dict()`.

`CommitAudit` — one commit

* `.files: tuple[FileChange]` — per file: `old_label`, `new_label`, `direction`
  (`none`/`upgrade`/`downgrade`), `moved` (visible path changed),
  `parent_identity_changed` (its own `(name, parent)` entry changed),
  `lost_clauses`, `new_clauses`, `demoted_clauses`, `authorized`,
  `authorized_by`.
* `.downgrades`, `.authorized_downgrades`, `.violations`.
* `.parent_identity_changes: tuple[ParentIdentityChange]` — a name kept while its
  parent *identity* changed (`old_parent`, `new_parent`, parent names, paths).
* `.path_rebindings: tuple[PathRebinding]` — a path string present before and
  after that now names a **different identity** (the change a path diff hides).
* `.needs_review` — true when a path rebinding hides an identity change.

A **lost clause** is a label that genuinely arrived from an ancestor before the
move and whose directory is no longer an ancestor afterwards. A **demoted
clause** stays an ancestor but stops being the binding term (a nearer clause now
wins). The payload's own label is never reported as lost/gained.

`load_scenario(dict)` parses a declarative JSON document (see `examples/`) into
`(space, layout, commits, authorizations)`. The schema is in
`labelreplay/scenario.py`.

## Running

```bash
# full test suite (unittest, no third-party deps)
python3 -m unittest discover -s tests -v

# replay a scenario document to a JSON report
python3 -m labelreplay examples/swap_scenario.json
python3 -m labelreplay examples/subtree_swap.json
python3 -m labelreplay examples/swap_scenario.json --strict   # exit 3 on violation
```

`labelreplay` exit codes: `0` success, `2` malformed input / structural error,
`3` `--strict` found an unauthorized downgrade.

## Verification scope (what the tests actually assert)

`tests/` is run by `python3 -m unittest discover -s tests -v` (74 tests) and
covers, with explicit assertions:

* **Label resolution** (`test_labels.py`, `test_model.py`): explicit ordering;
  `inherit` as a floor (weaker child label raised, stronger kept); `default` as a
  seed only (nearer/own label wins, farther default does not override); nearer
  default beats farther default; root policy; unlabelled resolves to `None`;
  unknown labels rejected; malformed trees (unknown parent, cycle, duplicate
  entry, duplicate identity, root-as-entry) rejected.
* **Commit application** (`test_engine.py`): plain rename keeps identity; a
  same-commit two-move **subtree swap** works because both sources resolve
  pre-commit; the label is **recomputed on the new path** (an `inherit` floor on
  the destination applies, even across a swap); cycle / missing-source /
  duplicate-destination / duplicate-source / occupied-destination / root-source
  are rejected; empty commit is a no-op.
* **Authorizations** (`test_engine.py`): file- and dir-scoped coverage;
  `min_label` floor; wrong-file does not cover; upgrades need none; the
  `[effective_from, revoked_at)` window; strict mode.
* **Time & history** (`test_engine.py`): commits may not go back in time;
  `label_at` selects the last commit at/before `t`; **a later revocation does not
  rewrite an earlier audit** (`audit_at` returns the frozen object identity and
  its violations stay empty).
* **Reporting** (`test_reporting.py`): lost inherit clause carries its
  pre-move binding; a surviving-but-demoted clause is reported; own label never
  reported lost; same-name-new-parent-identity flagged for dirs and files; a
  directory swap whose files keep their own entry is not mis-flagged; a visible
  move is reported but not `needs_review`; a silent same-path swap produces
  `path_rebindings` and `needs_review`; sequential and swap+rename-in-one-commit
  interleavings.
* **Scenario + CLI** (`test_scenario.py`, `test_cli.py`): document parsing and
  error paths; example files match the inline fixture; end-to-end report shape;
  CLI exit codes 0/2/3.

All figures above are from actual runs; see the transcript of
`python3 -m unittest discover -s tests -v`.

## Design notes / limitations

* Identity is `file_id`/`dir_id`; the model never names an object by path alone,
  which is what lets it distinguish "same name, different parent identity".
* `silent_identity_changes` is empty in a consistent tree (a parent-identity
  change always moves the path); the genuinely hidden case is a
  `path_rebinding`, which is what drives `needs_review`.
* The service is modelled as rename-only; there is no create/delete/content
  semantics, and authorizations are matched but never themselves recomputed
  from history.
