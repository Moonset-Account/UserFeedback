"""Bounded branches, the step budget, and runtime resource errors."""

import unittest

from reinterp import (
    Branch,
    Domain,
    Enter,
    Interpreter,
    Label,
    Leave,
    Nop,
    Program,
    RuntimeResourceError,
    StepLimitExceeded,
    render_trace,
)


class TestBranch(unittest.TestCase):
    def test_branch_takes_bound_times_then_falls_through(self):
        program = Program(
            [
                Label("loop"),
                Nop(),
                Branch(3, target="loop"),
                Nop(),
            ],
            [],
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))
        decisions = [e["decision"] for e in result.events if e["type"] == "branch"]
        self.assertEqual(decisions, ["take", "take", "take", "fallthrough"])
        # Counter state recorded on each branch event.
        events = [e for e in result.events if e["type"] == "branch"]
        self.assertEqual([e["remaining_before"] for e in events], [3, 2, 1, 0])

    def test_branch_with_zero_bound_falls_through_immediately(self):
        program = Program([Branch(0, target="loop"), Label("loop"), Nop()], [])
        result = Interpreter(program).run(max_steps=10)
        self.assertTrue(result.ok, msg=render_trace(result))
        branch_event = next(e for e in result.events if e["type"] == "branch")
        self.assertEqual(branch_event["decision"], "fallthrough")

    def test_branch_budget_is_per_instruction_and_not_refunded_on_reentry(self):
        # Entering the same Branch instruction again via normal control flow
        # must not reset its counter: only 3 takes happen in total.
        program = Program(
            [
                Label("start"),
                Branch(3, target="start"),
                Nop(),
            ],
            [],
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))
        takes = [
            e for e in result.events
            if e["type"] == "branch" and e["decision"] == "take"
        ]
        self.assertEqual(len(takes), 3)


class TestStepBudget(unittest.TestCase):
    def test_budget_zero_stops_before_any_instruction(self):
        program = Program([Nop(), Nop()], [])
        result = Interpreter(program).run(max_steps=0)
        self.assertFalse(result.ok)
        self.assertIn("step budget", result.error)
        self.assertEqual(result.steps, 0)
        self.assertEqual([e for e in result.events if e["type"] == "step"], [])
        error = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error["kind"], "step_limit")

    def test_budget_counts_hook_instructions_too(self):
        # Enter runs a two-instruction hook.  A budget of 2 lets the Enter and
        # the first hook instruction complete, then stops at the threshold
        # before the second.  The enter hook never returns, so nothing is
        # pushed -- proving hook instructions consume the shared budget.
        domain = Domain("A", enter_hook=[Nop(), Nop()], leave_hook=[])
        program = Program([Enter("A"), Nop()], [domain])
        result = Interpreter(program).run(max_steps=2)
        self.assertFalse(result.ok)
        self.assertEqual(result.steps, 2)

        # The last completed step is the first Nop inside the hook frame.
        step_events = [e for e in result.events if e["type"] == "step"]
        self.assertEqual(step_events[-1]["frame"], ["main", "enter:A"])

        # The error event still reports the hook frame (captured at raise time).
        error = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error["frame"], ["main", "enter:A"])

        # The hook is recorded as ending in an error and no instance was pushed.
        hook = next(e for e in result.events if e["type"] == "hook")
        self.assertEqual(hook["outcome"], "error")
        self.assertEqual(result.final_stack, [])

    def test_unbounded_run_requires_none_explicitly(self):
        program = Program([Nop()], [])
        result = Interpreter(program).run(max_steps=None)
        self.assertTrue(result.ok)
        self.assertIsNone(result.max_steps)

        with self.assertRaises(ValueError):
            Interpreter(program).run(max_steps=-1)


class TestRuntimeErrors(unittest.TestCase):
    def test_leave_on_empty_stack_is_a_runtime_error(self):
        program = Program([Leave()], [])
        result = Interpreter(program).run(max_steps=10)
        self.assertFalse(result.ok)
        self.assertIn("empty resource stack", result.error)
        error = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error["kind"], "RuntimeResourceError")

    def test_leave_in_hook_on_empty_stack_propagates_and_records_frame(self):
        # Domain A's enter hook immediately tries to leave with nothing on
        # the stack.  The error must surface through the hook frame.
        domain = Domain("A", enter_hook=[Leave()], leave_hook=[])
        program = Program([Enter("A")], [domain])
        result = Interpreter(program).run(max_steps=10)
        self.assertFalse(result.ok)
        self.assertIn("empty resource stack", result.error)
        error = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error["frame"], ["main", "enter:A"])
        # No instance was pushed for the failed enter.
        self.assertEqual(result.final_stack, [])

    def test_error_types_are_public_exception_classes(self):
        self.assertTrue(issubclass(StepLimitExceeded, Exception))
        self.assertTrue(issubclass(RuntimeResourceError, Exception))


if __name__ == "__main__":
    unittest.main()
