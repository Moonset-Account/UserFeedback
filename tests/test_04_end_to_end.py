"""End-to-end synthetic validation: normal paths, edges, randomized sets."""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import set_reconcile as sr  # noqa: E402


def disjoint_mapping(ids_with_trios, cells_per_bucket):
    """Build an explicit mapping assigning each id a private disjoint trio."""
    mapping = {}
    for i, x in enumerate(ids_with_trios):
        base = 3 * i
        mapping[x] = (base, base + 1, base + 2)
    return sr.ExplicitThreeCellMapping(mapping)


class TestDeterministicNormalPath(unittest.TestCase):
    def test_disjoint_private_cells_full_summary_reconcile(self):
        ids = list(range(1, 7))  # 6 ids -> 18 cells needed
        cfg = sr.ReconcileConfig(
            num_buckets=1,
            cells_per_bucket=18,
            cell_mapping=disjoint_mapping(ids, 18),
        )
        local = {1, 2, 3}
        peer = {3, 4, 5}
        outcome = sr.reconcile_sets(local, peer, candidates=ids, config=cfg)
        self.assertFalse(outcome.used_details, outcome.report.buckets[0].reason)
        self.assertEqual(outcome.detail_buckets, ())
        self.assertTrue(all(r.status == "verified" for r in outcome.report.buckets))
        self.assertEqual(outcome.result.local_only, frozenset({1, 2}))
        self.assertEqual(outcome.result.peer_only, frozenset({4, 5}))
        self.assertEqual(outcome.result.sources[0], "summary_review")

    def test_default_mapping_single_difference_each_bucket(self):
        # One clean differing id per bucket with generous tables.
        cfg = sr.ReconcileConfig(num_buckets=4, cells_per_bucket=12)
        candidates = list(range(64))
        # Pick ids whose default modulo bucket is 0..3 respectively.
        chosen = {}
        for b in range(4):
            for x in range(1000):
                if cfg.bucket_rule.bucket_for(x) == b and x not in chosen:
                    chosen[b] = x
                    break
        local = {chosen[0], chosen[1]}
        peer = {chosen[2], chosen[3]}
        outcome = sr.reconcile_sets(local, peer, candidates=candidates, config=cfg)
        self.assertEqual(outcome.result.local_only, frozenset({chosen[0], chosen[1]}))
        self.assertEqual(outcome.result.peer_only, frozenset({chosen[2], chosen[3]}))
        # With one difference per bucket and 12 cells the summary path succeeds.
        self.assertFalse(outcome.used_details,
                         [ (r.bucket, r.status, r.reason) for r in outcome.report.buckets ])


class TestEdgeCases(unittest.TestCase):
    def test_empty_sets(self):
        cfg = sr.ReconcileConfig(num_buckets=2, cells_per_bucket=5)
        outcome = sr.reconcile_sets([], [], candidates=[1, 2, 3, 4], config=cfg)
        self.assertEqual(set(outcome.result.local_only), set())
        self.assertEqual(set(outcome.result.peer_only), set())
        self.assertFalse(outcome.used_details)
        self.assertTrue(all(r.status == "verified" for r in outcome.report.buckets))

    def test_one_side_empty(self):
        cfg = sr.ReconcileConfig(num_buckets=2, cells_per_bucket=8)
        candidates = list(range(20))
        outcome = sr.reconcile_sets(set(), {3, 7, 11}, candidates=candidates, config=cfg)
        self.assertEqual(outcome.result.local_only, frozenset())
        self.assertEqual(outcome.result.peer_only, frozenset({3, 7, 11}))

        outcome2 = sr.reconcile_sets({3, 7, 11}, set(), candidates=candidates, config=cfg)
        self.assertEqual(outcome2.result.local_only, frozenset({3, 7, 11}))
        self.assertEqual(outcome2.result.peer_only, frozenset())

    def test_identical_sets(self):
        cfg = sr.ReconcileConfig(num_buckets=3, cells_per_bucket=10)
        ids = set(range(50))
        outcome = sr.reconcile_sets(ids, set(ids), candidates=range(50), config=cfg)
        self.assertEqual(outcome.result.local_only, frozenset())
        self.assertEqual(outcome.result.peer_only, frozenset())
        self.assertFalse(outcome.used_details)

    def test_duplicate_input_ids_are_distinct_set(self):
        cfg = sr.ReconcileConfig(num_buckets=1, cells_per_bucket=9)
        outcome = sr.reconcile_sets([1, 1, 1, 2], [1, 2, 2], candidates=[1, 2], config=cfg)
        self.assertEqual(outcome.result.local_only, frozenset())
        self.assertEqual(outcome.result.peer_only, frozenset())


class TestRandomSynthetic(unittest.TestCase):
    def test_many_seeded_scenarios_match_exact_detail_set(self):
        rng = random.Random(20261202)
        for case in range(40):
            num_buckets = rng.choice([1, 2, 3, 4, 8])
            cells_per_bucket = rng.choice([5, 8, 12, 16])
            cfg = sr.ReconcileConfig(
                num_buckets=num_buckets,
                cells_per_bucket=cells_per_bucket,
                check_seed=rng.randrange(1 << 30),
            )
            per_bucket = rng.randint(8, 20)
            candidates = list(range(num_buckets * per_bucket))
            # High overlap with a controlled symmetric difference.
            universe = set(candidates)
            local = set(rng.sample(candidates, rng.randint(0, len(candidates))))
            peer = set(rng.sample(candidates, rng.randint(0, len(candidates))))
            outcome = sr.reconcile_sets(local, peer, candidates=candidates, config=cfg)
            self.assertEqual(
                outcome.result.local_only,
                frozenset(local - peer),
                msg=f"case {case} local mismatch",
            )
            self.assertEqual(
                outcome.result.peer_only,
                frozenset(peer - local),
                msg=f"case {case} peer mismatch",
            )
            # Every bucket contributes and is resolved by review or details.
            self.assertEqual(set(outcome.result.by_bucket), set(range(num_buckets)))
            self.assertTrue(all(
                src in ("summary_review", "details")
                for src in outcome.result.sources.values()
            ))
            if not outcome.used_details:
                self.assertTrue(
                    all(r.status == "verified" for r in outcome.report.buckets),
                    msg=f"case {case}: claimed no details but bucket not verified",
                )

    def test_large_symmetric_difference_uses_details_and_is_exact(self):
        # Tiny tables vs many differences -> peeling must stall and the
        # in-process driver must fall back to exact details and still match.
        cfg = sr.ReconcileConfig(num_buckets=2, cells_per_bucket=4)
        candidates = list(range(60))
        local = set(range(0, 30))
        peer = set(range(30, 60))
        outcome = sr.reconcile_sets(local, peer, candidates=candidates, config=cfg)
        self.assertTrue(outcome.used_details)
        self.assertEqual(outcome.result.local_only, frozenset(local))
        self.assertEqual(outcome.result.peer_only, frozenset(peer))


if __name__ == "__main__":
    unittest.main(verbosity=2)
