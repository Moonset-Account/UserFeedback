"""Exception ranges and handler selection.

Covers the spec rules:
* exception path uses the pre-instruction locals and replaces the operand
  stack with a single exception object;
* overlapping ranges select the first *matching* handler in declaration
  order (type matching follows the inheritance tree);
* handler entry merges obey the same height / LCA rules;
* ranges are half-open label spans (JVM convention).
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stackmap import analyze_program, verify_dict
from support import (
    EXCEPTION,
    FNFE,
    INT,
    IOEX,
    RUNTIME,
    THROWABLE,
    aload,
    astore,
    call,
    iconst,
    ifeq,
    iload,
    ireturn,
    istore,
    goto,
    local_int,
    local_ref,
    make_program,
    range_,
    ret,
    stack_names,
    local_specs,
    PARENTS,
)


class TestExceptionFrame(unittest.TestCase):
    def test_handler_gets_pre_call_locals_and_fresh_exception_stack(self):
        program = make_program({
            "tryb": [
                iconst(7), istore(0),
                iconst(1), iconst(2),
                call(args=[INT, INT], throws=FNFE),
            ],
            "after": [ret()],
            "handler": [
                astore(1),
                aload(1),
                call(args=[THROWABLE]),
                iload(0),
                ireturn(),
            ],
        }, locals=[local_int(0), local_ref(1, IOEX)],
           handlers=[range_("tryb", "after", "handler", catch=IOEX)])

        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertEqual(result.reachable, ["tryb", "after", "handler"])

        h = result.maps["handler"]
        # The two call arguments are gone; the stack is exactly one exc.
        self.assertEqual(stack_names(h), ["java/io/FileNotFoundException"])
        # Locals are the pre-call snapshot: slot 0 was stored before the call.
        self.assertEqual(local_specs(h), [("written", "int"), ("unwritten", None)])

        # Normal path carries the post-call state (void call -> empty stack,
        # locals unchanged) into `after`.
        self.assertEqual(stack_names(result.maps["after"]), [])
        self.assertEqual(local_specs(result.maps["after"])[0], ("written", "int"))

    def test_catch_type_matching_uses_inheritance(self):
        # FNFE is an IOException; a range catching Exception matches.
        program = make_program({
            "tryb": [call(args=[], throws=FNFE)],
            "after": [ret()],
            "handler": [ret()],
        }, handlers=[range_("tryb", "after", "handler", catch=EXCEPTION)])
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertIn("handler", result.maps)
        self.assertEqual(stack_names(result.maps["handler"]),
                         ["java/io/FileNotFoundException"])


class TestOverlappingRanges(unittest.TestCase):
    def test_first_declared_matching_range_wins(self):
        handlers = [
            range_("tryb", "after", "h_broad", catch=THROWABLE, order=0),
            range_("tryb", "after", "h_narrow", catch=IOEX, order=1),
        ]
        program = make_program({
            "tryb": [call(args=[], throws=FNFE)],
            "after": [ret()],
            "h_broad": [ret()],
            "h_narrow": [ret()],
        }, handlers=handlers)

        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertIn("h_broad", result.maps)
        self.assertNotIn("h_narrow", result.maps)
        self.assertEqual(stack_names(result.maps["h_broad"]),
                         ["java/io/FileNotFoundException"])

    def test_non_matching_first_range_falls_through_to_later_match(self):
        handlers = [
            range_("tryb", "after", "h_wrong", catch=RUNTIME, order=0),
            range_("tryb", "after", "h_right", catch=THROWABLE, order=1),
        ]
        program = make_program({
            "tryb": [call(args=[], throws=FNFE)],
            "after": [ret()],
            "h_wrong": [ret()],
            "h_right": [ret()],
        }, handlers=handlers)

        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertNotIn("h_wrong", result.maps)
        self.assertIn("h_right", result.maps)
        self.assertEqual(stack_names(result.maps["h_right"]),
                         ["java/io/FileNotFoundException"])

    def test_catch_all_range_matches_every_throw(self):
        handlers = [range_("tryb", "after", "h_any", catch=None)]
        program = make_program({
            "tryb": [call(args=[], throws=RUNTIME)],
            "after": [ret()],
            "h_any": [ret()],
        }, handlers=handlers)
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertEqual(stack_names(result.maps["h_any"]),
                         ["java/lang/RuntimeException"])

    def test_no_matching_handler_leaves_exception_unhandled_in_graph(self):
        handlers = [range_("tryb", "after", "h", catch=RUNTIME)]
        program = make_program({
            "tryb": [call(args=[], throws=FNFE)],
            "after": [ret()],
            "h": [ret()],
        }, handlers=handlers)
        result = analyze_program(program)
        # Uncaught propagation is not itself a stack-map conflict; the
        # declared handler is simply unreachable.
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        self.assertNotIn("h", result.maps)
        self.assertIn("after", result.maps)


class TestHandlerMerges(unittest.TestCase):
    def test_handler_merge_height_conflict_with_normal_edge(self):
        program = make_program({
            "entry": [iconst(0), ifeq("try"), goto("normal")],
            "normal": [goto("h")],
            "try": [call(args=[], throws=FNFE)],
            "after": [ret()],
            "h": [ret()],
        }, handlers=[range_("try", "after", "h", catch=THROWABLE)])

        result = analyze_program(program)
        self.assertFalse(result.ok)
        c = next(c for c in result.conflicts
                 if c.kind == "stack_height_mismatch")
        self.assertEqual(c.block, "h")
        self.assertEqual(c.details["source_block"], "normal")
        path_blocks = [s.block for s in c.path]
        self.assertEqual(path_blocks[0], "entry")
        self.assertIn("normal", path_blocks)
        self.assertEqual(path_blocks[-1], "h")

    def test_multiple_throw_sites_merge_exception_types_to_lca(self):
        program = make_program({
            "entry": [goto("t1")],
            "t1": [call(args=[], throws=FNFE)],
            "t2": [call(args=[], throws=RUNTIME)],
            "after": [ret()],
            "h": [astore(0), ret()],
        }, locals=[local_ref(0, EXCEPTION)],
           handlers=[range_("t1", "after", "h", catch=EXCEPTION)])

        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        # Exception objects FNFE and RuntimeException join at Exception.
        self.assertEqual(stack_names(result.maps["h"]),
                         ["java/lang/Exception"])

    def test_exception_and_normal_path_interleaving_on_shared_block(self):
        # The same call site has a normal continuation and an exception edge;
        # both states are computed independently.  The `istore 0` sits AFTER
        # the call, so the exception snapshot must not see it while the normal
        # continuation (and `done`) does.
        program = make_program({
            "tryb": [
                iconst(1),
                call(args=[INT], result=INT, throws=IOEX),
                istore(0),
                goto("done"),
            ],
            "done": [iload(0), ireturn()],
            "handler": [ret()],
        }, locals=[local_int(0)],
           handlers=[range_("tryb", "done", "handler", catch=IOEX)])
        result = analyze_program(program)
        self.assertTrue(result.ok, msg=[c.message for c in result.conflicts])
        # Normal path: call returns int, stored after the call, read at done.
        self.assertEqual(local_specs(result.maps["done"]), [("written", "int")])
        # Exception path: pre-call locals have slot 0 unwritten (the istore is
        # after the call), and the stack is exactly the exception object.
        self.assertEqual(stack_names(result.maps["handler"]), ["java/io/IOException"])
        self.assertEqual(local_specs(result.maps["handler"]), [("unwritten", None)])


class TestExceptionDictSchema(unittest.TestCase):
    def test_dict_spec_with_overlapping_handlers(self):
        spec = {
            "entry": "tryb",
            "hierarchy": PARENTS,
            "locals": [{"type": "java/io/IOException"}],
            "handlers": [
                {"start": "tryb", "end": "after", "handler": "h1",
                 "type": "java/lang/Throwable"},
                {"start": "tryb", "end": "after", "handler": "h2",
                 "type": "java/io/IOException"},
            ],
            "blocks": {
                "tryb": [
                    {"op": "call", "descriptor": "()V",
                     "throws": "java/io/FileNotFoundException"},
                ],
                "after": [{"op": "return"}],
                "h1": [{"op": "astore", "slot": 0}, {"op": "return"}],
                "h2": [{"op": "return"}],
            },
        }
        report = verify_dict(spec)
        self.assertTrue(report["ok"], msg=report["conflicts"])
        self.assertIn("h1", report["maps"])
        self.assertNotIn("h2", report["maps"])
        self.assertEqual(report["maps"]["h1"]["stack"],
                         ["java/io/FileNotFoundException"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
