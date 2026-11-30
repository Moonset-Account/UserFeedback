"""Tests for confidentiality-label ordering."""

import unittest

from labelreplay.labels import LabelSpace
from labelreplay.errors import LabelError


class LabelSpaceTests(unittest.TestCase):
    def setUp(self):
        self.space = LabelSpace(["public", "internal", "confidential", "secret"])

    def test_order_and_rank(self):
        self.assertEqual(self.space.rank("public"), 0)
        self.assertEqual(self.space.rank("secret"), 3)
        self.assertTrue(self.space.stronger("secret", "public"))
        self.assertFalse(self.space.stronger("public", "secret"))
        self.assertEqual(self.space.max("public", "internal"), "internal")
        self.assertEqual(self.space.max("secret", "internal"), "secret")
        self.assertEqual(self.space.max(None, "confidential"), "confidential")

    def test_direction(self):
        self.assertEqual(self.space.direction("public", "public"), "none")
        self.assertEqual(self.space.direction("public", "secret"), "upgrade")
        self.assertEqual(self.space.direction("secret", "public"), "downgrade")
        # unlabelled is weaker than everything
        self.assertEqual(self.space.direction(None, "public"), "upgrade")
        self.assertEqual(self.space.direction("public", None), "downgrade")
        self.assertEqual(self.space.direction(None, None), "none")

    def test_unknown_label_rejected(self):
        with self.assertRaises(LabelError):
            self.space.check("topsecret")
        with self.assertRaises(LabelError):
            self.space.rank("")

    def test_duplicate_or_empty_space_rejected(self):
        with self.assertRaises(LabelError):
            LabelSpace(["public", "public"])
        with self.assertRaises(LabelError):
            LabelSpace([])
        with self.assertRaises(LabelError):
            LabelSpace(["public", " "])

    def test_iteration_and_equality(self):
        self.assertEqual(list(self.space), ["public", "internal", "confidential", "secret"])
        self.assertEqual(self.space, LabelSpace(list(self.space.names)))
        self.assertNotEqual(self.space, LabelSpace(["public", "secret"]))


if __name__ == "__main__":
    unittest.main()
