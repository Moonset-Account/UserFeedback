"""Loop analysis: chaotic iteration must reach a stable entry stack map,
including type widening at a loop header via LCA and back-edge height checks."""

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
    aload,
    astore,
    call,
    goto,
    iconst,
    if_icmpge,
    iload,
    iadd,
    ireturn,
    istore,
    local_int,
    local_ref,
    make_program,
    newref,
    stack_names,
    local_specs,
)


class TestCounterLoop(unittest.TestCase):
    def build(self):
        return make_program({
            "entry": [iconst(0), istore(0), goto("loop")],
            "loop": [
                iload(0), iconst(10), if_icmpge("end"),
                iload(0), iconst(1), iadd(), istore(0), goto("loop"),
            ],
            "end": [iload(0), ireturn()],
        }, locals=[local_int(0)])

    def test_counter_loop_maps_and_convergence(self):
        program = self.build()
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertTrue(result.stats["converged"])
        self.assertEqual(result.stats["blocks_reachable"], 3)

        maps = result.maps
        self.assertEqual(stack_names(maps["entry"]), [])
        self.assertEqual(local_specs(maps["entry"]), [("unwritten", None)])
        # Loop header merges the entry seed and the back edge: int invariant.
        self.assertEqual(local_specs(maps["loop"]), [("written", "int")])
        self.assertEqual(stack_names(maps["loop"]), [])
        self.assertEqual(local_specs(maps["end"]), [("written", "int")])

    def test_verify_returns_same_maps(self):
        maps = verify(self.build())
        self.assertIn("loop", maps)
        self.assertEqual(str(maps["loop"].locals[0].type), "int")


class TestRefWideningLoop(unittest.TestCase):
    def test_loop_header_widens_to_lca_and_settles(self):
        # Slot 0 is seeded with ArrayList on entry and overwritten with
        # LinkedList on every back edge; the loop header join must settle on
        # the nearest common parent AbstractList after fixpoint iteration.
        program = make_program({
            "entry": [newref(ARRAY_LIST), astore(0), goto("loop")],
            "loop": [
                aload(0),
                call(args=[ABSTRACT_LIST]),
                newref(LINKED_LIST),
                astore(0),
                goto("loop"),
            ],
        }, locals=[local_ref(0, ABSTRACT_LIST)])

        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertTrue(result.stats["converged"])
        # The self back-edge must have been re-processed at least once when
        # the header type widened from ArrayList to AbstractList.
        self.assertGreaterEqual(result.stats["worklist_pops"], 3)
        self.assertEqual(
            local_specs(result.maps["loop"]),
            [("written", "java/util/AbstractList")],
        )

    def test_widened_loop_is_type_correct_for_consumer(self):
        # If the loop body demanded the concrete ArrayList type, the widened
        # header (AbstractList) must be rejected with path evidence.
        program = make_program({
            "entry": [newref(ARRAY_LIST), astore(0), goto("loop")],
            "loop": [
                aload(0),
                call(args=[ARRAY_LIST]),  # expects concrete ArrayList
                newref(LINKED_LIST),
                astore(0),
                goto("loop"),
            ],
        }, locals=[local_ref(0, ABSTRACT_LIST)])
        result = analyze_program(program)
        self.assertFalse(result.ok)
        c = result.conflicts[0]
        self.assertEqual(c.kind, "type_mismatch")
        self.assertEqual(c.block, "loop")
        self.assertEqual(c.path[-1].op, "call")


class TestLoopHeight(unittest.TestCase):
    def test_back_edge_height_conflict_rejected(self):
        program = make_program({
            "entry": [goto("loop")],
            "loop": [iconst(1), goto("loop")],
        })
        result = analyze_program(program)
        self.assertFalse(result.ok)
        c = next(c for c in result.conflicts
                 if c.kind == "stack_height_mismatch")
        self.assertEqual(c.block, "loop")
        path_blocks = [s.block for s in c.path]
        self.assertEqual(path_blocks[0], "entry")
        self.assertIn("loop", path_blocks)
        self.assertEqual(c.details["expected_height"], 0)
        self.assertEqual(c.details["actual_height"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
