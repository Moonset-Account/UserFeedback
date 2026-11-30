"""Tests for reporting: lost clauses, parent-identity changes, path rebindings.

These cover the "interleaved" cases the task highlights: same-commit subtree
exchanges, a name that is unchanged while its parent identity changed, and a
path string that silently now names a different identity.
"""

import unittest

from labelreplay.engine import Authorization, Commit, Move, replay
from labelreplay.labels import LabelSpace
from labelreplay.model import (
    KIND_DEFAULT,
    KIND_INHERIT,
    KIND_SELF,
    Layout,
    ListDir,
    ListFile,
)

SPACE = LabelSpace(["public", "internal", "confidential", "secret"])


class LostClauseTests(unittest.TestCase):
    def test_lost_inherit_clause_reported_with_pre_move_binding(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("vault", "vault", "root", "inherit", "secret"),
                ListDir("pub", "pub", "root", "default", "public"),
            ],
            files=[(ListFile("f"), "a.txt", "vault")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"),))])
        change = result.audits[0].files[0]
        self.assertEqual(change.direction, "downgrade")
        lost = {t.origin_id for t in change.lost_clauses}
        self.assertEqual(lost, {"vault"})
        vault_term = next(t for t in change.lost_clauses if t.origin_id == "vault")
        self.assertEqual(vault_term.kind, KIND_INHERIT)
        # it was the binding clause before the move
        self.assertTrue(vault_term.binding)
        # and a new default clause appeared
        new_origins = {t.origin_id for t in change.new_clauses}
        self.assertEqual(new_origins, {"pub"})
        self.assertEqual(change.new_clauses[0].kind, KIND_DEFAULT)

    def test_clause_that_stays_but_is_demoted(self):
        # 'org' inherit clause binds at first; after moving the file under a
        # closer inherit directory it survives as an ancestor but stops binding.
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("org", "org", "root", "inherit", "secret"),
                ListDir("pub", "pub", "org", "default", "public"),
                ListDir("vault", "vault", "org", "inherit", "secret"),
            ],
            files=[(ListFile("f"), "a.txt", "pub")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/org/pub/a.txt", "/org/vault/a.txt"),))])
        change = result.audits[0].files[0]
        self.assertEqual(change.direction, "none")  # still secret
        demoted = {t.origin_id for t in change.demoted_clauses}
        self.assertIn("org", demoted)
        # the default 'pub' clause lost its source entirely
        self.assertEqual({t.origin_id for t in change.lost_clauses}, {"pub"})

    def test_self_clause_never_reported_as_lost_or_gained(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[ListDir("d", "d", "root", "default", "public")],
            files=[(ListFile("f", "secret"), "a.txt", "d")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/d/a.txt", "/d/b.txt"),))])
        change = result.audits[0].files[0]
        self.assertEqual(change.lost_clauses, ())
        self.assertEqual(change.new_clauses, ())
        self.assertFalse(any(t.kind == KIND_SELF for t in change.lost_clauses))


class ParentIdentityTests(unittest.TestCase):
    def test_same_name_new_parent_identity_flagged(self):
        # both directories are named 'x'; they are swapped between parents.
        # The *name* of each entry's parent stays the same on one side but the
        # parent identity changes, so it must be flagged.
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("a", "A", "root", "inherit", "secret"),
                ListDir("b", "B", "root", "default", "public"),
                ListDir("xa", "x", "a", "default", "public"),
                ListDir("xb", "x", "b", "default", "public"),
            ],
            files=[],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/A/x", "/B/x"), Move("/B/x", "/A/x")))])
        audit = result.audits[0]
        changed = {(c.kind, c.ident) for c in audit.parent_identity_changes}
        self.assertEqual(changed, {("dir", "xa"), ("dir", "xb")})
        entry = next(c for c in audit.parent_identity_changes if c.ident == "xa")
        self.assertEqual(entry.name, "x")          # name unchanged
        self.assertEqual(entry.old_parent, "a")    # identity changed
        self.assertEqual(entry.old_parent_name, "A")
        self.assertEqual(entry.new_parent_name, "B")
        self.assertTrue(audit.needs_review)

    def test_plain_rename_does_not_flag_parent_identity(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[ListDir("a", "A", "root", "default", "public")],
            files=[(ListFile("f"), "old.txt", "a"), (ListFile("g"), "keep.txt", "a")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/A/old.txt", "/A/new.txt"),))])
        audit = result.audits[0]
        self.assertEqual(audit.parent_identity_changes, ())
        self.assertFalse(audit.needs_review)

    def test_visible_move_is_flagged_but_not_needs_review(self):
        # A file moved between two differently-named dirs keeps its basename;
        # the parent identity changed and the path is visibly different, so it
        # is reported but is NOT a hidden change requiring review.
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("vault", "vault", "root", "inherit", "secret"),
                ListDir("pub", "pub", "root", "default", "public"),
            ],
            files=[(ListFile("f"), "a.txt", "vault")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"),))])
        audit = result.audits[0]
        self.assertEqual({c.ident for c in audit.parent_identity_changes}, {"f"})
        flagged = audit.parent_identity_changes[0]
        self.assertFalse(flagged.silent)          # the path visibly changed
        self.assertEqual(audit.silent_identity_changes, ())
        self.assertFalse(audit.needs_review)

    def test_silent_swap_sets_needs_review(self):
        # Two same-named directories swap places.  Every path string stays
        # present on both sides, but each now resolves to a different identity:
        # a path-based diff cannot show this, so it must need review.
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("a", "A", "root", "inherit", "secret"),
                ListDir("b", "B", "root", "default", "public"),
                ListDir("xa", "x", "a", "default", "public"),
                ListDir("xb", "x", "b", "default", "public"),
            ],
            files=[(ListFile("fa"), "f.txt", "xa"), (ListFile("fb"), "f.txt", "xb")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/A/x", "/B/x"), Move("/B/x", "/A/x")))])
        audit = result.audits[0]
        self.assertTrue(audit.path_rebindings)
        self.assertTrue(audit.needs_review)
        # In a consistent tree a parent-identity change always moves the path,
        # so the "same path" identity-change list is empty; the rebindings carry
        # the hidden change instead.
        self.assertEqual(audit.silent_identity_changes, ())

    def test_file_with_same_name_new_parent_identity_flagged(self):
        # file 'f.txt' keeps its basename but moves from one directory named 'x'
        # (identity xa) into a *different* directory also named 'x' (identity xb).
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("a", "A", "root", "inherit", "secret"),
                ListDir("b", "B", "root", "default", "public"),
                ListDir("xa", "x", "a", "default", "public"),
                ListDir("xb", "x", "b", "default", "public"),
            ],
            files=[(ListFile("fa"), "f.txt", "xa")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/A/x/f.txt", "/B/x/f.txt"),))])
        audit = result.audits[0]
        flagged = {(c.kind, c.ident) for c in audit.parent_identity_changes}
        self.assertEqual(flagged, {("file", "fa")})
        entry = next(c for c in audit.parent_identity_changes if c.ident == "fa")
        self.assertEqual(entry.name, "f.txt")     # basename unchanged
        self.assertEqual(entry.old_parent, "xa")  # parent identity changed
        self.assertEqual(entry.new_parent, "xb")

    def test_file_whose_directory_moved_is_not_itself_flagged(self):
        # In a directory swap a file can stay at the same (name, parent_id)
        # entry: its own parent identity never changed, so only the directories
        # are flagged, not the files sitting inside them.
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("a", "A", "root", "inherit", "secret"),
                ListDir("b", "B", "root", "default", "public"),
                ListDir("xa", "x", "a", "default", "public"),
                ListDir("xb", "x", "b", "default", "public"),
            ],
            files=[(ListFile("fa"), "f.txt", "xa"), (ListFile("fb"), "f.txt", "xb")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/A/x", "/B/x"), Move("/B/x", "/A/x")))])
        audit = result.audits[0]
        flagged = {(c.kind, c.ident) for c in audit.parent_identity_changes}
        self.assertEqual(flagged, {("dir", "xa"), ("dir", "xb")})
        # the files did not change their own (name, parent_id) entry
        self.assertEqual(result.final_layout.entry_of_file("fa"), ("f.txt", "xa"))


class PathRebindingTests(unittest.TestCase):
    def test_path_string_rebinds_to_new_identity(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("a", "A", "root", "inherit", "secret"),
                ListDir("b", "B", "root", "default", "public"),
                ListDir("xa", "x", "a", "default", "public"),
                ListDir("xb", "x", "b", "default", "public"),
            ],
            files=[(ListFile("fa"), "f.txt", "xa"), (ListFile("fb"), "f.txt", "xb")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/A/x", "/B/x"), Move("/B/x", "/A/x")))])
        audit = result.audits[0]
        by_path = {r.path: r for r in audit.path_rebindings}
        self.assertIn("/A/x/f.txt", by_path)
        reb = by_path["/A/x/f.txt"]
        self.assertEqual((reb.before_kind, reb.before_id), ("file", "fa"))
        self.assertEqual((reb.after_kind, reb.after_id), ("file", "fb"))

    def test_no_rebinding_for_pure_new_path(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[ListDir("a", "A", "root", "default", "public")],
            files=[(ListFile("f"), "a.txt", "a")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/A/a.txt", "/A/b.txt"),))])
        self.assertEqual(result.audits[0].path_rebindings, ())


class InterleavedCommitTests(unittest.TestCase):
    def test_sequential_commits_compose(self):
        # two commits: one downgrade (auth'd early), one later move upward.
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("vault", "vault", "root", "inherit", "secret"),
                ListDir("pub", "pub", "root", "default", "public"),
            ],
            files=[(ListFile("f"), "a.txt", "vault")],
        )
        c1 = Commit("c1", 1, (Move("/vault/a.txt", "/pub/a.txt"),))
        c2 = Commit("c2", 2, (Move("/pub/a.txt", "/pub/a2.txt"),))
        auth = Authorization("a1", "file", "f", "public", effective_from=0)
        result = replay(layout, SPACE, [c1, c2], [auth])
        self.assertEqual(result.label_at("f", 1), "public")
        self.assertEqual(result.label_at("f", 2), "public")
        self.assertEqual(result.audits[1].files[0].direction, "none")
        self.assertEqual(result.audits[1].files[0].old_path, "/pub/a.txt")

    def test_swap_and_rename_in_one_commit(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("a", "A", "root", "inherit", "confidential"),
                ListDir("b", "B", "root", "default", "public"),
            ],
            files=[(ListFile("fa"), "x.txt", "a"), (ListFile("fb"), "y.txt", "b")],
        )
        commit = Commit(
            "c", 1,
            (Move("/A", "/B"), Move("/B", "/A"), Move("/A/x.txt", "/A/renamed.txt")),
        )
        result = replay(layout, SPACE, [commit])
        # note: last move's source is resolved pre-commit; /A/x.txt was in the
        # pre-commit A which is identity "a"
        after = result.final_layout
        self.assertEqual(after.entry_of_file("fa"), ("renamed.txt", "a"))
        self.assertEqual(after.resolve("fa", SPACE).label, "confidential")
        self.assertEqual(after.resolve("fb", SPACE).label, "public")


if __name__ == "__main__":
    unittest.main()
