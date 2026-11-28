import unittest

from stackplan import (
    CALLBACK,
    NORMAL,
    TAIL,
    CallSpec,
    Description,
    InvalidDescriptionError,
    make_description,
)


class DescriptionValidationTests(unittest.TestCase):
    def test_tuple_mapping_is_expanded(self):
        desc = make_description(
            {
                "work": ("normal", 512),
                "loop": ("tail", 256),
                "dispatch": (CALLBACK, 128, ("fast", "slow")),
            },
            max_depth=4,
        )
        self.assertEqual(desc.site("work").kind, NORMAL)
        self.assertEqual(desc.site("loop").frame_size, 256)
        self.assertEqual(desc.site("dispatch#fast").frame_size, 128)
        self.assertEqual(desc.site("dispatch#slow").name, "dispatch#slow")
        self.assertEqual(desc.max_depth, 4)

    def test_call_spec_sequence_constructor(self):
        desc = make_description(
            [CallSpec("a", NORMAL, 16), CallSpec("b", TAIL, 24)],
            max_depth=2,
        )
        self.assertEqual(desc.site("b").frame_size, 24)

    def test_duplicate_spec_objects_are_rejected(self):
        with self.assertRaises(InvalidDescriptionError):
            make_description([CallSpec("a", NORMAL, 16), CallSpec("a", NORMAL, 16)])

    def test_unknown_kind_rejected(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"a": CallSpec("a", "weird", 8)})

    def test_zero_and_negative_frame_sizes_rejected(self):
        for size in (0, -1):
            with self.subTest(size=size):
                with self.assertRaises(InvalidDescriptionError):
                    Description({"a": CallSpec("a", NORMAL, size)})

    def test_bool_frame_size_rejected(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"a": CallSpec("a", NORMAL, True)})

    def test_non_positive_max_depth_rejected(self):
        for depth in (0, -3):
            with self.subTest(depth=depth):
                with self.assertRaises(InvalidDescriptionError):
                    Description({"a": CallSpec("a", NORMAL, 8)}, max_depth=depth)

    def test_empty_description_rejected(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({})

    def test_callback_needs_branches(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"cb": CallSpec("cb", CALLBACK, 64)})

    def test_non_callback_must_not_have_branches(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"f": CallSpec("f", NORMAL, 64, ("x",))})

    def test_duplicate_branches_rejected(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"cb": CallSpec("cb", CALLBACK, 64, ("x", "x"))})

    def test_name_mismatch_rejected(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"registered": CallSpec("other", NORMAL, 64)})

    def test_reserved_separator_rejected(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"a#b": CallSpec("a#b", NORMAL, 8)})
        with self.assertRaises(InvalidDescriptionError):
            Description({"cb": CallSpec("cb", CALLBACK, 8, ("x#y",))})

    def test_unknown_site_lookup(self):
        desc = make_description({"a": ("normal", 8)})
        with self.assertRaises(InvalidDescriptionError):
            desc.site("missing")

    def test_unknown_branch_lookup(self):
        desc = make_description({"cb": ("callback", 8, ("one", "two"))})
        with self.assertRaises(InvalidDescriptionError):
            desc.site("cb").branch("three")

    def test_branch_lookup_on_normal_call(self):
        desc = make_description({"a": ("normal", 8)})
        with self.assertRaises(InvalidDescriptionError):
            desc.site("a").branch("any")

    def test_callback_scope_validated(self):
        with self.assertRaises(InvalidDescriptionError):
            Description({"a": CallSpec("a", NORMAL, 8)}, callback_scope="loose")

    def test_group_of(self):
        desc = make_description({"cb": ("callback", 8, ("x",)), "f": ("normal", 8)})
        self.assertEqual(desc.group_of("cb#x"), "cb")
        self.assertIsNone(desc.group_of("f"))


if __name__ == "__main__":
    unittest.main()
