"""Basic resource-domain semantics: enter/leave ordering and instance identity."""

import unittest

from reinterp import (
    Domain,
    Enter,
    Interpreter,
    Leave,
    Nop,
    Program,
    render_trace,
)


def _domains():
    return [
        Domain("A", enter_hook=[Nop()], leave_hook=[Nop()]),
        Domain("B", enter_hook=[Nop()], leave_hook=[Nop()]),
    ]


class TestResourceBasics(unittest.TestCase):
    def test_nested_enter_leave_lifo_order(self):
        program = Program(
            [Enter("A"), Enter("B"), Leave(), Leave(), Nop()],
            _domains(),
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))
        # 5 main instructions + 2 enter hooks + 2 leave hooks (1 instr each).
        self.assertEqual(result.steps, 9)

        entered = [e["domain"] for e in result.resource_events if e["type"] == "enter"]
        exited = [e["domain"] for e in result.resource_events if e["type"] == "exit"]
        self.assertEqual(entered, ["A", "B"])
        self.assertEqual(exited, ["B", "A"])
        self.assertEqual(result.final_stack, [])

    def test_every_enter_creates_a_distinct_instance_even_from_same_instruction(self):
        # Two Enter("A") instructions, and even re-running the *same*
        # instruction must allocate a fresh instance id.
        program = Program(
            [
                Enter("A"),
                Leave(),
                Enter("A"),
                Leave(),
                Nop(),
            ],
            _domains(),
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))

        enters = [e for e in result.resource_events if e["type"] == "enter"]
        self.assertEqual(len(enters), 2)
        self.assertNotEqual(enters[0]["instance"], enters[1]["instance"])
        self.assertEqual([e["domain"] for e in enters], ["A", "A"])

    def test_leave_pops_before_running_hook(self):
        # The leave hook observes an already-shortened stack.  We infer this
        # from the step snapshots: the "exit" event and the hook's own step
        # snapshot both show the stack without the left instance.
        program = Program(
            [Enter("A"), Enter("B"), Leave(), Leave()],
            _domains(),
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))

        exit_b = next(e for e in result.resource_events if e["type"] == "exit" and e["domain"] == "B")
        self.assertEqual(exit_b["resources"], [{"instance": 1, "domain": "A"}])

        hook_step = next(
            e for e in result.events
            if e["type"] == "hook" and e["kind"] == "leave" and e["domain"] == "B"
        )
        step_inside_hook = next(
            e for e in result.events
            if e["type"] == "step"
            and e["step"] > hook_step["step"]
            and e["frame"] != ["main"]
        )
        self.assertEqual(step_inside_hook["resources"], [{"instance": 1, "domain": "A"}])

    def test_enter_runs_hook_before_pushing(self):
        # The enter hook's step snapshot must not yet contain the new instance.
        program = Program([Enter("A"), Leave()], _domains())
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))

        hook = next(
            e for e in result.events
            if e["type"] == "hook" and e["kind"] == "enter" and e["domain"] == "A"
        )
        self.assertIsNone(hook["instance"])
        step_inside_hook = next(
            e for e in result.events
            if e["type"] == "step" and e["step"] > hook["step"]
        )
        self.assertEqual(step_inside_hook["resources"], [])

        enter_event = next(e for e in result.resource_events if e["type"] == "enter")
        self.assertEqual(enter_event["resources"], [{"instance": 1, "domain": "A"}])

    def test_step_snapshots_track_the_active_resource_stack(self):
        program = Program(
            [Enter("A"), Nop(), Enter("B"), Nop(), Leave(), Leave()],
            _domains(),
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))

        main_steps = [
            e for e in result.events
            if e["type"] == "step" and e["frame"] == ["main"]
        ]
        # Step events are emitted after the instruction completes, so the
        # snapshot already reflects that instruction's effect.
        stacks = [[r["domain"] for r in e["resources"]] for e in main_steps]
        self.assertEqual(
            stacks,
            [
                ["A"],         # Enter A completed
                ["A"],         # Nop inside A
                ["A", "B"],    # Enter B completed
                ["A", "B"],    # Nop inside B
                ["A"],         # Leave B completed (pop + hook done)
                [],            # Leave A completed
            ],
        )


if __name__ == "__main__":
    unittest.main()
