"""The decisive scenario: two tasks that each fit alone, but overflow when
interleaved, plus checks that returns after resume release a frame exactly once.

The numbers are chosen so the first point of excess is unambiguous and can be
verified by hand:

    budget                     6000 B
    task A: main 2000 + work 1900 = 3900 B   (fits alone: 3900 <= 6000)
    task B: main 2000 + work 1900 = 3900 B   (fits alone: 3900 <= 6000)
    interleaved peak: 3900 retained (A) + 3900 running (B) = 7800 B > 6000
"""

import unittest

from stackplan import RUN_AREA, analyze, make_description

BUDGET = 6000


def program():
    return make_description(
        {
            "main": ("normal", 2000),
            "work": ("normal", 1900),
            "spin": ("tail", 700),
        },
        max_depth=6,
    )


# Event-by-event totals (seq: event -> total bytes):
#  1 spawn A          0
#  2 run A            0
#  3 enter main    2000
#  4 enter work    3900   A fits alone
#  5 pause A       3900   frames stay retained
#  6 spawn B       3900
#  7 run B         3900
#  8 enter main    5900
#  9 enter work    7800   <-- first total above the 6000 budget
INTERLEAVED = """
spawn A
run A
enter main
enter work
pause A
spawn B
run B
enter main
enter work
"""


class InterleavedOverflowTests(unittest.TestCase):
    def setUp(self):
        self.analysis = analyze(program(), INTERLEAVED)

    def test_each_task_fits_the_budget_on_its_own(self):
        for name in ("A", "B"):
            summary = self.analysis.task(name)
            self.assertLessEqual(summary.max_own_bytes, BUDGET, name)

    def test_combined_peak_exceeds_budget(self):
        self.assertEqual(self.analysis.peak_bytes, 7800)
        self.assertGreater(self.analysis.peak_bytes, BUDGET)

    def test_first_excess_is_the_second_work_push(self):
        excess = self.analysis.first_excess(BUDGET)
        self.assertIsNotNone(excess)
        self.assertEqual(excess.seq, 9)
        self.assertEqual(excess.event.describe(), "enter work")
        self.assertEqual(excess.total, 7800)

    def test_nothing_exceeds_before_the_pausing_frames_are_counted(self):
        # Every checkpoint up to and including the first push in B is within
        # budget; the overflow only appears once both stacks are live.
        for point in self.analysis.checkpoints:
            if point.seq <= 8:
                self.assertLessEqual(point.total, BUDGET, point.seq)

    def test_peak_sources_name_both_tasks_and_areas(self):
        sources = self.analysis.peak_sources()
        self.assertIn("A/retained: main@0[2000]", sources)
        self.assertIn("A/retained: work@1[1900]", sources)
        self.assertIn("B/run: main@0[2000]", sources)
        self.assertIn("B/run: work@1[1900]", sources)
        # B is the running task at the peak; A's frames are all retained.
        self.assertEqual(self.analysis.peak.running_task, "B")
        per_task = dict(self.analysis.peak.by_task())
        self.assertEqual(per_task, {"A": 3900, "B": 3900})

    def test_first_excess_for_a_larger_budget_is_none(self):
        self.assertIsNone(self.analysis.first_excess(7800))

    def test_budget_just_below_peak_flags_the_same_event(self):
        excess = self.analysis.first_excess(7799)
        self.assertEqual(excess.seq, 9)

    def test_first_excess_rejects_bad_budget(self):
        with self.assertRaises(TypeError):
            self.analysis.first_excess(True)
        with self.assertRaises(ValueError):
            self.analysis.first_excess(-1)

    def test_pause_does_not_double_count_running_frames(self):
        # A is paused at seq 5; its bytes are still counted, but the sum at the
        # next event must not increase just because frames moved area.
        self.assertEqual(self.analysis.checkpoint(4).total, 3900)
        self.assertEqual(self.analysis.checkpoint(5).total, 3900)
        a5 = self.analysis.checkpoint(5).task("A")
        self.assertFalse(a5.running)
        self.assertEqual(a5.area, "retained")


EXIT_TRACE = """
spawn A
run A
enter main
enter work
pause A
spawn B
run B
enter main
enter work
pause B
resume A
return
return
pause A
resume B
return
return
pause B
exit A
exit B
"""


class SingleReleaseTests(unittest.TestCase):
    def setUp(self):
        self.analysis = analyze(program(), EXIT_TRACE)

    def test_every_pushed_frame_is_returned_exactly_once(self):
        for name in ("A", "B"):
            summary = self.analysis.task(name)
            self.assertEqual(summary.frames_pushed, 2, name)
            self.assertEqual(summary.frames_returned, 2, name)
            self.assertEqual(summary.leftovers, (), name)

    def test_total_returns_to_zero_after_both_exit(self):
        last = self.analysis.checkpoints[-1]
        self.assertEqual(last.total, 0)
        self.assertTrue(self.analysis.task("A").exited)
        self.assertTrue(self.analysis.task("B").exited)
        self.assertEqual(self.analysis.violations, ())

    def test_return_after_resume_pops_from_the_running_area_only(self):
        # A resumes at seq 11 with two retained frames; its first return
        # (seq 12) must remove one running frame while B keeps its two.
        at_12 = self.analysis.checkpoint(12)
        self.assertEqual(at_12.task("A").size, 2000)
        self.assertEqual(at_12.task("B").size, 3900)
        self.assertEqual(at_12.total, 5900)

    def test_octothorpe_tail_in_paused_task_releases_once(self):
        trace = """
        spawn A
        run A
        enter main
        pause A
        resume A
        tail spin
        expect 700
        return
        expect 0
        pause A
        exit A
        """
        analysis = analyze(program(), trace)
        summary = analysis.task("A")
        self.assertEqual(summary.frames_pushed, 1)
        self.assertEqual(summary.frames_returned, 1)
        self.assertEqual(summary.tail_replacements, 1)
        self.assertEqual(analysis.checkpoints[-1].total, 0)


if __name__ == "__main__":
    unittest.main()
