"""Tests for cold/hot affinity timing and parallel round accounting."""

import unittest

from pipeorch.cost import all_batches, slot_duration, time_round
from pipeorch.model import BuildConfig, ImageStartTime, Instance


def _two_image_instance():
    configs = [
        BuildConfig("a", {"k": "1"}, "imgA", build_time=1.0),
        BuildConfig("b", {"k": "2"}, "imgB", build_time=2.0),
    ]
    times = {
        "imgA": ImageStartTime(cold=100.0, hot=10.0),
        "imgB": ImageStartTime(cold=80.0, hot=8.0),
    }
    return Instance(configs=configs, conditions=[], image_times=times)


class TestSlotTiming(unittest.TestCase):
    def setUp(self):
        self.inst = _two_image_instance()
        self.a = self.inst.config("a")
        self.b = self.inst.config("b")

    def test_first_use_on_slot_is_cold(self):
        dur, is_cold = slot_duration(self.a, None, self.inst)
        self.assertTrue(is_cold)
        self.assertEqual(dur, 100.0 + 1.0)  # cold start + build_time

    def test_same_image_consecutive_use_is_hot(self):
        dur, is_cold = slot_duration(self.a, "imgA", self.inst)
        self.assertFalse(is_cold)
        self.assertEqual(dur, 10.0 + 1.0)

    def test_different_image_after_same_slot_is_cold(self):
        dur, is_cold = slot_duration(self.b, "imgA", self.inst)
        self.assertTrue(is_cold)
        self.assertEqual(dur, 80.0 + 2.0)

    def test_round_duration_is_max_of_parallel_slots(self):
        timing = time_round(self.inst, ("a", "b"), (None, None), round_index=0)
        self.assertEqual(timing.duration, max(101.0, 82.0))
        self.assertEqual(timing.last_images, ("imgA", "imgB"))
        modes = {s.slot: (s.cold, s.duration) for s in timing.slots}
        self.assertEqual(modes[0], (True, 101.0))
        self.assertEqual(modes[1], (True, 82.0))

    def test_affinity_accumulates_across_rounds_same_slot(self):
        # Round 1: slot0 runs a (cold), slot1 runs b (cold).
        r1 = time_round(self.inst, ("a", "b"), (None, None))
        self.assertEqual(r1.duration, 101.0)
        # Round 2: slot0 runs a again -> hot; slot1 runs a (image switch) -> cold.
        r2 = time_round(self.inst, ("a", "a"), r1.last_images, round_index=1)
        by_slot = {s.slot: s for s in r2.slots}
        self.assertFalse(by_slot[0].cold)
        self.assertEqual(by_slot[0].start_cost, 10.0)
        self.assertTrue(by_slot[1].cold)
        self.assertEqual(by_slot[1].start_cost, 100.0)
        # Round is parallel: bottleneck is the cold second slot.
        self.assertEqual(r2.duration, max(11.0, 101.0))
        # Last images updated even for the hot slot.
        self.assertEqual(r2.last_images, ("imgA", "imgA"))

    def test_idle_slot_keeps_affinity_state(self):
        r1 = time_round(self.inst, ("a", "b"), (None, None))
        # Round 2 uses only slot 0; slot 1 idle and retains imgB.
        r2 = time_round(self.inst, ("a", None), r1.last_images)
        self.assertEqual(len(r2.slots), 2)
        idle = r2.slots[1]
        self.assertIsNone(idle.config_id)
        self.assertEqual(idle.duration, 0.0)
        self.assertEqual(r2.last_images, ("imgA", "imgB"))
        # Round 3: slot1 runs b again -> consecutive build on that slot with
        # the same image (idle round in between does not change state) -> hot.
        r3 = time_round(self.inst, (None, "b"), r2.last_images)
        self.assertFalse(r3.slots[1].cold)
        self.assertEqual(r3.slots[1].start_cost, 8.0)

    def test_batch_length_must_match_slots(self):
        with self.assertRaises(ValueError):
            time_round(self.inst, ("a",), (None, None))

    def test_batches_enumeration_deterministic_and_complete(self):
        batches = all_batches(self.inst)
        # 3 choices per slot (None, a, b)^2 minus all-idle = 8.
        self.assertEqual(len(batches), 3**2 - 1)
        self.assertIn(("a", "a"), batches)  # duplicates allowed by default
        # Canonical deterministic order (None sorts before any id).
        sort_key = lambda b: tuple("" if c is None else c for c in b)
        self.assertEqual(batches, tuple(sorted(batches, key=sort_key)))
        self.assertEqual(batches, all_batches(self.inst))
        distinct = all_batches(self.inst, allow_duplicate_configs=False)
        self.assertNotIn(("a", "a"), distinct)
        self.assertIn(("a", "b"), distinct)
        self.assertIn((None, "a"), distinct)
        self.assertTrue(all(len(b) == 2 for b in distinct))
        self.assertTrue(all(any(c is not None for c in b) for b in distinct))

    def test_batch_guard_rejects_unknown_config(self):
        with self.assertRaises(KeyError):
            time_round(self.inst, ("nope", None), (None, None))


if __name__ == "__main__":
    unittest.main()
