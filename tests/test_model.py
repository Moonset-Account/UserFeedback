"""Tests for the layout model and path-based label resolution."""

import unittest

from labelreplay.errors import ReplayError
from labelreplay.labels import LabelSpace
from labelreplay.model import Layout, ListDir, ListFile


SPACE = LabelSpace(["public", "internal", "confidential", "secret"])


def tree(**kw):
    return Layout.build(**kw)


class ResolutionTests(unittest.TestCase):
    def test_unlabelled_file_inherits_inherit_policy(self):
        layout = tree(
            root_id="root", root_policy="default", root_label="public",
            dirs=[ListDir("d", "eng", "root", "inherit", "confidential")],
            files=[(ListFile("f"), "a.txt", "d")],
        )
        self.assertEqual(layout.resolve("f", SPACE).label, "confidential")

    def test_inherit_is_a_floor_not_a_cap(self):
        # payload declares something stronger than the inherit directory
        layout = tree(
            root_id="root", root_policy="default", root_label="public",
            dirs=[ListDir("d", "eng", "root", "inherit", "internal")],
            files=[(ListFile("f", "secret"), "a.txt", "d")],
        )
        self.assertEqual(layout.resolve("f", SPACE).label, "secret")

    def test_inherit_forces_down_even_when_child_label_is_weaker(self):
        layout = tree(
            root_id="root", root_policy="default", root_label="public",
            dirs=[ListDir("d", "eng", "root", "inherit", "confidential")],
            files=[(ListFile("f", "public"), "a.txt", "d")],
        )
        self.assertEqual(layout.resolve("f", SPACE).label, "confidential")

    def test_default_policy_seeds_unlabelled_only(self):
        layout = tree(
            root_id="root", root_policy="default", root_label="secret",
            dirs=[ListDir("d", "sandbox", "root", "default", "public")],
            files=[
                (ListFile("f1"), "a.txt", "d"),
                (ListFile("f2", "secret"), "b.txt", "d"),
            ],
        )
        self.assertEqual(layout.resolve("f1", SPACE).label, "public")
        self.assertEqual(layout.resolve("f2", SPACE).label, "secret")

    def test_default_does_not_bind_when_nearer_label_exists(self):
        # stronger payload keeps its label; default directory never weakens it
        layout = tree(
            root_id="root", root_policy="default", root_label="secret",
            dirs=[ListDir("d", "sandbox", "root", "default", "public")],
            files=[(ListFile("f", "secret"), "a.txt", "d")],
        )
        resolved = layout.resolve("f", SPACE)
        self.assertEqual(resolved.label, "secret")
        # the default clause is present but non-binding
        default_terms = [t for t in resolved.terms if t.kind == "default"]
        self.assertTrue(default_terms)
        self.assertFalse(any(t.binding for t in default_terms))

    def test_nearer_default_beats_farther_default(self):
        layout = tree(
            root_id="root", root_policy="default", root_label="secret",
            dirs=[
                ListDir("outer", "outer", "root", "default", "internal"),
                ListDir("inner", "inner", "outer", "default", "public"),
            ],
            files=[(ListFile("f"), "a.txt", "inner")],
        )
        self.assertEqual(layout.resolve("f", SPACE).label, "public")

    def test_root_default_seeds_only_unlabelled(self):
        layout = tree(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[],
            files=[
                (ListFile("f1"), "a.txt", "root"),
                (ListFile("f2", "public"), "b.txt", "root"),
            ],
        )
        self.assertEqual(layout.resolve("f1", SPACE).label, "internal")
        self.assertEqual(layout.resolve("f2", SPACE).label, "public")

    def test_no_labels_yields_none(self):
        layout = tree(
            root_id="root", root_policy="default", root_label=None,
            dirs=[ListDir("d", "eng", "root", "inherit", None)],
            files=[(ListFile("f"), "a.txt", "d")],
        )
        self.assertIsNone(layout.resolve("f", SPACE).label)

    def test_unlabelled_is_weaker_than_everything(self):
        layout = tree(
            root_id="root", root_policy="default", root_label=None,
            dirs=[ListDir("d", "eng", "root", "default", "public")],
            files=[(ListFile("f"), "a.txt", "d")],
        )
        # default seeds because payload unlabelled
        self.assertEqual(layout.resolve("f", SPACE).label, "public")

    def test_unknown_label_in_tree_rejected_on_resolve(self):
        layout = tree(
            root_id="root", root_policy="default", root_label="nope",
            dirs=[], files=[(ListFile("f"), "a.txt", "root")],
        )
        with self.assertRaises(Exception):
            layout.resolve("f", SPACE)


class PathTests(unittest.TestCase):
    def setUp(self):
        self.layout = tree(
            root_id="root", root_policy="default", root_label="internal",
            dirs=[
                ListDir("a", "A", "root", "inherit", "secret"),
                ListDir("ab", "B", "a", "default", "public"),
            ],
            files=[(ListFile("f"), "k.txt", "ab")],
        )

    def test_paths(self):
        self.assertEqual(self.layout.abs_name("a"), "/A")
        self.assertEqual(self.layout.abs_name("ab"), "/A/B")
        self.assertEqual(self.layout.abs_name_of_entry(("k.txt", "ab")), "/A/B/k.txt")

    def test_resolve_paths(self):
        self.assertEqual(self.layout.resolve_dir_path("/A/B"), "ab")
        kind, ident, key = self.layout.resolve_entry_path("/A/B/k.txt")
        self.assertEqual((kind, ident), ("file", "f"))
        self.assertEqual(key, ("k.txt", "ab"))

    def test_bad_paths(self):
        with self.assertRaises(ReplayError):
            self.layout.resolve_dir_path("/A/missing")
        with self.assertRaises(ReplayError):
            self.layout.resolve_entry_path("/A/B/k.txt/extra")
        with self.assertRaises(ReplayError):
            self.layout.resolve_dir_path("relative")
        with self.assertRaises(ReplayError):
            self.layout.resolve_dir_path("/A/../B")
        # "/" is the root directory itself, which is a valid directory target
        self.assertEqual(self.layout.resolve_dir_path("/"), "root")
        # ... but the root is not a movable entry
        with self.assertRaises(ReplayError):
            self.layout.resolve_entry_path("/")
        with self.assertRaises(ReplayError):
            self.layout.resolve_dir_path("relative")

    def test_parent_chain(self):
        self.assertEqual(self.layout.parent_chain("ab"), ["ab", "a", "root"])
        self.assertEqual(self.layout.parent_chain("root"), ["root"])


class ValidationTests(unittest.TestCase):
    def test_unknown_parent_rejected(self):
        with self.assertRaises(ReplayError):
            tree(
                root_id="root", root_policy="default", root_label=None,
                dirs=[ListDir("d", "d", "ghost", "default", None)],
                files=[],
            )

    def test_cycle_rejected(self):
        # a -> b, b -> a ; build order independent
        with self.assertRaises(ReplayError):
            tree(
                root_id="root", root_policy="default", root_label=None,
                dirs=[
                    ListDir("a", "a", "b", "default", None),
                    ListDir("b", "b", "a", "default", None),
                ],
                files=[],
            )

    def test_duplicate_entry_rejected(self):
        with self.assertRaises(ReplayError):
            tree(
                root_id="root", root_policy="default", root_label=None,
                dirs=[ListDir("d1", "x", "root", "default", None),
                      ListDir("d2", "x", "root", "default", None)],
                files=[],
            )

    def test_duplicate_file_identity_rejected(self):
        with self.assertRaises(ReplayError):
            tree(
                root_id="root", root_policy="default", root_label=None,
                dirs=[ListDir("d", "d", "root", "default", None)],
                files=[(ListFile("f"), "a.txt", "d"), (ListFile("f"), "b.txt", "d")],
            )

    def test_root_cannot_be_listed_dir(self):
        with self.assertRaises(ReplayError):
            tree(
                root_id="root", root_policy="default", root_label=None,
                dirs=[ListDir("root", "root", "root", "default", None)],
                files=[],
            )

    def test_policy_token_validation(self):
        with self.assertRaises(ReplayError):
            ListDir("d", "d", "root", "sometimes", None)


if __name__ == "__main__":
    unittest.main()
