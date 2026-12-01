"""Cross-check the pruning planner against an independent brute force.

Random but seeded small traces (up to six allocations, small class sets) are
planned by both engines; the production planner must always match the brute
force optimum on (peak pages, cumulative waste).  Every produced schedule is
also replayed through the independent rule validator.
"""

import _bootstrap  # noqa: F401  (sys.path setup, must precede package imports)

import random
import unittest

from slab_alloc.engine import InfeasibleTrace, replay_and_verify, simulate
from slab_alloc.model import Allocation, SizeClass, alloc, free

from brute_force import brute_force

PAGE_SIZE = 64
CLASS_POOL = [
    SizeClass(8, 1),
    SizeClass(16, 1),
    SizeClass(32, 2),
]


def random_trace(rng: random.Random):
    n = rng.randint(1, 6)
    trace = []
    live = []
    next_id = 0
    while sum(isinstance(e, Allocation) for e in trace) < n:
        if live and rng.random() < 0.45:
            obj = rng.choice(live)
            live.remove(obj)
            trace.append(free(obj))
        else:
            obj = f"o{next_id}"
            next_id += 1
            size = rng.choice([4, 8, 12, 16, 24, 32])
            alignment = rng.choice([1, 1, 1, 8, 16])
            if alignment > PAGE_SIZE:
                alignment = 1
            trace.append(alloc(obj, size, alignment))
            live.append(obj)
    for obj in live:
        trace.append(free(obj))
    return trace


class BruteForceCrossCheckTests(unittest.TestCase):
    def test_planner_matches_brute_force_on_seeded_traces(self):
        rng = random.Random(20261202)
        trials = 150
        for trial in range(trials):
            trace = random_trace(rng)
            width = rng.randint(1, 3)
            cls = tuple(rng.sample(CLASS_POOL, width))
            reference = brute_force(trace, cls, PAGE_SIZE)
            if reference is None:
                with self.assertRaises(InfeasibleTrace):
                    simulate(trace, cls, PAGE_SIZE)
                continue
            sched = simulate(trace, cls, PAGE_SIZE)
            replay_and_verify(trace, sched, cls, PAGE_SIZE)
            self.assertEqual(
                (sched.peak_pages, sched.cumulative_slot_waste),
                reference,
                f"trial {trial} diverged: {trace} classes={cls}",
            )

    def test_replay_validator_detects_tampered_peak(self):
        cls = (SizeClass(8, 1),)
        trace = [alloc("a", 8), free("a")]
        sched = simulate(trace, cls, PAGE_SIZE)
        sched.peak_pages += 1
        with self.assertRaises(AssertionError):
            replay_and_verify(trace, sched, cls, PAGE_SIZE)


if __name__ == "__main__":
    unittest.main()
