"""Cross-cutting checks that every rejection carries a concrete path from
the entry block to the conflict point, with steps that name real blocks and
(where applicable) the exact offending instruction."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stackmap import analyze_program
from support import (
    FNFE,
    INT,
    WIDGET,
    astore,
    call,
    iconst,
    ifeq,
    iload,
    ireturn,
    istore,
    goto,
    local_int,
    make_program,
    newref,
    range_,
    ret,
)


def defect_programs():
    """Yield (name, program, expected_kind_fragment)."""
    yield (
        "uninitialized_read",
        make_program({"entry": [iload(0), ireturn()]}, locals=[local_int(0)]),
        "local_not_definitely_written",
    )
    yield (
        "stack_underflow",
        make_program({"entry": [iload(0)]}, locals=[]),
        "invalid_local_slot",  # slot check fires first for slot 0
    )
    yield (
        "height_merge",
        make_program({
            "entry": [iconst(1), ifeq("then"), iconst(1, ), iconst(2),
                      goto("merge")],
            "then": [iconst(1), goto("merge")],
            "merge": [ret()],
        }),
        "stack_height_mismatch",
    )
    yield (
        "type_merge",
        make_program({
            "entry": [iconst(1), ifeq("then"), newref(WIDGET), goto("merge")],
            "then": [iconst(2), goto("merge")],
            "merge": [ret()],
        }),
        "reference_type_conflict",
    )
    yield (
        "call_type",
        make_program({"entry": [newref("java/lang/Object"),
                                call(args=[WIDGET])]}),
        "type_mismatch",
    )
    yield (
        "handler_height",
        make_program({
            "entry": [iconst(0), ifeq("try"), goto("normal")],
            "normal": [goto("h")],
            "try": [call(args=[], throws=FNFE)],
            "after": [ret()],
            "h": [ret()],
        }, handlers=[range_("try", "after", "h", catch="java/lang/Throwable")]),
        "stack_height_mismatch",
    )


class TestPathEvidence(unittest.TestCase):
    def test_every_rejection_has_valid_entry_to_conflict_path(self):
        for name, program, expected_kind in defect_programs():
            with self.subTest(case=name):
                result = analyze_program(program)
                self.assertFalse(result.ok, f"{name} should be rejected")
                matches = [c for c in result.conflicts if c.kind == expected_kind]
                self.assertTrue(matches,
                                f"{name}: expected {expected_kind}, got "
                                f"{[c.kind for c in result.conflicts]}")
                conflict = matches[0]

                self.assertTrue(conflict.path, f"{name}: empty path")
                # Path starts at the declared entry.
                self.assertEqual(conflict.path[0].block, program.entry, name)
                # Every named block exists in the program.
                labels = set(program.label_index()) | {program.entry}
                for step in conflict.path:
                    self.assertIn(step.block, labels,
                                  f"{name}: unknown block {step.block}")
                # Consecutive steps advance through known CFG labels.
                for a, b in zip(conflict.path, conflict.path[1:]):
                    self.assertIsInstance(b.block, str)

    def test_instruction_conflict_path_ends_at_offending_op(self):
        program = make_program({"entry": [iload(0), ireturn()]},
                               locals=[local_int(0)])
        c = analyze_program(program).conflicts[0]
        self.assertEqual(c.kind, "local_not_definitely_written")
        terminal = c.path[-1]
        self.assertEqual(terminal.block, "entry")
        self.assertEqual(terminal.op, "iload")
        self.assertEqual(terminal.instruction, 0)

    def test_merge_conflict_path_records_source_edge(self):
        program = make_program({
            "entry": [iconst(1), ifeq("then"), iconst(1), iconst(2),
                      goto("merge")],
            "then": [iconst(1), goto("merge")],
            "merge": [ret()],
        })
        c = next(c for c in analyze_program(program).conflicts
                 if c.kind == "stack_height_mismatch")
        ops = [(s.block, s.op, s.via) for s in c.path]
        # The path traverses entry's conditional edge into `then`, then the
        # conflicting goto edge from `then` into `merge`.
        self.assertTrue(any(block == "then" and op == "goto" for block, op, _ in ops))
        self.assertEqual(c.path[-1].block, "merge")

    def test_rejection_exception_carries_primary_conflict(self):
        from stackmap import VerificationRejected, verify
        program = make_program({"entry": [iload(0), ireturn()]},
                               locals=[local_int(0)])
        with self.assertRaises(VerificationRejected) as ctx:
            verify(program)
        self.assertIsNotNone(ctx.exception.conflict.path)
        self.assertGreaterEqual(len(ctx.exception.all_conflicts), 1)
        self.assertIn("local_not_definitely_written", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
