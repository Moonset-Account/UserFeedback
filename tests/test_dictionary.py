"""Tests for the dictionary layer: NULL semantics, dedup, ordering."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from columnar import NULL, GlobalDictionary, LocalDictionary, is_null, sort_key


class TestNullSentinel(unittest.TestCase):
    def test_null_is_singleton(self):
        self.assertIs(NULL, type(NULL)())

    def test_null_distinct_from_empty_string(self):
        self.assertNotEqual(NULL, "")
        self.assertFalse(NULL == "")
        self.assertTrue(NULL != "")
        self.assertTrue(is_null(NULL))
        self.assertFalse(is_null(""))

    def test_null_hashable_and_stable_in_sets(self):
        self.assertEqual(len({NULL, NULL, ""}), 2)


class TestLocalDictionary(unittest.TestCase):
    def test_encounter_order_codes(self):
        d = LocalDictionary(["b", "a", "b", NULL, ""])
        self.assertEqual([d.encode("b"), d.encode("a"), d.encode(NULL), d.encode("")],
                         [0, 1, 2, 3])

    def test_duplicate_value_reuses_code(self):
        d = LocalDictionary(["x"])
        self.assertEqual(d.encode("x"), d.encode("x"))

    def test_null_and_empty_get_different_codes(self):
        d = LocalDictionary([NULL, ""])
        self.assertNotEqual(d.encode(NULL), d.encode(""))
        self.assertIs(d.decode(d.encode(NULL)), NULL)
        self.assertEqual(d.decode(d.encode("")), "")

    def test_roundtrip(self):
        values = ["delta", NULL, "", "alpha", 7]
        d = LocalDictionary(values)
        for i, v in enumerate(values):
            self.assertEqual(d.decode(i), v)


class TestGlobalDictionary(unittest.TestCase):
    def test_same_logical_value_single_code(self):
        g = GlobalDictionary(["a", "b", "a", "a", "b"])
        self.assertEqual(len(g), 2)
        self.assertEqual(g.encode("a"), g.encode("a"))

    def test_codes_sorted_by_logical_value(self):
        g = GlobalDictionary(["b", NULL, "a", "", 3, 1])
        # NULL < numbers < strings; "" is an ordinary (empty) string.
        self.assertEqual(g.values, (NULL, 1, 3, "", "a", "b"))
        self.assertEqual([g.encode(v) for v in g.values], list(range(len(g))))

    def test_null_and_empty_distinct_codes(self):
        g = GlobalDictionary(["", NULL])
        self.assertNotEqual(g.encode(NULL), g.encode(""))
        self.assertIs(g.decode(g.encode(NULL)), NULL)
        self.assertEqual(g.decode(g.encode("")), "")

    def test_sort_key_rejects_bool(self):
        with self.assertRaises(TypeError):
            sort_key(True)


if __name__ == "__main__":
    unittest.main()
