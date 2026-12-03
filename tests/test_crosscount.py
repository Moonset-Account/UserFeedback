"""End-to-end tests for the two-institution flag cross-count application."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rss_crosscount.crosscount import cross_count, synthetic_flags
from rss_crosscount.engine import Analyzer, RSSCalculator
from rss_crosscount.sharing import reconstruct_shares


class TestSyntheticData(unittest.TestCase):
    def test_modes_and_determinism(self):
        for mode in ("random", "identical", "disjoint", "all", "none"):
            a1, b1 = synthetic_flags(10, seed=7, mode=mode)
            a2, b2 = synthetic_flags(10, seed=7, mode=mode)
            self.assertEqual((a1, b1), (a2, b2))
            self.assertEqual(len(a1), 10)
            self.assertTrue(all(v in (0, 1) for v in a1 + b1))

        a, b = synthetic_flags(8, seed=1, mode="all")
        self.assertEqual((a, b), ([1] * 8, [1] * 8))
        a, b = synthetic_flags(8, seed=1, mode="none")
        self.assertEqual((a, b), ([0] * 8, [0] * 8))
        a, b = synthetic_flags(8, seed=1, mode="disjoint")
        self.assertEqual(sum(x * y for x, y in zip(a, b)), 0)

    def test_bad_length(self):
        with self.assertRaises(ValueError):
            synthetic_flags(-1)


class TestCrossCountScenarios(unittest.TestCase):
    def _check(self, a, b, p, circuit_id="cc"):
        res = cross_count(a, b, p=p, circuit_id=circuit_id)
        exact = sum(x * y for x, y in zip(a, b))
        self.assertEqual(res.cross_exact, exact)
        self.assertEqual(res.cross_residue, exact % p)
        self.assertEqual(res.total_a_exact, sum(a))
        self.assertEqual(res.total_b_exact, sum(b))
        self.assertEqual(res.total_a_residue, sum(a) % p)
        self.assertEqual(res.total_b_residue, sum(b) % p)
        # The analyzer endpoint reconstructs solely from the three shares.
        analyzer = Analyzer(p)
        self.assertEqual(analyzer.from_report(res.report), exact % p)
        self.assertEqual(len(res.shares), 3)
        self.assertEqual(reconstruct_shares(res.shares, p), exact % p)
        return res

    def test_normal_random_synthetic(self):
        a, b = synthetic_flags(8, seed=20261204, mode="random")
        self._check(a, b, p=13)

    def test_seeded_random_matrix(self):
        for seed in range(12):
            n = [0, 1, 2, 3, 5, 8][seed % 6]
            a, b = synthetic_flags(n, seed=seed, mode="random")
            # p must exceed the count bound for exact integer reconstruction.
            p = 101 if n <= 8 else 13
            self._check(a, b, p=p, circuit_id=f"cc-{seed}")

    def test_all_overlap(self):
        a, b = synthetic_flags(6, seed=1, mode="all")
        res = self._check(a, b, p=7)  # count 6 < 7 -> exact
        self.assertEqual(res.cross_residue, 6)

    def test_identical_subset(self):
        a, b = synthetic_flags(12, seed=5, mode="identical")
        exact = sum(a)
        res = self._check(a, b, p=101)
        self.assertEqual(res.cross_residue, exact)

    def test_disjoint(self):
        a, b = synthetic_flags(10, seed=3, mode="disjoint")
        res = self._check(a, b, p=7)
        self.assertEqual(res.cross_exact, 0)
        self.assertEqual(res.cross_residue, 0)

    def test_none(self):
        a, b = synthetic_flags(5, seed=1, mode="none")
        self._check(a, b, p=7)

    def test_empty_sample_set(self):
        res = cross_count([], [], p=7, circuit_id="empty")
        self.assertEqual(res.sample_count, 0)
        self.assertEqual(res.cross_exact, 0)
        self.assertEqual(res.cross_residue, 0)
        self.assertEqual(res.shares and sum(res.shares) % 7, 0)

    def test_single_sample_boundary(self):
        self.assertEqual(cross_count([1], [1], p=2, circuit_id="s11").cross_residue, 1)
        self.assertEqual(cross_count([1], [0], p=2, circuit_id="s10").cross_residue, 0)
        self.assertEqual(cross_count([0], [1], p=2, circuit_id="s01").cross_residue, 0)
        self.assertEqual(cross_count([0], [0], p=2, circuit_id="s00").cross_residue, 0)

    def test_small_field_modulo_wrap(self):
        # Six overlapping flags in p=5: exact cross count 6 -> residue 1.
        a, b = synthetic_flags(6, seed=1, mode="all")
        res = cross_count(a, b, p=5, circuit_id="wrap5")
        self.assertEqual(res.cross_exact, 6)
        self.assertEqual(res.cross_residue, 6 % 5)
        # p=2 parity of three intersections.
        a3 = [1, 1, 1]
        res2 = cross_count(a3, a3, p=2, circuit_id="wrap2")
        self.assertEqual(res2.cross_exact, 3)
        self.assertEqual(res2.cross_residue, 1)
        # p=3 with 4 intersections -> 1.
        res3 = cross_count([1] * 4, [1] * 4, p=3, circuit_id="wrap3")
        self.assertEqual(res3.cross_residue, 4 % 3)

    def test_bit_circuit_is_and_xor_semantics(self):
        # In F_2 multiplication is AND and addition is XOR; the cross-count
        # sum of ANDs reduces to the parity of intersections.
        a = [1, 0, 1, 1, 0]
        b = [1, 1, 1, 0, 1]
        # intersections at j=0,2 -> count 2 -> parity 0 in F_2.
        res = cross_count(a, b, p=2, circuit_id="bit")
        self.assertEqual(res.cross_exact, 2)
        self.assertEqual(res.cross_residue, 0)


class TestManualScheduleCrossCircuit(unittest.TestCase):
    """Build the cross circuit with explicit prepare/deliver + redelivery."""

    def test_manual_schedule_with_redelivery_each_gate(self):
        a, b = synthetic_flags(5, seed=99, mode="random")
        p = 7
        eng = RSSCalculator(p=p, seed=4242)
        cid = eng.create_circuit("manual-cross")

        prod = []
        for j, (xa, xb) in enumerate(zip(a, b)):
            wa = eng.add_input(cid, f"A_{j}", xa)
            wb = eng.add_input(cid, f"B_{j}", xb)
            run = eng.prepare_mul(cid, f"AND_{j}", wa, wb)
            # Deliver this gate immediately, then re-deliver once by number.
            eng.deliver_gate(cid, f"AND_{j}")
            eng.redeliver_gate(cid, f"AND_{j}")
            self.assertEqual(len(run.envelopes), 3)
            prod.append(f"AND_{j}")

        total = prod[0]
        for j in range(1, len(prod)):
            total = eng.add(cid, f"SUM_{j}", total, prod[j])

        exact = sum(x * y for x, y in zip(a, b))
        self.assertEqual(eng.accept(cid, total), exact % p)
        # Each of the 5 gates had 3 messages redelivered once -> 15 dups.
        self.assertEqual(sum(party.duplicate_count for party in eng.parties), 15)
        # The analyzer gets only the final report.
        report = eng.output_report(cid, total)
        self.assertEqual(Analyzer(p).reconstruct(report.shares), exact % p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
