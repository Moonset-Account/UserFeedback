"""Merge rules at block joins: equal stack height, nearest common parent for
references, and all-paths definite assignment for local slots."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stackmap import analyze_program, verify
from support import (
    ABSTRACT_LIST,
    ARRAY_LIST,
    INT,
    LINKED_LIST,
    OBJECT,
    WIDGET,
    aload,
    areturn,
    astore,
    call,
    iconst,
    ifeq,
    iadd,
    iload,
    ireturn,
    istore,
    goto,
    local_int,
    local_ref,
    make_program,
    newref,
    ret,
    stack_names,
    local_specs,
)


class TestStackMerge(unittest.TestCase):
    def test_diamond_reference_join_uses_lca(self):
        program = make_program({
            "entry": [
                iconst(0), ifeq("then"),
                newref(ARRAY_LIST), goto("merge"),
            ],
            "then": [newref(LINKED_LIST), goto("merge")],
            "merge": [
                astore(0), aload(0),
                call(args=[ABSTRACT_LIST]),
                ret(),
            ],
        }, locals=[local_ref(0, ABSTRACT_LIST)])

        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        # Both paths reach `merge` with one reference; the join is the LCA.
        self.assertEqual(stack_names(result.maps["merge"]),
                         ["java/util/AbstractList"])

    def test_merge_height_mismatch_rejected_with_entry_path(self):
        program = make_program({
            "entry": [
                iconst(1), ifeq("then"),
                iconst(1), iconst(2), goto("merge"),
            ],
            "then": [iconst(1), goto("merge")],
            "merge": [ret()],
        })
        result = analyze_program(program)
        self.assertFalse(result.ok)
        height_conflicts = [c for c in result.conflicts
                            if c.kind == "stack_height_mismatch"]
        self.assertEqual(len(height_conflicts), 1)
        c = height_conflicts[0]
        self.assertEqual(c.details["expected_height"], 2)
        self.assertEqual(c.details["actual_height"], 1)
        path_blocks = [step.block for step in c.path]
        self.assertEqual(path_blocks[0], "entry")
        self.assertIn("then", path_blocks)
        self.assertEqual(path_blocks[-1], "merge")
        # The evidence path names the exact edge site (the goto in `then`).
        last_edge_step = c.path[-2]
        self.assertEqual(last_edge_step.block, "then")
        self.assertEqual(last_edge_step.op, "goto")

    def test_merge_int_vs_reference_rejected(self):
        program = make_program({
            "entry": [
                iconst(1), ifeq("then"),
                newref(WIDGET), goto("merge"),
            ],
            "then": [iconst(2), goto("merge")],
            "merge": [ret()],
        })
        result = analyze_program(program)
        self.assertFalse(result.ok)
        c = result.conflicts[0]
        self.assertEqual(c.kind, "reference_type_conflict")
        self.assertEqual(c.block, "merge")
        self.assertEqual(c.details["position"], 0)
        self.assertIn("int", (c.details["type_a"], c.details["type_b"]))
        self.assertIn("com/example/Widget",
                      (c.details["type_a"], c.details["type_b"]))
        self.assertEqual(c.path[0].block, "entry")
        self.assertEqual(c.path[-1].block, "merge")

    def test_same_height_and_type_merges_cleanly(self):
        program = make_program({
            "entry": [iconst(1), ifeq("then"),
                      iconst(2), iconst(3), goto("merge")],
            "then": [iconst(4), iconst(5), goto("merge")],
            "merge": [iadd(), istore(0), iload(0), ireturn()],
        }, locals=[local_int(0)])
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        maps = verify(program)
        # Both paths arrive with two ints; the merge entry map keeps height 2.
        self.assertEqual(stack_names(maps["merge"]), ["int", "int"])


class TestLocalDefiniteAssignment(unittest.TestCase):
    def test_read_before_any_write_rejected_with_path(self):
        program = make_program({"entry": [iload(0), ireturn()]},
                               locals=[local_int(0)])
        result = analyze_program(program)
        self.assertFalse(result.ok)
        c = result.conflicts[0]
        self.assertEqual(c.kind, "local_not_definitely_written")
        self.assertEqual(c.block, "entry")
        self.assertEqual(c.path[-1].op, "iload")
        self.assertEqual(c.details["local_status"], "unwritten")

    def test_one_branch_missing_write_makes_slot_not_definite(self):
        program = make_program({
            "entry": [
                iconst(0), ifeq("then"),
                iconst(5), istore(0), goto("merge"),
            ],
            "then": [goto("merge")],  # slot 0 never written on this path
            "merge": [iload(0), ireturn()],
        }, locals=[local_int(0)])
        result = analyze_program(program)
        self.assertFalse(result.ok)
        c = next(c for c in result.conflicts
                 if c.kind == "local_not_definitely_written")
        self.assertEqual(c.block, "merge")
        self.assertEqual(c.details["local_status"], "mixed")
        path_blocks = [s.block for s in c.path]
        self.assertEqual(path_blocks[0], "entry")
        self.assertEqual(path_blocks[-1], "merge")
        # Evidence names the specific non-writing incoming edge (then->merge).
        self.assertIn("then", path_blocks)
        self.assertTrue(
            any(s.block == "then" and s.op == "goto" for s in c.path),
            msg=[(s.block, s.op, s.via) for s in c.path],
        )
        self.assertEqual(c.path[-1].op, "iload")

    def test_both_branches_write_joins_types_via_lca(self):
        program = make_program({
            "entry": [
                iconst(0), ifeq("then"),
                newref(ARRAY_LIST), astore(0), goto("merge"),
            ],
            "then": [newref(LINKED_LIST), astore(0), goto("merge")],
            "merge": [aload(0), call(args=[ABSTRACT_LIST]), ret()],
        }, locals=[local_ref(0, ABSTRACT_LIST)])
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertEqual(local_specs(result.maps["merge"]),
                         [("written", "java/util/AbstractList")])

    def test_slot_unused_after_partial_write_is_allowed(self):
        # A merged slot may be "mixed" as long as nobody reads it.
        program = make_program({
            "entry": [
                iconst(0), ifeq("then"),
                iconst(1), istore(0), goto("merge"),
            ],
            "then": [goto("merge")],
            "merge": [ret()],
        }, locals=[local_int(0)])
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertEqual(local_specs(result.maps["merge"]), [("mixed", None)])

    def test_initialized_slot_is_readable_at_entry(self):
        program = make_program({
            "entry": [iload(0), ireturn()],
        }, locals=[local_int(0, initial=True)])
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertEqual(local_specs(result.maps["entry"]), [("written", "int")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
