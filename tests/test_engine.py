"""Tests for commit application, label recomputation, authorization and time."""

import unittest

from labelreplay.engine import (
    Authorization,
    Commit,
    Move,
    UnauthorizedDowngradeError,
    apply_commit,
    plan_commit,
    replay,
)
from labelreplay.errors import ReplayError
from labelreplay.labels import LabelSpace
from labelreplay.model import Layout, ListDir, ListFile

SPACE = LabelSpace(["public", "internal", "confidential", "secret"])


def build_swap_tree():
    """Two sibling subtrees under distinct policies, ready to be swapped."""
    return Layout.build(
        root_id="root", root_policy="default", root_label="internal",
        dirs=[
            ListDir("a", "A", "root", "inherit", "secret"),
            ListDir("b", "B", "root", "default", "public"),
        ],
        files=[(ListFile("fa"), "x.txt", "a"), (ListFile("fb"), "y.txt", "b")],
    )


class CommitApplicationTests(unittest.TestCase):
    def test_simple_rename_changes_path_not_identity(self):
        layout = build_swap_tree()
        after = apply_commit(layout, Commit("c", 1, (Move("/A/x.txt", "/A/z.txt"),)))
        self.assertEqual(after.entry_of_file("fa"), ("z.txt", "a"))
        self.assertEqual(after.resolve("fa", SPACE).label, "secret")

    def test_move_sources_use_pre_commit_view_for_swap(self):
        # swap two sibling directories in a single commit; both sources exist
        # only in the pre-commit layout, which is exactly what a swap needs.
        layout = build_swap_tree()
        commit = Commit("c", 1, (Move("/A", "/B"), Move("/B", "/A")))
        after = apply_commit(layout, commit)
        # identities moved, names swapped
        self.assertEqual(after.name_of("dir", "a"), "B")
        self.assertEqual(after.name_of("dir", "b"), "A")
        # payload identities follow their directory identity
        self.assertEqual(after.entry_of_file("fa"), ("x.txt", "a"))
        # labels recomputed on post-commit paths: fa stays under 'a' (secret),
        # fb stays under 'b' (public), so labels are unchanged
        self.assertEqual(after.resolve("fa", SPACE).label, "secret")
        self.assertEqual(after.resolve("fb", SPACE).label, "public")

    def test_swap_recomputes_inherit_floor_on_new_path(self):
        # same-basename directories exchanged between a secret and a public
        # parent: the file must pick up its NEW parent's floor.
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
        commit = Commit("c", 1, (Move("/A/x", "/B/x"), Move("/B/x", "/A/x")))
        result = replay(layout, SPACE, [commit])
        after = result.final_layout
        # fa (in xa) is now under B (public) => public
        self.assertEqual(after.resolve("fa", SPACE).label, "public")
        # fb (in xb) is now under A (secret inherit) => secret (floor)
        self.assertEqual(after.resolve("fb", SPACE).label, "secret")
        # and the diff records the change on fb
        changes = {c.file_id: c for c in result.audits[0].files}
        self.assertEqual(changes["fa"].direction, "downgrade")
        self.assertEqual(changes["fb"].direction, "upgrade")

    def test_moving_into_own_descendant_is_a_cycle(self):
        layout = build_swap_tree()
        with self.assertRaises(ReplayError):
            apply_commit(layout, Commit("c", 1, (Move("/A", "/A/x.txt"),)))

    def test_missing_source_rejected(self):
        layout = build_swap_tree()
        with self.assertRaises(ReplayError):
            apply_commit(layout, Commit("c", 1, (Move("/nope", "/z"),)))

    def test_duplicate_destination_rejected(self):
        layout = build_swap_tree()
        with self.assertRaises(ReplayError):
            apply_commit(layout, Commit("c", 1, (Move("/A", "/z"), Move("/B", "/z"))))

    def test_duplicate_source_rejected(self):
        layout = build_swap_tree()
        with self.assertRaises(ReplayError):
            apply_commit(layout, Commit("c", 1, (Move("/A", "/p"), Move("/A", "/q"))))

    def test_occupied_destination_rejected_when_not_moving(self):
        layout = build_swap_tree()
        with self.assertRaises(ReplayError):
            apply_commit(layout, Commit("c", 1, (Move("/A", "/B"),)))

    def test_root_not_movable(self):
        layout = build_swap_tree()
        with self.assertRaises(ReplayError):
            apply_commit(layout, Commit("c", 1, (Move("/", "/z"),)))

    def test_empty_commit_is_identity(self):
        layout = build_swap_tree()
        self.assertIs(apply_commit(layout, Commit("c", 1, ())), layout)

    def test_plan_resolves_against_pre_commit(self):
        layout = build_swap_tree()
        moves = (Move("/A", "/B"), Move("/B", "/A"))
        plans = plan_commit(layout, Commit("c", 1, moves))
        self.assertEqual({p.source_key for p in plans}, {("A", "root"), ("B", "root")})
        self.assertEqual({p.target_key for p in plans}, {("B", "root"), ("A", "root")})


class RecomputeTests(unittest.TestCase):
    def test_label_recomputed_from_scratch_not_incrementally(self):
        # A directory's policy/label is fixed; moving a file to a new parent
        # must yield the same label the tree alone predicts, not a tweak of the
        # old one.
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("pub", "pub", "root", "default", "public"),
                ListDir("deep", "deep", "pub", "inherit", "confidential"),
            ],
            files=[(ListFile("f"), "a.txt", "pub")],
        )
        self.assertEqual(layout.resolve("f", SPACE).label, "public")
        after = apply_commit(layout, Commit("c", 1, (Move("/pub/a.txt", "/pub/deep/a.txt"),)))
        self.assertEqual(after.resolve("f", SPACE).label, "confidential")


class AuthorizationTests(unittest.TestCase):
    def build(self):
        return Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("vault", "vault", "root", "inherit", "secret"),
                ListDir("pub", "pub", "root", "default", "public"),
            ],
            files=[(ListFile("f"), "a.txt", "vault")],
        )

    def test_authorized_downgrade(self):
        auth = Authorization("a1", "file", "f", "public", effective_from=0)
        result = replay(self.build(), SPACE, [Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"),))], [auth])
        change = result.audits[0].files[0]
        self.assertEqual(change.direction, "downgrade")
        self.assertTrue(change.authorized)
        self.assertEqual(change.authorized_by, ("a1",))
        self.assertEqual(result.audits[0].violations, ())

    def test_unauthorized_downgrade_is_violation(self):
        result = replay(self.build(), SPACE, [Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"),))])
        change = result.audits[0].files[0]
        self.assertEqual(change.direction, "downgrade")
        self.assertFalse(change.authorized)
        self.assertEqual([f.file_id for f in result.audits[0].violations], ["f"])

    def test_authorization_min_label_floor(self):
        # permission only down to 'internal'; the result is 'public' (weaker)
        auth = Authorization("a1", "file", "f", "internal", effective_from=0)
        result = replay(self.build(), SPACE, [Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"),))], [auth])
        self.assertFalse(result.audits[0].files[0].authorized)

    def test_authorization_for_other_file_does_not_cover(self):
        auth = Authorization("a1", "file", "other", "public", effective_from=0)
        result = replay(self.build(), SPACE, [Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"),))], [auth])
        self.assertFalse(result.audits[0].files[0].authorized)

    def test_dir_scoped_authorization_covers_descendants(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("vault", "vault", "root", "inherit", "secret"),
                ListDir("pub", "pub", "root", "default", "public"),
            ],
            files=[(ListFile("g1"), "a.txt", "vault"), (ListFile("g2"), "b.txt", "vault")],
        )
        auth = Authorization("da", "dir", "pub", "public", effective_from=0)
        commit = Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"), Move("/vault/b.txt", "/pub/b.txt")))
        result = replay(layout, SPACE, [commit], [auth])
        self.assertEqual(len(result.audits[0].authorized_downgrades), 2)

    def test_upgrade_needs_no_authorization(self):
        layout = Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("pub", "pub", "root", "default", "public"),
                ListDir("vault", "vault", "root", "inherit", "secret"),
            ],
            files=[(ListFile("f"), "a.txt", "pub")],
        )
        result = replay(layout, SPACE, [Commit("c", 1, (Move("/pub/a.txt", "/vault/a.txt"),))])
        change = result.audits[0].files[0]
        self.assertEqual(change.direction, "upgrade")
        self.assertFalse(change.auth_required)
        self.assertTrue(change.authorized)

    def test_window_bounds(self):
        auth = Authorization("a1", "file", "f", "public", effective_from=2, revoked_at=5)
        self.assertFalse(auth.effective_at(1))
        self.assertTrue(auth.effective_at(2))
        self.assertTrue(auth.effective_at(4))
        # revoked_at is exclusive: at t=5 it is no longer in force
        self.assertFalse(auth.effective_at(5))

    def test_open_ended_window(self):
        auth = Authorization("a1", "file", "f", "public")
        self.assertTrue(auth.effective_at(0))
        self.assertTrue(auth.effective_at(10**9))

    def test_strict_mode_raises(self):
        with self.assertRaises(UnauthorizedDowngradeError):
            replay(
                self.build(), SPACE,
                [Commit("c", 1, (Move("/vault/a.txt", "/pub/a.txt"),))],
                strict=True,
            )


class TimeHistoryTests(unittest.TestCase):
    def build(self):
        return Layout.build(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("vault", "vault", "root", "inherit", "secret"),
                ListDir("pub", "pub", "root", "default", "public"),
            ],
            files=[(ListFile("f1"), "a.txt", "vault"), (ListFile("f2"), "b.txt", "vault")],
        )

    def test_commits_must_not_go_back_in_time(self):
        layout = self.build()
        with self.assertRaises(ReplayError):
            replay(layout, SPACE, [Commit("c1", 5, ()), Commit("c2", 3, ())])

    def test_label_at_uses_last_commit_not_after(self):
        layout = self.build()
        c1 = Commit("c1", 1, (Move("/vault/a.txt", "/pub/a.txt"),))
        auth = Authorization("a1", "file", "f1", "public", effective_from=0)
        result = replay(layout, SPACE, [c1], [auth])
        self.assertEqual(result.label_at("f1", 0), "secret")   # before the move
        self.assertEqual(result.label_at("f1", 1), "public")   # at/after the move

    def test_revocation_does_not_rewrite_earlier_audit(self):
        layout = self.build()
        # f1 downgraded while auth is valid; f2 downgraded after revocation.
        c1 = Commit("c1", 1, (Move("/vault/a.txt", "/pub/a.txt"),))
        c2 = Commit("c2", 10, (Move("/vault/b.txt", "/pub/b.txt"),))
        auth = Authorization("a1", "file", "f1", "public", effective_from=0, revoked_at=5)
        result = replay(layout, SPACE, [c1, c2], [auth])

        # c1's audit stays authorized forever
        self.assertEqual(result.audit_at(1).violations, ())
        self.assertEqual([f.file_id for f in result.audit_at(1).authorized_downgrades], ["f1"])
        # querying history in the past returns the frozen audit, not a recompute
        self.assertIs(result.audit_at(2), result.audit_at(1))
        self.assertEqual(result.audit_at(2).violations, ())

        # c2 happened after revocation and is a violation
        self.assertEqual([f.file_id for f in result.audit_at(10).violations], ["f2"])

        # labels themselves remain time-correct
        self.assertEqual(result.label_at("f2", 5), "secret")
        self.assertEqual(result.label_at("f2", 10), "public")

    def test_audit_at_before_any_commit_is_none(self):
        layout = self.build()
        result = replay(layout, SPACE, [Commit("c1", 5, ())])
        self.assertIsNone(result.audit_at(0))
        self.assertEqual(result.audit_at(5).commit_id, "c1")


if __name__ == "__main__":
    unittest.main()
