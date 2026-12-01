"""Hooks that themselves request jumps: interleaving and mid-switch redirects."""

import unittest

from reinterp import (
    Capture,
    ContinuationError,
    Domain,
    Enter,
    Interpreter,
    Jump,
    Leave,
    Nop,
    Program,
)


def quiet(name):
    return Domain(name, enter_hook=[Nop()], leave_hook=[Nop()])


class TestHookJumps(unittest.TestCase):
    def test_leave_hook_runs_after_pop_and_can_redirect(self):
        # While inside [A, B], capture k at [A].  Leaving B pops B first;
        # B's leave hook then jumps to k.  The switch must observe the stack
        # *without* B, so no B exit is performed by the switch itself:
        # only A (which is also not in k... see below) gets adjusted.
        b = Domain(
            "B",
            enter_hook=[Nop()],
            leave_hook=[Jump("k")],
        )
        program = Program(
            [
                Enter("A"),
                Capture("k"),       # k target stack [A#1], resume here
                Enter("B"),
                Leave(),            # pops B#2, then B's leave hook jumps
                Nop(),
            ],
            [quiet("A"), b],
        )
        result = Interpreter(program).run(max_steps=80)
        # k is multi: after the switch resumes at pc 2 we re-enter B and loop.
        self.assertFalse(result.ok)
        self.assertIn("step budget", result.error)

        # The leave hook's jump event and its ordering: exit(B) before jump.
        first_exit = next(e for e in result.events if e["type"] == "exit")
        self.assertEqual(first_exit["domain"], "B")
        first_jump = next(e for e in result.events if e["type"] == "jump")
        self.assertGreater(
            result.events.index(first_jump),
            result.events.index(first_exit),
        )

        # At jump dispatch the current stack is already [A#1] which equals
        # the target stack, so the switch performs no jump-reason stack
        # movement before the main program resumes.  The window ends at the
        # next jump event so later loop iterations cannot leak in.
        jump_index = result.events.index(first_jump)
        window = []
        for event in result.events[jump_index + 1:]:
            if event["type"] == "jump":
                break
            window.append(event)
        switch_moves = [
            e for e in window
            if e["type"] in ("exit", "enter") and e.get("reason") == "jump"
        ]
        self.assertEqual(switch_moves, [])

        # B's leave hook outcome is recorded as a jump, not a normal return.
        b_hook = next(
            e for e in result.events
            if e["type"] == "hook" and e["domain"] == "B" and e["kind"] == "leave"
        )
        self.assertEqual(b_hook["outcome"], "jump")

    def test_enter_hook_jump_pushes_nothing_and_redirects(self):
        # k captured with empty stack.  Entering A runs A's enter hook, which
        # jumps to k before any A instance is pushed.
        a = Domain("A", enter_hook=[Jump("k")], leave_hook=[Nop()])
        program = Program(
            [
                Capture("k"),
                Enter("A"),
                Nop(),
            ],
            [a],
        )
        result = Interpreter(program).run(max_steps=40)
        self.assertFalse(result.ok)  # infinite Capture-free loop, budget hit

        self.assertEqual(
            [e for e in result.resource_events if e["type"] == "enter"],
            [],
        )
        # The stack stays empty throughout; every step snapshot is empty.
        for event in result.events:
            if event["type"] == "step":
                self.assertEqual(event["resources"], [])

        enter_hook = next(
            e for e in result.events
            if e["type"] == "hook" and e["kind"] == "enter"
        )
        self.assertEqual(enter_hook["outcome"], "jump")

    def test_mid_switch_redirect_restarts_from_partial_stack_state(self):
        # k is one-shot and targets [A#1].  A#1 leaves, B#2 enters, then we
        # jump k: B#2 exits (pop + leave hook).  B's leave hook redirects to
        # the multi continuation root (empty target) *mid-switch*.  The new
        # switch must start from the partially adjusted stack, which at that
        # moment is empty, so it performs no further exits.
        b = Domain(
            "B",
            enter_hook=[Nop()],
            leave_hook=[Jump("root")],
        )
        program = Program(
            [
                Capture("root"),                 # multi, target []
                Enter("A"),
                Capture("k", oneshot=True),      # target [A#1]
                Leave(),                         # A#1 exits normally
                Enter("B"),                      # B#2
                Jump("k"),                       # switch: exit B -> hook -> root
                Nop(),
            ],
            [quiet("A"), b],
        )
        result = Interpreter(program).run(max_steps=120)
        self.assertFalse(result.ok)  # loops through root re-entry until budget

        jumps = [e["continuation"] for e in result.events if e["type"] == "jump"]
        self.assertEqual(jumps[:2], ["k", "root"])

        # The k switch's only jump-reason exit is B#2; its A-entry phase never
        # starts because the leave hook redirected first.
        k_jump = next(e for e in result.events if e["type"] == "jump" and e["continuation"] == "k")
        root_jump = next(
            e for e in result.events if e["type"] == "jump" and e["continuation"] == "root"
        )
        between = result.events[result.events.index(k_jump) + 1: result.events.index(root_jump)]
        jump_exits = [e["domain"] for e in between if e["type"] == "exit" and e.get("reason") == "jump"]
        self.assertEqual(jump_exits, ["B"])
        self.assertEqual([e for e in between if e["type"] == "enter"], [])

        # root targets [] and the current stack is already empty when its
        # switch runs, so root itself performs no jump-reason stack movement.
        after_root = result.events[result.events.index(root_jump) + 1:]
        root_window = []
        for event in after_root:
            if event["type"] == "jump":
                break
            root_window.append(event)
        root_moves = [
            e for e in root_window
            if e["type"] in ("exit", "enter") and e.get("reason") == "jump"
        ]
        self.assertEqual(root_moves, [])

        # The accepted k jump was one-shot (the spend flag itself is asserted
        # deterministically in test_redirected_oneshot_still_rejects_second_attempt).
        self.assertTrue(k_jump["oneshot"])

    def test_redirected_oneshot_still_rejects_second_attempt(self):
        # A one-shot continuation is marked spent when the first jump is
        # accepted, with no dependence on what the switch does afterwards.
        deterministic = Program(
            [
                Capture("root"),
                Capture("k", oneshot=True),
                Jump("k"),       # accepted immediately, empty-stack switch
                Jump("k"),       # rejected at the call site
            ],
            [],
        )
        result = Interpreter(deterministic).run(max_steps=20)
        self.assertFalse(result.ok)
        self.assertIn("already been used", result.error)
        error = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error["kind"], "ContinuationError")
        # The failed jump produced no jump event and no resource movement.
        self.assertEqual(len([e for e in result.events if e["type"] == "jump"]), 1)
        self.assertEqual(result.final_stack, [])

    def test_spent_oneshot_rejected_even_from_nested_switch_hook(self):
        # Two nested B instances.  The inner leave hook accepts the one-shot
        # jump; the switch then exits the outer B, whose leave hook tries the
        # same continuation again.  The call-site jump must fail even though
        # it happens inside another hook during the first switch.
        b = Domain(
            "B",
            enter_hook=[Nop()],
            leave_hook=[Jump("checkpoint")],
        )
        program = Program(
            [
                Enter("A"),
                Capture("checkpoint", oneshot=True),
                Enter("B"),
                Enter("B"),
                Leave(),
                Leave(),
            ],
            [quiet("A"), b],
        )
        result = Interpreter(program).run(max_steps=80)
        self.assertFalse(result.ok)
        self.assertIn("already been used", result.error)

        # Exactly one accepted jump; the second attempt only leaves an error.
        self.assertEqual(
            len([e for e in result.events if e["type"] == "jump"]),
            1,
        )
        error = next(e for e in result.events if e["type"] == "error")
        self.assertEqual(error["frame"], ["main", "leave:B"])
        # The outer B had already been popped before its hook ran.
        self.assertEqual([r["domain"] for r in error["resources"]], ["A"])


if __name__ == "__main__":
    unittest.main()
