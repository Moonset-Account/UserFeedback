"""The task's qualitative warning: two shortest runs under size-priority
greedy selection are not always the right first merge once equal keys are
RLE-encoded and key intersection changes every later segment's bytes.

The frozen 4-run synthetic case below was found by exhaustive comparison and
is independently verified by the brute-force suite.
"""

import unittest

from external_plan import plan_merges, recompute_plan
from external_plan.codec import DEFAULT_CODEC

from _support import codec_sizes, make_runs


TRAP_COUNTS = [
    {0: 1, 1: 1, 2: 3, 3: 1, 4: 1, 5: 2},          # r0 size 18
    {0: 2, 1: 3, 2: 3, 3: 3, 4: 2, 5: 1, 6: 3},     # r1 size 21 (superset-ish)
    {9: 2, 10: 1, 16: 1, 18: 3, 21: 2, 27: 2},      # r2 size 18
    {1: 2, 2: 1, 6: 2, 9: 1},                        # r3 size 12 (shortest)
]


def greedy_size_first_total(runs, codec=DEFAULT_CODEC):
    """Classic Huffman-style size priority: merge the two smallest live
    segments (ties broken by mask), binary only.  Returns total bytes and the
    first merged mask pair."""
    sizes = codec_sizes(runs, codec)
    n = len(runs)
    live = [(1 << i, sizes[1 << i]) for i in range(n)]
    total = 0
    first_pair = None
    while len(live) > 1:
        live.sort(key=lambda item: (item[1], item[0]))
        (m1, s1), (m2, s2) = live[0], live[1]
        if first_pair is None:
            first_pair = (m1, m2)
        union = m1 | m2
        out = sizes[union]
        total += s1 + s2 + out  # this step's read + write
        live = live[2:] + [(union, out)]
    return total, first_pair


class TestSizePriorityIsNotOptimal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = make_runs(TRAP_COUNTS)
        cls.sizes = codec_sizes(cls.runs)
        cls.plan = plan_merges(cls.runs, fan_in=2)
        cls.greedy_total, cls.greedy_first = greedy_size_first_total(cls.runs)

    def test_size_landscape(self):
        self.assertEqual(self.sizes[1 << 3], 12)   # shortest run r3
        self.assertEqual(self.sizes[1 << 0], 18)   # r0
        self.assertEqual(self.sizes[1 << 2], 18)  # r2
        self.assertEqual(self.sizes[1 << 1], 21)   # r1

    def test_greedy_first_pair_is_the_shortest_two(self):
        # Greedy picks r3 (12 B) and the mask-tie-smallest 18 B run r0.
        self.assertEqual(set(self.greedy_first), {0b1000, 0b0001})

    def test_planner_beats_greedy(self):
        # Exhaustive optimum = 198 B; size-priority greedy = 234 B.
        self.assertEqual(self.plan.total_bytes, 198)
        self.assertEqual(self.greedy_total, 234)
        self.assertLess(self.plan.total_bytes, self.greedy_total)
        self.assertEqual(self.greedy_total - self.plan.total_bytes, 36)

    def test_planner_first_merge_is_not_the_two_shortest(self):
        first_mask = self.plan.steps[0].output_mask
        self.assertEqual(first_mask, 0b0011)  # r0 + r1: heavy key overlap
        leaves = {i for i in range(4) if first_mask & (1 << i)}
        self.assertEqual(leaves, {0, 1})
        shortest_two = {3, 0}
        self.assertNotEqual(leaves, shortest_two)
        # The chosen first merge has a smaller produced segment than greedy's
        # first merge despite reading a larger total input.
        chosen_out = self.sizes[first_mask]
        greedy_out = self.sizes[self.greedy_first[0] | self.greedy_first[1]]
        self.assertLess(chosen_out, greedy_out)

    def test_plan_audits_and_counts_are_complete(self):
        report = recompute_plan(self.plan)
        self.assertTrue(report.ok, msg=report.errors)
        expected = {}
        for run in self.runs:
            for key, count in run.counts.items():
                expected[key] = expected.get(key, 0) + count
        self.assertEqual(self.plan.final_counts, expected)
        # Three binary merge steps for four leaves.
        self.assertEqual(len(self.plan.steps), 3)
        self.assertEqual(
            [s.kind for s in self.plan.steps],
            ["intermediate", "intermediate", "final"],
        )


if __name__ == "__main__":
    unittest.main()
