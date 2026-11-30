"""Randomized differential tests against the single-process reference.

Each scenario drives a deterministic pseudo-random trajectory of several
logical steps through the sharded coordinator, then compares every step's
normalization numbers and the final running variance with a plain
single-process fold over the *effective* valid samples (padding removed,
superseded attempts dropped, cancelled steps omitted).
"""

from __future__ import annotations

import unittest

import normstats
from helpers import WorkspaceCase
from reference import SplitRNG, ref_mean_popvar, ref_unbiased_var


class DifferentialTests(WorkspaceCase):
    def _scenario(self, seed: int):
        rng = SplitRNG(seed)
        norm = self.normalizer(f"seed{seed}.jsonl")
        effective = []          # every sample that should count, in order
        report = []             # (step, index of event) log for assertions

        for step_index in range(6):
            step = f"step-{step_index}"
            slots = rng.randint(1, 4)
            norm.announce(step, slots)
            cancelled = rng.next() < 0.2
            step_values = []
            for slot in range(1, slots + 1):
                size = rng.randint(0, 5)
                values = [rng.uniform(-3.0, 3.0) for _ in range(size)]
                padding = rng.randint(0, 3)
                # Occasionally re-dispatch: the first report is superseded by
                # a later attempt with a different (also unequal) size.
                if rng.next() < 0.25:
                    norm.reassign(step, slot)
                    late = norm.submit(self.attempt(
                        step, slot, 1,
                        c=self.summary(values, padding=padding)))
                    self.assertEqual(late.status, normstats.STALE)
                    size = rng.randint(0, 5)
                    values = [rng.uniform(-3.0, 3.0) for _ in range(size)]
                    padding = rng.randint(0, 3)
                    used_attempt = 2
                else:
                    used_attempt = 1
                self.assertTrue(norm.submit(self.attempt(
                    step, slot, used_attempt,
                    c=self.summary(values, padding=padding))).accepted)
                step_values.extend(values)
            if cancelled:
                norm.cancel(step)
                report.append((step, None))
            else:
                result = norm.commit(step)
                if step_values:
                    mean, popvar = ref_mean_popvar(step_values)
                    self.assertStatsClose(result.stats, "c", mean, popvar,
                                          count=len(step_values),
                                          msg=f"step {step} seed {seed}")
                else:
                    # Every sample of the step was padding.
                    self.assertIsNone(result.stats["c"].mean)
                    self.assertIsNone(result.stats["c"].population_variance)
                    self.assertEqual(dict(result.skipped_channels),
                                     {"c": "all_padding"})
                effective.extend(step_values)
                report.append((step, (None, None, len(step_values))))

        # Final running variance over all effective samples.
        if len(effective) >= 2:
            self.assertClose(norm.running("c").variance,
                             ref_unbiased_var(effective),
                             msg=f"seed {seed}")
        self.assertEqual(norm.running("c").count, len(effective))

        # Recovery must reproduce the same final state exactly.
        revived = self.normalizer(f"seed{seed}.jsonl")
        self.assertEqual(revived.running("c"), norm.running("c"))
        for step, expected in report:
            self.assertEqual(revived.step_status(step),
                             normstats.CANCELLED if expected is None
                             else normstats.COMMITTED)
        return report

    def test_many_seeded_trajectories(self) -> None:
        for seed in (1, 2, 3, 17, 99, 1234, 20261201):
            with self.subTest(seed=seed):
                self._scenario(seed)


if __name__ == "__main__":
    unittest.main()
