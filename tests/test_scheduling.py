import unittest

from stackplan import (
    InvalidDescriptionError,
    OccupancyAssertionError,
    ScheduleError,
    TaskStateError,
    analyze,
    make_description,
)


def program():
    return make_description(
        {"main": ("normal", 2000), "work": ("normal", 1900)},
        max_depth=8,
    )


class RunVersusResumeTests(unittest.TestCase):
    def test_run_on_task_with_retained_frames_is_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; enter main; pause A; run A")

    def test_resume_restores_exactly_the_retained_bytes(self):
        analysis = analyze(
            program(),
            "spawn A; run A; enter main; pause A; resume A; expect 2000",
        )
        self.assertEqual(analysis.checkpoint(5).task("A").size, 2000)
        self.assertTrue(analysis.checkpoint(5).task("A").running)

    def test_resume_does_not_add_a_frame(self):
        analysis = analyze(
            program(),
            "spawn A; run A; enter main; pause A; resume A; pause A; resume A",
        )
        summary = analysis.task("A")
        self.assertEqual(summary.frames_pushed, 1)
        self.assertEqual(summary.max_depth, 1)

    def test_resume_of_exited_task_is_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; pause A; exit A; resume A")

    def test_run_of_exited_task_is_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; pause A; exit A; run A")

    def test_double_resume_without_pause_is_rejected(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "spawn A; run A; enter main; pause A; resume A; resume A")

    def test_exit_before_spawn(self):
        with self.assertRaises(TaskStateError):
            analyze(program(), "exit A")


class RoundTripTests(unittest.TestCase):
    def test_resume_pause_cycle_preserves_frames_and_totals(self):
        trace = """
        spawn A
        run A
        enter main
        enter work
        pause A
        resume A
        pause A
        resume A
        """
        analysis = analyze(program(), trace)
        for seq in range(5, 9):
            self.assertEqual(analysis.checkpoint(seq).total, 3900, seq)
        self.assertEqual(analysis.task("A").frames_pushed, 2)
        self.assertEqual(analysis.task("A").frames_returned, 0)

    def test_expect_can_assert_across_area_moves(self):
        analysis = analyze(
            program(),
            "spawn A; run A; enter main; expect 2000; pause A; expect 2000;"
            " resume A; expect 2000",
        )
        self.assertEqual(analysis.peak_bytes, 2000)

    def test_expect_failure_names_both_values(self):
        try:
            analyze(program(), "spawn A; run A; enter main; expect 1")
        except OccupancyAssertionError as error:
            message = str(error)
            self.assertIn("1", message)
            self.assertIn("2000", message)
            self.assertIn("#4", message)
        else:
            self.fail("expected OccupancyAssertionError")

    def test_peak_checkpoint_is_a_real_checkpoint(self):
        analysis = analyze(program(), "spawn A; run A; enter main; enter work")
        self.assertIs(analysis.peak.checkpoint, analysis.checkpoint(analysis.peak.seq))
        self.assertEqual(analysis.peak.checkpoint.total, analysis.peak_bytes)

    def test_checkpoint_lookup_of_unknown_seq(self):
        analysis = analyze(program(), "spawn A; run A; enter main")
        with self.assertRaises(KeyError):
            analysis.checkpoint(999)

    def test_report_contains_peak_and_sources(self):
        analysis = analyze(program(), "spawn A; run A; enter main")
        text = analysis.report()
        self.assertIn("peak: 2000 bytes", text)
        self.assertIn("main@0[2000]", text)

    def test_to_dict_shape(self):
        analysis = analyze(program(), "spawn A; run A; enter main")
        data = analysis.to_dict()
        self.assertEqual(data["peak_bytes"], 2000)
        self.assertEqual(data["tasks"]["A"]["frames_pushed"], 1)
        self.assertEqual(data["tasks"]["A"]["exited"], False)
        self.assertIn("violations", data)

    def test_empty_trace_rejected(self):
        with self.assertRaises(Exception):
            analyze(program(), "   ")

    def test_description_errors_surface(self):
        with self.assertRaises(InvalidDescriptionError):
            analyze(program(), "spawn A; run A; enter nonexistent")

    def test_checks_are_per_task_not_global(self):
        with self.assertRaises(ScheduleError):
            analyze(
                program(),
                "spawn A; spawn B; run A; enter main; run B",
            )


if __name__ == "__main__":
    unittest.main()
