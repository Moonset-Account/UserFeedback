import unittest

import helpers  # noqa: F401  (sys.path bootstrap for python -I)
from balance import Engine, IntegerInterval, concat
from balance.interval import EMPTY_INTERVAL
from helpers import brute_apply, make_rows


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.a = make_rows(30, seed=1)
        self.b = make_rows(17, seed=2)
        self.engine = Engine({"alpha": self.a, "beta": self.b})

    def test_partitions_are_independent(self):
        self.assertEqual(sorted(self.engine.partitions()), ["alpha", "beta"])
        self.assertEqual(self.engine.partition("alpha").size, 30)
        self.assertEqual(self.engine.partition("beta").size, 17)

    def test_create_and_unknown_partition(self):
        self.engine.create_partition("gamma", make_rows(5, seed=3))
        self.assertIn("gamma", self.engine.partitions())
        with self.assertRaises(KeyError):
            self.engine.create_partition("alpha")
        with self.assertRaises(KeyError):
            self.engine.partition("missing")

    def test_apply_and_reverse_pass_through(self):
        for x in (-50, 0, 50, 10**60):
            self.assertEqual(
                self.engine.apply("alpha", x),
                brute_apply(self.a, x),
            )
        iv = self.engine.reverse_lookup(
            "beta", -3, 3, domain=IntegerInterval(-80, 80)
        )
        # Cross-check every reported start exhaustively.
        if iv is EMPTY_INTERVAL:
            for x in range(-80, 81):
                self.assertFalse(-3 <= brute_apply(self.b, x) <= 3)
        else:
            for x in range(iv.lo, iv.hi + 1):
                self.assertTrue(-3 <= brute_apply(self.b, x) <= 3)

    def test_update_record_reports_path_and_keeps_other_partition(self):
        beta_root_before = self.engine.partition("beta").root_summary()
        leaf, path = self.engine.update_record(
            "alpha", 4, {"op": "reset", "c": 0, "lo": -9, "hi": 9}
        )
        self.a[4] = {"op": "reset", "c": 0, "lo": -9, "hi": 9}
        self.assertEqual(leaf, self.engine.partition("alpha").capacity + 4)
        self.assertEqual(path[-1], 1)
        self.assertEqual(
            self.engine.apply("alpha", 17), brute_apply(self.a, 17)
        )
        # Sibling partition summary must be untouched.
        self.assertEqual(
            self.engine.partition("beta").root_summary(), beta_root_before
        )

    def test_counters_scope_to_merges_after_build(self):
        tree = self.engine.partition("alpha")
        self.assertEqual(tree.merge_count, 0)
        self.engine.update_record("alpha", 0, make_rows(1, seed=9)[0])
        self.assertGreater(tree.merge_count, 0)
        self.engine.reset_counters()
        self.assertEqual(tree.merge_count, 0)


if __name__ == "__main__":
    unittest.main()
