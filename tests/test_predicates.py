import unittest

from config_preflight.predicates import parse_when


class PredicateTests(unittest.TestCase):
    def test_mapping_is_conjunction(self):
        predicate = parse_when({"a": True, "b": False}, ["a", "b"])
        self.assertTrue(predicate.matches({"a": True, "b": False}))
        self.assertFalse(predicate.matches({"a": True, "b": True}))
        self.assertFalse(predicate.matches({"a": False, "b": False}))

    def test_nested_all_any_not(self):
        raw = {"any": [{"all": [{"switch": "a", "value": True}, {"switch": "b", "value": True}]}, {"not": {"switch": "c"}}]}
        predicate = parse_when(raw, ["a", "b", "c"])
        self.assertTrue(predicate.matches({"a": True, "b": True, "c": True}))
        self.assertTrue(predicate.matches({"a": False, "b": False, "c": False}))
        self.assertFalse(predicate.matches({"a": False, "b": False, "c": True}))

    def test_safe_boolean_expression(self):
        predicate = parse_when("a and (not b or c)", ["a", "b", "c"])
        self.assertTrue(predicate.matches({"a": True, "b": False, "c": False}))
        self.assertTrue(predicate.matches({"a": True, "b": True, "c": True}))
        self.assertFalse(predicate.matches({"a": True, "b": True, "c": False}))
        self.assertFalse(predicate.matches({"a": False, "b": False, "c": True}))

    def test_unknown_switch_and_unsafe_expression_rejected(self):
        with self.assertRaises(ValueError):
            parse_when({"missing": True}, ["a"])
        with self.assertRaises(ValueError):
            parse_when("__import__('os')", ["a"])
        with self.assertRaises(ValueError):
            parse_when("a + 1", ["a"])


if __name__ == "__main__":
    unittest.main()
