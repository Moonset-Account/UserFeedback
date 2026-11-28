import unittest

from stackplan import Event, InvalidEventError, analyze, make_description, parse_events


def program(**kwargs):
    return make_description(
        {
            "main": ("normal", 2000),
            "work": ("normal", 1900),
            "spin": ("tail", 700),
            "big": ("tail", 5000),
            "tiny": ("tail", 10),
            "dispatch": ("callback", 300, ("fast", "slow")),
        },
        max_depth=kwargs.pop("max_depth", 8),
        **kwargs,
    )


class PeakSelectionTests(unittest.TestCase):
    def test_first_of_two_equal_maxima_wins(self):
        # Reach 3900 twice (before and after a pause/resume cycle); the report
        # must point at the first occurrence, not the later equal one.
        analysis = analyze(
            program(),
            "spawn A; run A; enter main; enter work; pause A; resume A;"
            " pause A; resume A",
        )
        self.assertEqual(analysis.checkpoint(4).total, 3900)
        self.assertEqual(analysis.checkpoint(8).total, 3900)
        self.assertEqual(analysis.peak.seq, 4)

    def test_tail_overwrite_can_raise_peak(self):
        # enter main (2000) then tail big (5000) -- depth stays 1, bytes grow.
        analysis = analyze(program(), "spawn A; run A; enter main; tail big")
        self.assertEqual(analysis.peak_bytes, 5000)
        self.assertEqual(analysis.peak.event.describe(), "tail big")
        self.assertEqual(analysis.task("A").max_depth, 1)

    def test_tail_overwrite_can_shrink(self):
        analysis = analyze(program(), "spawn A; run A; enter main; tail tiny; expect 10")
        self.assertEqual(analysis.peak_bytes, 2000)
        self.assertEqual(analysis.checkpoints[-1].total, 10)

    def test_tail_overwrite_keeps_depth_position(self):
        analysis = analyze(
            program(),
            "spawn A; run A; enter main; enter work; tail tiny; expect 2010",
        )
        frames = analysis.checkpoint(5).task("A").frames
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[1].label, "tiny")
        self.assertEqual(frames[1].depth, 1)
        self.assertIn("tail over work@1", frames[1].origin)


class AreaSummaryTests(unittest.TestCase):
    def test_running_and_retained_maxima_are_tracked_separately(self):
        analysis = analyze(
            program(),
            "spawn A; run A; enter main; enter work; pause A;"
            " resume A; return; pause A"
            " ; spawn B; run B; enter main",
        )
        a = analysis.task("A")
        self.assertEqual(a.max_running_bytes, 3900)
        self.assertEqual(a.max_retained_bytes, 3900)
        b = analysis.task("B")
        self.assertEqual(b.max_running_bytes, 2000)
        self.assertEqual(b.max_retained_bytes, 0)

    def test_retained_bytes_count_toward_peak_while_other_task_runs(self):
        analysis = analyze(
            program(),
            "spawn A; run A; enter main; pause A; spawn B; run B; enter main; enter work",
        )
        self.assertEqual(analysis.peak_bytes, 3900 + 2000)
        b_point = analysis.checkpoint(8)
        self.assertEqual(b_point.task("A").area, "retained")
        self.assertEqual(b_point.task("A").size, 2000)


class InputFormTests(unittest.TestCase):
    def test_pre_parsed_events_accepted(self):
        events = parse_events("spawn A; run A; enter main")
        analysis = analyze(program(), events)
        self.assertEqual(analysis.peak_bytes, 2000)
        self.assertTrue(all(isinstance(e, Event) for e in analysis.events))

    def test_empty_event_list_rejected(self):
        with self.assertRaises(InvalidEventError):
            analyze(program(), [])

    def test_mixed_list_is_parsed_as_commands(self):
        analysis = analyze(program(), [("spawn", "A"), "run A", ("enter", "main")])
        self.assertEqual(analysis.peak_bytes, 2000)


class CallbackTailTests(unittest.TestCase):
    def test_tail_overwriting_a_branch_keeps_the_group_live(self):
        # A tail call reuses the slot, but the callback invocation has not
        # returned: entering another branch is still rejected.
        from stackplan import CallbackBranchConflict

        with self.assertRaises(CallbackBranchConflict):
            analyze(
                program(),
                "spawn A; run A; branch dispatch fast; tail tiny;"
                " branch dispatch slow",
            )

    def test_tail_overwriting_a_branch_keeps_only_its_own_frame(self):
        analysis = analyze(
            program(),
            "spawn A; run A; branch dispatch fast; tail tiny; return; expect 0",
        )
        summary = analysis.task("A")
        self.assertEqual(summary.frames_pushed, 1)
        self.assertEqual(summary.frames_returned, 1)
        self.assertEqual(summary.tail_replacements, 1)

    def test_branch_group_survives_pause_and_resume(self):
        from stackplan import CallbackBranchConflict

        with self.assertRaises(CallbackBranchConflict):
            analyze(
                program(),
                "spawn A; run A; branch dispatch fast; pause A; resume A;"
                " branch dispatch slow",
            )

    def test_call_inside_one_branch_does_not_block_other_branch_after_return(self):
        analysis = analyze(
            program(),
            "spawn A; run A; branch dispatch fast; enter main; return; return;"
            " branch dispatch slow; expect 300",
        )
        self.assertEqual(analysis.checkpoints[-1].total, 300)


class DepthBoundTests(unittest.TestCase):
    def test_depth_bound_counts_across_pause(self):
        prog = make_description({"f": ("normal", 100)}, max_depth=3)
        from stackplan import FrameDepthOverflow

        with self.assertRaises(FrameDepthOverflow):
            analyze(
                prog,
                "spawn A; run A; enter f; enter f; pause A; resume A; enter f; enter f",
            )

    def test_many_tail_calls_do_not_grow_depth(self):
        prog = make_description(
            {"base": ("normal", 64), "loop": ("tail", 64)}, max_depth=2
        )
        trace = ["spawn A", "run A", "enter base"] + ["tail loop"] * 500
        analysis = analyze(prog, trace)
        self.assertEqual(analysis.task("A").max_depth, 1)
        self.assertEqual(analysis.task("A").tail_replacements, 500)
        self.assertEqual(analysis.peak_bytes, 64)


if __name__ == "__main__":
    unittest.main()
