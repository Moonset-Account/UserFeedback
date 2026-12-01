"""Captures and jumps: common-instance-prefix switching and continuation kinds."""

import unittest

from reinterp import (
    Branch,
    Capture,
    ContinuationError,
    Domain,
    Enter,
    Interpreter,
    Jump,
    Label,
    Leave,
    Nop,
    Program,
    render_trace,
)


def quiet_domains(names):
    return [
        Domain(name, enter_hook=[Nop()], leave_hook=[Nop()]) for name in names
    ]


class TestJumpPrefix(unittest.TestCase):
    def test_jump_unwinds_divergent_stack_then_enters_target_fresh(self):
        # Capture k with [A] active.  Grow to [A, B, C], jump to k.
        # B and C are different instances than k's target, so both must exit;
        # A is the same instance and survives.
        program = Program(
            [
                Enter("A"),
                Capture("k"),          # k resumes here with stack [A]
                Enter("B"),
                Enter("C"),
                Jump("k"),
                Nop(),
            ],
            quiet_domains(["A", "B", "C"]),
        )
        result = Interpreter(program).run(max_steps=50)
        # Multi continuation: the jump loops forever until the step budget.
        self.assertFalse(result.ok)
        self.assertEqual(result.error.split()[0], "step")  # StepLimitExceeded

        first_jump = next(e for e in result.events if e["type"] == "jump")
        self.assertEqual(first_jump["target_stack"], [1])

        # First switch: C then B exit (inside-out), nothing new is entered
        # because the target [A] is the surviving common prefix.
        exits_before_first_nop_after = []
        for event in result.events:
            if event["type"] == "jump":
                break
            if event["type"] == "exit":
                exits_before_first_nop_after.append(event["domain"])
        self.assertEqual(exits_before_first_nop_after, [])  # no exits before jump

        first_switch_exits = []
        seen_jump = 0
        for event in result.events:
            if event["type"] == "jump":
                seen_jump += 1
                continue
            if seen_jump == 1 and event["type"] == "exit":
                first_switch_exits.append(event["domain"])
            if seen_jump == 1 and event["type"] == "step" and event["frame"] == ["main"]:
                break
        self.assertEqual(first_switch_exits, ["C", "B"])

        # A#1 always survives (it is the common prefix).  The run ends when
        # the step budget is exhausted, possibly mid-growth, so the tail of
        # the final stack is some prefix of [A, B, C] but its base is always
        # the original A#1.
        final = result.final_stack
        self.assertGreaterEqual(len(final), 1)
        self.assertEqual(final[0].domain, "A")
        self.assertEqual(final[0].id, 1)

        b_instances = {
            e["instance"] for e in result.resource_events
            if e["type"] == "enter" and e["domain"] == "B"
        }
        self.assertGreater(len(b_instances), 1)

    def test_jump_enters_missing_target_domains_outside_in(self):
        # Capture shallow, grow deeper, capture deep, unwind to root, then
        # jump to the deep continuation: B and C are re-entered fresh and the
        # hook order is B-enter then C-enter.
        program = Program(
            [
                Capture("root"),                     # stack []
                Enter("A"),
                Enter("B"),
                Enter("C"),
                Capture("deep"),                     # stack [A, B, C]
                Leave(), Leave(), Leave(),           # back to []
                Jump("deep"),
                Nop(),
            ],
            quiet_domains(["A", "B", "C"]),
        )
        result = Interpreter(program).run(max_steps=200)
        self.assertFalse(result.ok)  # deep jump loops: Leave chain then Jump

        jump_event = next(e for e in result.events if e["type"] == "jump")
        self.assertEqual(jump_event["target_stack"], [1, 2, 3])

        # Entries performed *by that switch*, in order.
        switch_enters = []
        jump_index = result.events.index(jump_event)
        for event in result.events[jump_index + 1:]:
            if event["type"] == "enter":
                switch_enters.append((event["domain"], event["instance"]))
            elif event["type"] == "step" and event["frame"] == ["main"]:
                break
        self.assertEqual([d for d, _ in switch_enters], ["A", "B", "C"])
        # Fresh instances: original ids were 1,2,3; switch creates new ones.
        self.assertEqual([i for _, i in switch_enters], [4, 5, 6])

        # Enter hooks ran outside-in.
        hook_domains = [
            e["domain"] for e in result.events
            if e["type"] == "hook" and e["kind"] == "enter"
        ]
        self.assertEqual(hook_domains[:3], ["A", "B", "C"])  # initial growth
        self.assertEqual(hook_domains[3:6], ["A", "B", "C"])  # jump re-growth

    def test_identity_not_domain_name_controls_prefix(self):
        # Two distinct A instances must NOT be treated as a common prefix.
        # k captures [A#1]; we exit A#1, enter A#2, then jump k:
        # A#2 exits and a fresh A is entered for the target.
        program = Program(
            [
                Enter("A"),
                Capture("k"),
                Leave(),
                Enter("A"),
                Jump("k"),
                Nop(),
            ],
            quiet_domains(["A"]),
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertFalse(result.ok)  # loops on the multi continuation

        jump = next(e for e in result.events if e["type"] == "jump")
        # Collect the first switch's jump-reason exits and enters.  The window
        # ends at the next jump; ordinary main-frame Leaves inside the loop
        # also emit exits but without reason="jump", so they are excluded.
        exits, enters = [], []
        jump_index = result.events.index(jump)
        for event in result.events[jump_index + 1:]:
            if event["type"] == "jump":
                break
            if event["type"] == "exit" and event.get("reason") == "jump":
                exits.append(event["instance"])
            elif event["type"] == "enter" and event.get("reason") == "jump":
                enters.append(event["instance"])
        self.assertEqual(exits, [2])       # A#2 is not the captured instance
        self.assertEqual(len(enters), 1)  # a brand-new A for the target slot
        self.assertNotIn(enters[0], (1, 2))


class TestContinuationKinds(unittest.TestCase):
    def test_oneshot_marked_used_on_acceptance_even_when_hook_redirects(self):
        # k is one-shot.  A's enter hook jumps to k.  The first jump to k is
        # accepted (k marked used immediately), then the switch's A-enter hook
        # jumps to k again: the second attempt must fail at the call site.
        a = Domain(
            "A",
            enter_hook=[Jump("k")],
            leave_hook=[Nop()],
        )
        program = Program(
            [
                Capture("k", oneshot=True),
                Enter("A"),
                Nop(),
            ],
            [a],
        )
        interpreter = Interpreter(program)
        result = interpreter.run(max_steps=50)
        self.assertFalse(result.ok)
        self.assertIsInstance(result.error, str)
        self.assertIn("already been used", result.error)

        info = interpreter.continuation_info()["k"]
        self.assertTrue(info["oneshot"])
        self.assertTrue(info["used"])

        error_event = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error_event["kind"], "ContinuationError")

        # No A instance was ever pushed: the enter hook never returned normally.
        self.assertEqual(
            [e for e in result.resource_events if e["type"] == "enter"],
            [],
        )

    def test_oneshot_second_jump_fails_at_call_site_after_normal_first_use(self):
        program = Program(
            [
                Capture("k", oneshot=True),
                Jump("k"),
                Jump("k"),
            ],
            [],
        )
        interpreter = Interpreter(program)
        result = interpreter.run(max_steps=20)
        self.assertFalse(result.ok)
        self.assertIn("already been used", result.error)
        # The first jump simply resumes at pc 1; the second jump is rejected.
        self.assertEqual(interpreter.continuation_info()["k"]["used"], True)
        jumps = [e for e in result.events if e["type"] == "jump"]
        self.assertEqual(len(jumps), 1)

    def test_multi_continuation_can_be_reentered_many_times(self):
        # Bounded loop using a multi continuation; Branch provides the bound
        # so the program actually terminates.
        program = Program(
            [
                Capture("loop"),
                Label("top"),
                Nop(),
                Branch(3, target="top"),
                Nop(),
            ],
            [],
        )
        result = Interpreter(program).run(max_steps=100)
        self.assertTrue(result.ok, msg=render_trace(result))
        branches = [e for e in result.events if e["type"] == "branch"]
        self.assertEqual(
            [e["decision"] for e in branches],
            ["take", "take", "take", "fallthrough"],
        )
        # The continuation was never consumed: multi continuations stay valid.
        info = Interpreter(program).run(max_steps=100)
        self.assertTrue(info.ok)
        self.assertEqual(info.steps, result.steps)

    def test_jump_to_unknown_continuation_raises_at_call_site(self):
        program = Program([Jump("ghost")], [])
        result = Interpreter(program).run(max_steps=10)
        self.assertFalse(result.ok)
        self.assertIn("unknown continuation", result.error)
        error_event = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error_event["kind"], "ContinuationError")


if __name__ == "__main__":
    unittest.main()
