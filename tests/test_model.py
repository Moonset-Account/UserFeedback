import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from secure_update.model import (  # noqa: E402
    ALLOW_DIGESTS,
    ALLOW_ISSUERS,
    APPEND,
    REPLACE,
    REVOKED_DIGESTS,
    REVOKED_ISSUERS,
    DatabaseState,
    EntrySet,
    Image,
    Package,
)


class EntrySetTests(unittest.TestCase):
    def test_deduplicates_while_preserving_order(self):
        entries = EntrySet(["b", "a", "b", "c", "a"])
        self.assertEqual(entries.items, ("b", "a", "c"))
        self.assertEqual(len(entries), 3)
        self.assertIn("a", entries)
        self.assertNotIn("z", entries)

    def test_union_difference_and_immutability(self):
        left = EntrySet(["a", "b"])
        right = EntrySet(["b", "c"])
        self.assertEqual(left.union(right), EntrySet(["a", "b", "c"]))
        self.assertEqual(
            left.union(right).difference(EntrySet(["b"])),
            EntrySet(["a", "c"]),
        )
        # Original objects are not mutated.
        self.assertEqual(left, EntrySet(["a", "b"]))

    def test_empty_set(self):
        self.assertEqual(EntrySet().items, ())
        self.assertEqual(len(EntrySet()), 0)


class ImageAndPackageTests(unittest.TestCase):
    def test_image_normalizes_unique_issuers(self):
        image = Image("d1", signed_by=("iss-a", "iss-b", "iss-a"))
        self.assertEqual(image.signed_by, ("iss-a", "iss-b"))

    def test_image_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            Image("")
        with self.assertRaises(ValueError):
            Image("d", role="bogus")
        with self.assertRaises(ValueError):
            Image("d", signed_by=("", "iss"))

    def test_package_validation(self):
        with self.assertRaises(ValueError):
            Package("p", ALLOW_DIGESTS, APPEND, EntrySet())
        with self.assertRaises(ValueError):
            Package("p", "bogus", REPLACE, EntrySet(["x"]))
        with self.assertRaises(ValueError):
            Package("p", ALLOW_DIGESTS, "bogus", EntrySet(["x"]))
        with self.assertRaises(ValueError):
            Package("p", ALLOW_DIGESTS, APPEND, EntrySet(["x"]), depends_on=("p",))
        with self.assertRaises(ValueError):
            Package("p", ALLOW_DIGESTS, REPLACE, ["not", "an", "entryset"])

    def test_dependency_order_is_preserved_and_deduplicated(self):
        package = Package(
            "p",
            REVOKED_DIGESTS,
            APPEND,
            EntrySet(["d"]),
            depends_on=("a", "b", "a"),
        )
        self.assertEqual(package.depends_on, ("a", "b"))


class DatabaseStateTests(unittest.TestCase):
    def setUp(self):
        self.state = DatabaseState(
            allow_digests=EntrySet(["d1"]),
            allow_issuers=EntrySet(["iss-a"]),
            revoked_digests=EntrySet(["old"]),
            revoked_issuers=EntrySet(["iss-bad"]),
        )

    def test_append_touches_only_target_database(self):
        package = Package(
            "add", REVOKED_DIGESTS, APPEND, EntrySet(["d9"])
        )
        new_state = self.state.apply(package)
        self.assertEqual(
            new_state.revoked_digests, EntrySet(["old", "d9"])
        )
        # Every other database is untouched.
        self.assertEqual(new_state.allow_digests, self.state.allow_digests)
        self.assertEqual(new_state.allow_issuers, self.state.allow_issuers)
        self.assertEqual(
            new_state.revoked_issuers, self.state.revoked_issuers
        )
        # The prior snapshot is immutable.
        self.assertEqual(self.state.revoked_digests, EntrySet(["old"]))

    def test_replace_is_atomic_and_can_wipe(self):
        package = Package(
            "wipe", ALLOW_ISSUERS, REPLACE, EntrySet(["iss-new"])
        )
        new_state = self.state.apply(package)
        self.assertEqual(new_state.allow_issuers, EntrySet(["iss-new"]))
        self.assertEqual(new_state.allow_digests, EntrySet(["d1"]))

        wipe = Package("empty", ALLOW_DIGESTS, REPLACE, EntrySet())
        wiped = self.state.apply(wipe)
        self.assertEqual(wiped.allow_digests, EntrySet())
        self.assertEqual(len(wiped.allow_digests), 0)

    def test_as_dict_covers_all_targets(self):
        as_dict = self.state.as_dict()
        self.assertEqual(
            set(as_dict),
            {
                ALLOW_DIGESTS,
                ALLOW_ISSUERS,
                REVOKED_DIGESTS,
                REVOKED_ISSUERS,
            },
        )


if __name__ == "__main__":
    unittest.main()
