"""Isolation between repeated runs and independence of captured snapshots."""

import unittest

from reinterp import (
    Capture,
    Domain,
    Enter,
    Interpreter,
    Jump,
    Leave,
    Nop,
    Program,
    render_trace,
)


class TestRunIsolation(unittest.TestCase):
    def test_repeated_runs_on_one_interpreter_are_independent(self):
        program = Program(
            [Enter("A"), Leave(), Nop()],
            [Domain("A", enter_hook=[Nop()], leave_hook=[Nop()])],
        )
        interpreter = Interpreter(program)
        first = interpreter.run(max_steps=50)
        second = interpreter.run(max_steps=50)

        self.assertTrue(first.ok)
        self.assertTrue(second.ok, msg=render_trace(second))
        # Instance ids and step counts restart from scratch.
        self.assertEqual(first.steps, second.steps)
        first_ids = [e["instance"] for e in first.resource_events]
        second_ids = [e["instance"] for e in second.resource_events]
        self.assertEqual(first_ids, second_ids)
        self.assertEqual(second.final_stack, [])
        # The second run has no knowledge of the first run's events.
        self.assertEqual(len(second.events), len(first.events))

    def test_same_program_under_two_interpreters_gets_independent_instances(self):
        program = Program(
            [Enter("A"), Enter("B"), Leave(), Leave()],
            [
                Domain("A", enter_hook=[Nop()], leave_hook=[Nop()]),
                Domain("B", enter_hook=[Nop()], leave_hook=[Nop()]),
            ],
        )
        left = Interpreter(program).run(max_steps=50)
        right = Interpreter(program).run(max_steps=50)
        self.assertTrue(left.ok and right.ok)

        left_ids = [e["instance"] for e in left.resource_events if e["type"] == "enter"]
        right_ids = [e["instance"] for e in right.resource_events if e["type"] == "enter"]
        # Equal ids *within* each run's own numbering, distinct objects across runs.
        self.assertEqual(left_ids, [1, 2])
        self.assertEqual(right_ids, [1, 2])
        self.assertIsNot(left.final_stack, right.final_stack)

    def test_captured_snapshot_is_independent_of_later_stack_mutation(self):
        # k captures [A#1].  A#1 then leaves, so the live stack diverges from
        # the snapshot.  Jumping k must still target the captured instance and
        # therefore create a fresh A rather than reuse the current one.
        program = Program(
            [
                Enter("A"),
                Capture("k"),
                Leave(),
                Jump("k"),
                Nop(),
            ],
            [Domain("A", enter_hook=[Nop()], leave_hook=[Nop()])],
        )
        result = Interpreter(program).run(max_steps=60)
        self.assertFalse(result.ok)  # multi continuation loop, budget

        capture = next(e for e in result.events if e["type"] == "capture")
        self.assertEqual(capture["stack"], [1])

        # The first switch enters a brand-new A (the next free id), never the
        # exited A#1, because the snapshot keeps the original instance object.
        jump = next(e for e in result.events if e["type"] == "jump")
        window = result.events[result.events.index(jump) + 1:]
        first_enter = next(e for e in window if e["type"] == "enter")
        self.assertEqual(first_enter["instance"], 2)
        self.assertEqual(first_enter["reason"], "jump")


if __name__ == "__main__":
    unittest.main()
