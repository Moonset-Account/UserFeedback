"""Additional boundary and interleaving cases required by the task:
entry labeling rules, absent common parent during a merge, half-open
exception spans, and three-way overlap ordering."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stackmap import Program, analyze_program, verify_dict
from stackmap.errors import ProgramSpecError
from stackmap.types import TypeHierarchy
from support import (
    FNFE,
    THROWABLE,
    call,
    goto,
    iconst,
    ifeq,
    make_program,
    newref,
    range_,
    ret,
    stack_names,
)


class TestEntryRules(unittest.TestCase):
    def test_explicit_entry_must_be_first_instruction_label(self):
        spec = {
            "entry": "later",
            "blocks": {
                "first": [{"op": "ret"}],
                "later": [{"op": "ret"}],
            },
        }
        with self.assertRaises(ProgramSpecError):
            Program.from_spec(spec)

    def test_default_entry_is_first_block(self):
        program = make_program({
            "first": [ret()],
            "second": [ret()],
        })
        self.assertEqual(program.entry, "first")
        result = analyze_program(program)
        self.assertEqual(result.reachable, ["first"])  # no edge to second


class TestHierarchyEdgeCases(unittest.TestCase):
    def test_disconnected_roots_at_merge_record_conflict_not_crash(self):
        h = TypeHierarchy({"root_a": None, "root_b": None}, strict_tree=False)
        program = make_program({
            "entry": [iconst(0), ifeq("then"), newref("root_a"), goto("merge")],
            "then": [newref("root_b"), goto("merge")],
            "merge": [ret()],
        }, hierarchy=h)
        result = analyze_program(program)
        self.assertFalse(result.ok)
        self.assertTrue(
            any(c.kind == "reference_type_conflict" for c in result.conflicts),
            [c.kind for c in result.conflicts],
        )
        # The conflict still carries path evidence.
        c = result.conflicts[0]
        self.assertTrue(c.path)
        self.assertEqual(c.path[0].block, "entry")


class TestRangeBoundaries(unittest.TestCase):
    def test_range_end_is_exclusive(self):
        # The range [inside, outside) protects the call in `inside` but NOT
        # the call in the block named by `end` (`outside`).
        program = make_program({
            "entry": [goto("inside")],
            "inside": [call(args=[], throws=FNFE)],
            "outside": [call(args=[], throws=FNFE), ret()],
            "h": [ret()],
        }, handlers=[range_("inside", "outside", "h", catch=THROWABLE)])
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        # Only the inside call has an exception edge to h.  h is reachable,
        # and the outside block is reached by normal fall-through.
        self.assertIn("h", result.maps)
        self.assertIn("outside", result.maps)
        self.assertEqual(stack_names(result.maps["h"]),
                         ["java/io/FileNotFoundException"])

    def test_three_overlapping_ranges_select_first_that_matches_type(self):
        handlers = [
            range_("tryb", "after", "h1", catch="java/lang/RuntimeException"),
            range_("tryb", "after", "h2", catch=THROWABLE),
            range_("tryb", "after", "h3", catch="java/io/Exception"),
        ]
        program = make_program({
            "tryb": [call(args=[], throws=FNFE)],
            "after": [ret()],
            "h1": [ret()],
            "h2": [ret()],
            "h3": [ret()],
        }, handlers=handlers)
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        # R1 does not match FNFE (RuntimeException branch); R2 matches and is
        # declared before R3, so h2 wins even though R3 also matches.
        self.assertIn("h2", result.maps)
        self.assertNotIn("h1", result.maps)
        self.assertNotIn("h3", result.maps)

    def test_dict_two_root_tree_is_rejected_as_spec_error(self):
        # The dict/JSON schema promises a single inheritance tree; two roots
        # are rejected at input normalization with a clear spec error.
        spec = {
            "hierarchy": {"root_a": None, "root_b": None},
            "blocks": {"entry": [{"op": "return"}]},
        }
        report = verify_dict(spec)
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"]["kind"], "program_spec_error")
        self.assertIn("single tree", report["error"]["message"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
