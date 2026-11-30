"""Precision and replacement-order matrix: folded merges vs direct builds.

Every scenario is checked against a sketch built directly from the raw hash
values that survive merging, at several target precisions.  The scenarios also
vary the replacement order so the "a new generation completely replaces an old
report, so the result may drop" behaviour is exercised in every arrangement.
"""

import itertools
import random
import unittest

from hll_merge import (
    build_registers,
    compare_with_direct,
    dense_report,
    estimate,
    merge_reports,
    report_from_registers,
    sparse_report,
)

LOW_PRECISIONS = (3, 5, 6, 8, 10)


def hashed_values(n, seed):
    rnd = random.Random(seed)
    return [rnd.getrandbits(64) for _ in range(n)]


def direct_targets(hashes):
    return {p: build_registers(hashes, p) for p in LOW_PRECISIONS}


class PrecisionMatrixTests(unittest.TestCase):
    def test_sparse_and_high_precision_fold_to_every_low_precision(self):
        values = hashed_values(12000, seed=101)
        split = len(values) // 3
        reports = [
            sparse_report("edge", values[:split]),
            dense_report("gen-14", values[split : 2 * split], 14),
            dense_report("gen-11", values[2 * split :], 11),
        ]
        direct = direct_targets(values)
        for p_low in LOW_PRECISIONS:
            merged = merge_reports(reports, p_low)
            self.assertEqual(merged.registers, tuple(direct[p_low]), msg=f"p_low={p_low}")
            self.assertTrue(compare_with_direct(merged)["match"], msg=f"p_low={p_low}")

    def test_same_report_folds_identically_regardless_of_order(self):
        values = hashed_values(5000, seed=202)
        a, b, c = values[:2000], values[2000:3500], values[3500:]
        reports = [
            dense_report("s1", a, 11),
            sparse_report("s2", b),
            dense_report("s3", c, 13),
        ]
        direct = direct_targets(values)
        for p_low in LOW_PRECISIONS:
            baseline = merge_reports(reports, p_low).registers
            for permutation in itertools.permutations(reports):
                self.assertEqual(
                    merge_reports(permutation, p_low).registers,
                    tuple(direct[p_low]),
                    msg=f"p_low={p_low} perm={[r.shard_id for r in permutation]}",
                )
                self.assertEqual(merge_reports(permutation, p_low).registers, baseline)

    def test_fold_preserves_estimate_across_precisions(self):
        values = hashed_values(20000, seed=303)
        report = dense_report("wide", values, 16)
        estimates = []
        for p_low in LOW_PRECISIONS:
            estimates.append(estimate(merge_reports([report], p_low).registers))
        # Folding is exact per precision; larger p should track the true count
        # better, so the estimates must stay in a plausible band.
        for value in estimates:
            self.assertGreater(value, 0.5 * len(values))
            self.assertLess(value, 2.0 * len(values))


class ReplacementOrderTests(unittest.TestCase):
    def _generations(self):
        base = hashed_values(3000, seed=404)
        gen2 = hashed_values(1200, seed=405)
        gen3 = hashed_values(800, seed=406)
        return base, gen2, gen3

    def test_every_replacement_arrangement_matches_surviving_hashes(self):
        base, gen2, gen3 = self._generations()
        # s1 is delivered three times; the last delivery is what survives.
        # s2 is stable and must stay present in every arrangement.
        stable = hashed_values(700, seed=407)
        deliveries = {
            "s1-a": dense_report("s1", base, 12),
            "s1-b": sparse_report("s1", gen2),
            "s1-c": dense_report("s1", gen3, 10),
            "s2": sparse_report("s2", stable),
        }
        # Placements of the three s1 generations among the stable report.
        labels = ["s1-a", "s1-b", "s1-c", "s2"]
        terminal = ["s1-a", "s1-b", "s1-c"]
        seen_terminal = set()
        direct = {}
        for arrangement in itertools.permutations(labels):
            if arrangement[-1] not in terminal:
                continue  # make sure the surviving s1 generation varies
            reports = [deliveries[label] for label in arrangement]
            last_s1 = [label for label in arrangement if label.startswith("s1")][-1]
            expected_hashes = sorted(
                set(stable)
                | set(
                    {
                        "s1-a": base,
                        "s1-b": gen2,
                        "s1-c": gen3,
                    }[last_s1]
                )
            )
            for p_low in LOW_PRECISIONS:
                merged = merge_reports(reports, p_low)
                self.assertEqual(
                    list(merged.live_hashes), expected_hashes, msg=arrangement
                )
                self.assertEqual(
                    merged.registers,
                    tuple(build_registers(expected_hashes, p_low)),
                    msg=f"{arrangement} p_low={p_low}",
                )
                direct.setdefault(last_s1, set()).add(estimate(merged.registers))
            seen_terminal.add(last_s1)
        self.assertEqual(seen_terminal, {"s1-a", "s1-b", "s1-c"})

    def test_replacement_can_lower_the_estimate_at_any_precision(self):
        # Built at p=8 so they can be folded to any p_low in (4, 5, 6, 8).
        peak = 0x3000000000000001  # bucket 0x30, rho 56; bucket 3 rho 60 after fold
        low = 0x4880000000000000  # bucket 0x48, rho 1
        for p_low in (4, 5, 6, 8):
            before = merge_reports(
                [dense_report("s1", [peak], 8), dense_report("s2", [low], 8)], p_low
            )
            after = merge_reports(
                [
                    dense_report("s1", [peak], 8),
                    dense_report("s2", [low], 8),
                    dense_report("s1", [low], 8),
                ],
                p_low,
            )
            self.assertGreater(before.estimate(), after.estimate(), msg=f"p={p_low}")

    def test_max_owner_replaced_goes_down_but_other_shard_holds(self):
        owner_hash = 0x3000000000000001
        other_hash = 0x4800000000000000
        # Replace s1 (which owned the max) with a report without that hash.
        # s2 still holds its value, so the register must fall to s2's level.
        before = merge_reports(
            [dense_report("s1", [owner_hash], 8), sparse_report("s2", [other_hash])], 4
        )
        after = merge_reports(
            [
                dense_report("s1", [owner_hash], 8),
                sparse_report("s2", [other_hash]),
                sparse_report("s1", [other_hash]),
            ],
            4,
        )
        self.assertEqual(before.registers[0x3], 60)
        self.assertEqual(after.registers[0x3], 0)
        self.assertEqual(after.registers[0x4], 1)
        self.assertLess(after.estimate(), before.estimate())


class DirectBuildComparisonTests(unittest.TestCase):
    def test_sparse_only_matches_dense_only(self):
        values = hashed_values(6000, seed=505)
        half = len(values) // 2
        for p_low in LOW_PRECISIONS:
            sparse_merge = merge_reports([sparse_report("a", values)], p_low)
            dense_merge = merge_reports([dense_report("a", values, 12)], p_low)
            self.assertEqual(sparse_merge.registers, dense_merge.registers)
            self.assertEqual(
                sparse_merge.registers, tuple(build_registers(values, p_low))
            )

    def test_opaque_reports_still_merge_but_cannot_be_cross_checked(self):
        values = hashed_values(1000, seed=606)
        registers = build_registers(values, 6)
        opaque = report_from_registers("opaque", registers, 6)
        merged = merge_reports([opaque], 4)
        self.assertEqual(
            merged.registers,
            tuple(
                merge_reports([report_from_registers("x", registers, 6)], 4).registers
            ),
        )
        self.assertFalse(merged.verifiable)
        with self.assertRaises(ValueError):
            compare_with_direct(merged)


if __name__ == "__main__":
    unittest.main()
