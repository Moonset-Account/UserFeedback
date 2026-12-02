"""Normal-path scenarios: every supported instruction category and the
exact entry stack maps produced by the fixpoint analysis."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stackmap import Program, VerificationRejected, analyze_program, verify, verify_dict
from stackmap.errors import ProgramSpecError
from support import (
    ABSTRACT_LIST,
    ARRAY_LIST,
    BUTTON,
    FNFE,
    INT,
    OBJECT,
    PARENTS,
    TREE,
    WIDGET,
    aload,
    areturn,
    astore,
    call,
    iconst,
    iadd,
    ineg,
    iload,
    ireturn,
    istore,
    labeled,
    local_int,
    local_ref,
    make_program,
    newref,
    ret,
    stack_names,
    local_specs,
)


class TestArithmeticEffects(unittest.TestCase):
    def test_binary_arithmetic_pops_two_ints_pushes_int(self):
        program = make_program({
            "entry": [
                iconst(2), iconst(3), iadd(),
                labeled(istore(0), "after_add"),
                iload(0), ireturn(),
            ],
        }, locals=[local_int(0)])
        maps = verify(program)

        self.assertEqual(stack_names(maps["entry"]), [])
        # Entry map of the block starting at `istore` is the state right
        # after iadd: exactly one int on the operand stack.
        self.assertEqual(stack_names(maps["after_add"]), ["int"])
        self.assertEqual(local_specs(maps["after_add"]), [("unwritten", None)])
        # The istore/iload run inside the `after_add` block; definite
        # assignment is checked along the straight-line flow, so the program
        # as a whole verifies successfully.
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])

    def test_unary_neg_effect(self):
        program = make_program({
            "entry": [iconst(5), ineg(), labeled(istore(0), "after_neg"),
                      iload(0), ireturn()],
        }, locals=[local_int(0)])
        maps = verify(program)
        # `after_neg` is the block starting at istore: its entry stack is the
        # result of ineg.
        self.assertEqual(stack_names(maps["after_neg"]), ["int"])

    def test_arithmetic_on_reference_rejected_with_path(self):
        program = make_program({
            "entry": [newref(OBJECT), newref(OBJECT), iadd(), ret()],
        })
        result = analyze_program(program)
        self.assertFalse(result.ok)
        kinds = [c.kind for c in result.conflicts]
        self.assertIn("type_mismatch", kinds)
        conflict = result.conflicts[0]
        self.assertTrue(conflict.path)
        self.assertEqual(conflict.path[0].block, "entry")
        self.assertEqual(conflict.op, "iadd")


class TestAllocationAndLocals(unittest.TestCase):
    def test_new_astore_aload_areturn_roundtrip(self):
        program = make_program({
            "entry": [
                newref(ARRAY_LIST),
                labeled(astore(0), "after_new"),
                labeled(aload(0), "use"),
                areturn(),
            ],
        }, locals=[local_ref(0, ABSTRACT_LIST)], return_type=ABSTRACT_LIST)
        maps = verify(program)

        # State at the astore: the freshly allocated concrete type.
        self.assertEqual(stack_names(maps["after_new"]), ["java/util/ArrayList"])
        # State at the aload: slot 0 definitely holds the stored concrete type.
        self.assertEqual(local_specs(maps["use"]),
                         [("written", "java/util/ArrayList")])
        self.assertEqual(stack_names(maps["use"]), [])

    def test_store_to_wrong_declared_type_rejected(self):
        # Slot 0 is declared as Widget; storing an ArrayList (not a Widget).
        program = make_program({
            "entry": [newref(ARRAY_LIST), astore(0), ret()],
        }, locals=[local_ref(0, WIDGET)])
        result = analyze_program(program)
        self.assertFalse(result.ok)
        self.assertTrue(any(c.kind == "local_type_mismatch" for c in result.conflicts))
        c = [c for c in result.conflicts if c.kind == "local_type_mismatch"][0]
        self.assertEqual(c.block, "entry")
        self.assertIn("slot 0", c.message)
        self.assertEqual(c.path[-1].op, "astore")

    def test_istore_into_reference_declared_slot_rejected(self):
        program = make_program({
            "entry": [iconst(1), istore(0), ret()],
        }, locals=[local_ref(0, WIDGET)])
        result = analyze_program(program)
        self.assertFalse(result.ok)
        self.assertTrue(any(c.kind == "local_type_mismatch" for c in result.conflicts))

    def test_slot_index_out_of_range(self):
        program = make_program({"entry": [iload(3), ireturn()]}, locals=[local_int(0)])
        result = analyze_program(program)
        self.assertFalse(result.ok)
        self.assertEqual(result.conflicts[0].kind, "invalid_local_slot")
        self.assertEqual(result.conflicts[0].details["slot_count"], 1)


class TestCalls(unittest.TestCase):
    def test_call_descriptor_effects_and_argument_check(self):
        program = make_program({
            "entry": [
                iconst(1),
                newref(WIDGET),
                call(args=[INT, WIDGET], result=BUTTON, throws=FNFE),
                labeled(astore(0), "after_call"),
                aload(0),
                areturn(),
            ],
        }, locals=[local_ref(0, WIDGET)], return_type=WIDGET)
        maps = verify(program)
        self.assertEqual(stack_names(maps["after_call"]), ["com/example/Button"])
        # The `after_call` entry is before the astore, so slot 0 is still
        # unwritten there; the store is checked inside the block.
        self.assertEqual(local_specs(maps["after_call"]), [("unwritten", None)])

    def test_call_argument_type_mismatch(self):
        program = make_program({
            "entry": [newref(OBJECT), call(args=[WIDGET], result=None)],
        })
        result = analyze_program(program)
        self.assertFalse(result.ok)
        c = result.conflicts[0]
        self.assertEqual(c.kind, "type_mismatch")
        self.assertEqual(c.details["argument"], 0)
        self.assertEqual(c.details["expected"], "com/example/Widget")
        self.assertEqual(c.details["actual"], "java/lang/Object")
        self.assertEqual(c.path[-1].op, "call")

    def test_void_call_consumes_arguments(self):
        program = make_program({
            "entry": [iconst(1), iconst(2), call(args=[INT, INT], result=None), ret()],
        }, locals=[])
        self.assertTrue(analyze_program(program).ok)


class TestFlatInstructionsAndDictAPI(unittest.TestCase):
    def test_flat_unlabeled_instructions_form_implicit_entry_block(self):
        spec = {
            "instructions": [
                {"op": "iconst", "value": 42},
                {"op": "istore", "slot": 0},
                {"op": "iload", "slot": 0},
                {"op": "ireturn"},
            ],
            "locals": ["int"],
            "hierarchy": PARENTS,
        }
        report = verify_dict(spec)
        self.assertTrue(report["ok"], msg=report["conflicts"])
        self.assertEqual(report["reachable"], ["entry"])
        self.assertEqual(report["maps"]["entry"]["stack"], [])
        self.assertEqual(report["maps"]["entry"]["locals"], ["unwritten"])

    def test_flat_labeled_instructions_split_blocks(self):
        spec = {
            "instructions": [
                {"op": "iconst", "value": 1},
                {"op": "istore", "slot": 0},
                {"label": "loop", "op": "iload", "slot": 0},
                {"op": "iconst", "value": 1},
                {"op": "iadd"},
                {"op": "istore", "slot": 0},
                {"op": "goto", "target": "loop"},
            ],
            "locals": ["int"],
            "hierarchy": PARENTS,
        }
        report = verify_dict(spec)
        self.assertTrue(report["ok"], msg=report["conflicts"])
        self.assertEqual(report["reachable"], ["entry", "loop"])
        self.assertEqual(report["maps"]["loop"]["locals"], ["int"])

    def test_unknown_jump_target_is_spec_error(self):
        with self.assertRaises(ProgramSpecError):
            Program.from_spec({
                "blocks": {"entry": [{"op": "goto", "target": "nope"}]},
                "hierarchy": PARENTS,
            })

    def test_verify_raises_rejected_with_all_conflicts(self):
        program = make_program({"entry": [iload(0), ireturn()]}, locals=[])
        with self.assertRaises(VerificationRejected) as ctx:
            verify(program)
        self.assertEqual(ctx.exception.conflict.kind, "invalid_local_slot")
        self.assertGreaterEqual(len(ctx.exception.all_conflicts), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
