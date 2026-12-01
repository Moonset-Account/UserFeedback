"""Trace rendering and end-to-end structured event content."""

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


class TestTraceRendering(unittest.TestCase):
    def test_render_trace_contains_step_hook_and_lifecycle_lines(self):
        program = Program(
            [Enter("A"), Leave(), Nop()],
            [Domain("A", enter_hook=[Nop()], leave_hook=[Nop()])],
        )
        result = Interpreter(program).run(max_steps=50)
        self.assertTrue(result.ok)

        text = render_trace(result)
        self.assertIn("Enter('A')", text)
        self.assertIn("hook enter:A", text)
        self.assertIn("hook leave:A", text)
        self.assertIn("enter instance 1 (A)", text)
        self.assertIn("exit instance 1 (A)", text)
        self.assertIn("done: ok=True", text)
        self.assertIn("final stack: <empty>", text)

    def test_render_trace_includes_jump_and_error_lines(self):
        program = Program(
            [Capture("k", oneshot=True), Jump("k"), Jump("k")],
            [],
        )
        result = Interpreter(program).run(max_steps=20)
        self.assertFalse(result.ok)
        text = render_trace(result)
        self.assertIn("jump -> k (one-shot)", text)
        self.assertIn("ERROR [ContinuationError]", text)

    def test_event_structure_is_stable_and_complete(self):
        program = Program(
            [Enter("A"), Capture("k"), Leave(), Jump("k")],
            [Domain("A", enter_hook=[Nop()], leave_hook=[Nop()])],
        )
        result = Interpreter(program).run(max_steps=60)
        self.assertFalse(result.ok)  # multi continuation loop, budget

        events = result.events
        # Every step event carries frame, pc, instruction and resources.
        for event in events:
            if event["type"] == "step":
                self.assertEqual(
                    set(event),
                    {"type", "step", "frame", "pc", "instruction", "resources"},
                )
                for resource in event["resources"]:
                    self.assertEqual(set(resource), {"instance", "domain"})

        # Capture and jump event payloads.
        capture = next(e for e in events if e["type"] == "capture")
        self.assertEqual(capture["continuation"], "k")
        self.assertFalse(capture["oneshot"])
        self.assertEqual(capture["stack"], [1])

        jump = next(e for e in events if e["type"] == "jump")
        self.assertEqual(jump["target_stack"], [1])

        # Hook events carry outcome and instance information.
        for hook in (e for e in events if e["type"] == "hook"):
            self.assertEqual(
                set(hook),
                {"type", "step", "kind", "domain", "instance", "frame", "outcome"},
            )
            self.assertIn(hook["outcome"], ("return", "jump", "error"))

    def test_resource_trace_helper_groups_step_snapshots(self):
        program = Program(
            [Enter("A"), Enter("B"), Leave(), Leave()],
            [
                Domain("A", enter_hook=[Nop()], leave_hook=[Nop()]),
                Domain("B", enter_hook=[Nop()], leave_hook=[Nop()]),
            ],
        )
        result = Interpreter(program).run(max_steps=50)
        self.assertTrue(result.ok)

        # One snapshot per executed instruction, including hook instructions.
        self.assertEqual(len(result.resource_trace), result.steps)
        self.assertEqual(result.resource_events[0]["type"], "enter")
        self.assertEqual(result.resource_events[-1]["type"], "exit")
        self.assertEqual(len(result.hook_trace), 4)


if __name__ == "__main__":
    unittest.main()
