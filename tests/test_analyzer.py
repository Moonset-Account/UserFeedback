import unittest

from stackplan import (
    CallbackBranchConflict,
    FrameDepthOverflow,
    InvalidEventError,
    ScheduleError,
    StackUnderflow,
    TaskStateError,
    analyze,
    make_description,
)


def program(max_depth=8, callback_scope="exclusive"):
    return make_description(
        {
            "work": ("normal", 1200),
            "spin": ("tail", 900),
            "leaf": ("tail", 400),
            "dispatch": ("callback", 300, ("fast", "slow")),
        },
        max_depth=max_depth,
        callback_scope=callback_scope,
    )


TRACE = """
spawn A
run A
enter work
enter work
expect 2400
return
expect 1200
tail spin
expect 900
tail spin
expect 900
tail leaf
expect 400
return
expect 0
pause A
exit A
"""


class NormalRecursionTests(unittest.TestCase):
    def test_depth_bound_is_explicit_and_enforced(self):
        prog = make_description({"f": ("normal", 100)}, max_depth=3)
        ok = "spawn A; run A; enter f; enter f; enter f; expect 300"
        analysis = analyze(prog, ok)
        self.assertEqual(analysis.task("A").max_depth, 3)
        self.assertEqual(analysis.peak_bytes, 300)

        over = "spawn A; run A; enter f; enter f; enter f; enter f"
        with self.assertRaises(FrameDepthOverflow):
            analyze(prog, over)

    def test_peak_lands_on_first_reaching_event(self):
        analysis = analyze(program(), TRACE)
        self.assertEqual(analysis.peak_bytes, 2400)
        self.assertEqual(analysis.peak.seq, 4)
        self.assertEqual(analysis.peak.event.describe(), "enter work")
        labels = [source.split(": ", 1)[1] for source in analysis.peak_sources()]
        self.assertEqual(labels, ["work@0[1200]", "work@1[1200]"])

    def test_tail_call_overwrites_instead_of_pushing(self):
        prog = make_description({"f": ("normal", 1200), "g": ("tail", 500)}, max_depth=4)
        analysis = analyze(prog, "spawn A; run A; enter f; tail g; tail g; tail g; expect 500")
        summary = analysis.task("A")
        self.assertEqual(summary.max_depth, 1)
        self.assertEqual(summary.tail_replacements, 3)
        self.assertEqual(analysis.peak_bytes, 1200)

    def test_tail_call_requires_a_frame(self):
        prog = make_description({"g": ("tail", 500)})
        with self.assertRaises(StackUnderflow):
            analyze(prog, "spawn A; run A; tail g")

    def test_tail_call_of_normal_call_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; enter work; tail work")

    def test_enter_of_tail_call_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; enter spin")

    def test_tail_replacements_release_the_slot_exactly_once(self):
        prog = make_description(
            {"outer": ("normal", 1000), "inner": ("tail", 400)}, max_depth=4
        )
        analysis = analyze(prog, "spawn A; run A; enter outer; tail inner; expect 400; return; expect 0")
        summary = analysis.task("A")
        self.assertEqual(summary.frames_pushed, 1)
        self.assertEqual(summary.frames_returned, 1)
        self.assertEqual(summary.tail_replacements, 1)
        self.assertEqual(analysis.checkpoints[-1].total, 0)

    def test_over_return_raises_underflow(self):
        with self.assertRaises(StackUnderflow):
            analyze(program(), "spawn A; run A; return")


class CallbackTests(unittest.TestCase):
    def test_one_branch_at_a_time(self):
        analysis = analyze(
            program(), "spawn A; run A; branch dispatch fast; expect 300; return; branch dispatch slow; expect 300; return"
        )
        self.assertEqual(analysis.task("A").max_depth, 1)

    def test_two_different_branches_live_is_a_conflict(self):
        with self.assertRaises(CallbackBranchConflict):
            analyze(program(), "spawn A; run A; branch dispatch fast; branch dispatch slow")

    def test_recursing_into_same_branch_allowed_in_exclusive_scope(self):
        analysis = analyze(
            program(), "spawn A; run A; branch dispatch fast; branch dispatch fast; expect 600"
        )
        self.assertEqual(analysis.peak_bytes, 600)

    def test_strict_scope_forbids_same_branch_recursion(self):
        prog = program(callback_scope="strict")
        with self.assertRaises(CallbackBranchConflict):
            analyze(prog, "spawn A; run A; branch dispatch fast; branch dispatch fast")

    def test_unknown_branch(self):
        from stackplan import InvalidDescriptionError

        with self.assertRaises(InvalidDescriptionError):
            analyze(program(), "spawn A; run A; branch dispatch medium")

    def test_branch_on_normal_call_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; branch work fast")

    def test_enter_on_callback_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; enter dispatch")

    def test_tail_on_callback_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; enter work; tail dispatch")

    def test_callback_branch_does_not_leak_into_other_task(self):
        # Branch exclusivity is per task, not global.
        analysis = analyze(
            program(),
            "spawn A; spawn B; run A; branch dispatch fast; pause A;"
            " run B; branch dispatch slow; expect 600",
        )
        self.assertEqual(analysis.peak_bytes, 600)


class SchedulerTests(unittest.TestCase):
    def test_cannot_run_two_tasks_at_once(self):
        with self.assertRaises(ScheduleError):
            analyze(program(), "spawn A; spawn B; run A; run B")

    def test_cannot_resume_while_another_runs(self):
        with self.assertRaises(ScheduleError):
            analyze(
                program(),
                "spawn A; spawn B; run A; enter work; pause A; run B; resume A",
            )

    def test_pause_when_not_running(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; pause A")

    def test_pause_of_other_task(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; spawn B; run A; pause B")

    def test_resume_of_task_without_frames(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; pause A; resume A")

    def test_stack_event_without_running_task(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; enter work")

    def test_exit_while_running_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; exit A")

    def test_exit_with_live_frames_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; enter work; pause A; exit A")

    def test_double_spawn_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; spawn A")

    def test_unspawned_task_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "run A")

    def test_expect_mismatch_raises(self):
        from stackplan import OccupancyAssertionError

        with self.assertRaises(OccupancyAssertionError):
            analyze(program(), "spawn A; run A; enter work; expect 1")


class ViolationTests(unittest.TestCase):
    def test_unreleased_frames_are_reported_not_raised(self):
        analysis = analyze(program(), "spawn A; run A; enter work")
        self.assertTrue(analysis.violations)
        self.assertEqual(len(analysis.task("A").leftovers), 1)
        self.assertFalse(analysis.task("A").exited)

    def test_clean_trace_has_no_violations(self):
        analysis = analyze(program(), TRACE)
        self.assertEqual(analysis.violations, ())
        self.assertTrue(analysis.task("A").exited)


if __name__ == "__main__":
    unittest.main()
