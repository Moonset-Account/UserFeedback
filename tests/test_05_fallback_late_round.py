"""Fallback protocol and old-round late detail-response tests.

Covers the task's hardest requirements:

* peeling stall / bucket digest mismatch -> detail requested only for the
  affected buckets;
* bucket-level review gate: peeled items are not final until review passes or
  exact details are applied;
* round id + checkpoint (including JSON persistence and process restart) so a
  late detail response for an old round still yields exactly the same final
  add/remove sets as an exact detail exchange;
* interleaving with a newer round, duplicate response delivery, and both
  request directions;
* defensive handling of unknown rounds / request ids.
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import set_reconcile as sr  # noqa: E402


# ---------------------------------------------------------------------------
# Scenario builders
# ---------------------------------------------------------------------------

def mixed_selective_config():
    """Two buckets. Bucket 0 has an ambiguous overlapping mapping (stall);
    bucket 1 has private trios so its single difference peels and reviews."""
    mapping = sr.ExplicitThreeCellMapping({
        # bucket 0 (even ids) -- all share cells 0..2 -> crafted stall
        2: (0, 1, 2), 4: (0, 1, 2), 6: (0, 1, 2), 8: (0, 1, 2),
        # bucket 1 (odd ids) -- private disjoint trios
        101: (0, 1, 2), 103: (3, 4, 5), 105: (6, 7, 8), 107: (9, 10, 11),
    })
    return sr.ReconcileConfig(num_buckets=2, cells_per_bucket=12, cell_mapping=mapping)


def clean_two_bucket_config():
    """Every id has a private disjoint trio inside its bucket."""
    mapping = sr.ExplicitThreeCellMapping({
        2: (0, 1, 2), 4: (3, 4, 5), 6: (6, 7, 8), 8: (9, 10, 11),
        101: (0, 1, 2), 103: (3, 4, 5), 105: (6, 7, 8), 107: (9, 10, 11),
    })
    return sr.ReconcileConfig(num_buckets=2, cells_per_bucket=12, cell_mapping=mapping)


def late_round_config():
    """One bucket: R1 ids share a trio (stall), R2 ids have private trios."""
    mapping = sr.ExplicitThreeCellMapping({
        2: (0, 1, 2), 4: (0, 1, 2), 6: (0, 1, 2), 8: (0, 1, 2),
        10: (3, 4, 5), 11: (6, 7, 8), 12: (9, 10, 11),
    })
    return sr.ReconcileConfig(num_buckets=1, cells_per_bucket=12, cell_mapping=mapping)


CANDIDATES_MIXED = [2, 4, 6, 8, 101, 103, 105, 107]
R1_CANDIDATES = [2, 4, 6, 8]
R2_CANDIDATES = [10, 11, 12]


def wire_copy(message):
    """Simulate crossing a serialization boundary."""
    if isinstance(message, sr.SummaryMessage):
        return sr.SummaryMessage.from_bytes(message.to_bytes())
    return type(message).from_dict(message.to_dict())


# ---------------------------------------------------------------------------
# Selective detail fallback
# ---------------------------------------------------------------------------

class TestSelectiveDetailFallback(unittest.TestCase):
    def test_stall_in_one_bucket_requests_only_that_bucket(self):
        cfg = mixed_selective_config()
        store_a = sr.MemoryCheckpointStore()
        store_b = sr.MemoryCheckpointStore()
        A = sr.ReconciliationEndpoint("A", cfg, store_a)
        B = sr.ReconciliationEndpoint("B", cfg, store_b)
        rid = sr.RoundId.create(1, nonce="a" * 32).value

        A.open_round(round_id=rid, candidates=CANDIDATES_MIXED, local_confirmed={2, 4, 101})
        B.open_round(round_id=rid, candidates=CANDIDATES_MIXED, local_confirmed={6, 103})

        report = A.receive_summary(rid, wire_copy(B.build_summary(rid)))
        statuses = {r.bucket: r.status for r in report.buckets}
        self.assertEqual(statuses, {0: "needs_details", 1: "verified"})
        self.assertIn("residual", report.bucket_report(0).reason)
        self.assertEqual(report.buckets_needing_details(), [0])

        # Gate: round is not final until the detail response arrives.
        self.assertFalse(A.is_finalized(rid))
        with self.assertRaises(sr.RoundNotFinalizedError):
            A.final_result(rid)

        request = A.create_detail_request(rid)
        self.assertEqual(request.buckets, [0])  # only the affected bucket
        self.assertEqual(len(request.request_id), 32)

        response = wire_copy(B.answer_detail_request(request))
        self.assertEqual(response.buckets, {0: [6]})  # B's exact bucket-0 list

        final = A.receive_detail_response(response)
        self.assertEqual(final.local_only, frozenset({2, 4, 101}))
        self.assertEqual(final.peer_only, frozenset({6, 103}))
        self.assertEqual(final.sources[0], "details")
        self.assertEqual(final.sources[1], "summary_review")

        # Oracle: identical to a full exact detail-set comparison.
        lo, po = sr.exact_bucket_diff({2, 4, 101}, {6, 103})
        self.assertEqual(set(final.local_only), lo)
        self.assertEqual(set(final.peer_only), po)

    def test_digest_mismatch_requests_only_mismatched_bucket(self):
        cfg = clean_two_bucket_config()
        A = sr.ReconciliationEndpoint("A", cfg, sr.MemoryCheckpointStore())
        B = sr.ReconciliationEndpoint("B", cfg, sr.MemoryCheckpointStore())
        rid = sr.RoundId.create(1, nonce="b" * 32).value
        A.open_round(round_id=rid, candidates=CANDIDATES_MIXED, local_confirmed={2, 4, 101})
        B.open_round(round_id=rid, candidates=CANDIDATES_MIXED, local_confirmed={4, 6, 103})

        good_summary = B.build_summary(rid)
        # Corrupt only bucket 1's list digest in transit.
        corrupted = sr.SummaryMessage.from_dict(good_summary.to_dict())
        corrupted.buckets[1].list_digest = sr.ListDigest(rid, 1, 4, 0)

        report = A.receive_summary(rid, corrupted)
        r0 = report.bucket_report(0)
        r1 = report.bucket_report(1)
        self.assertEqual(r0.status, "verified")
        self.assertTrue(r0.review_ok)
        self.assertEqual(r1.status, "needs_details")
        self.assertFalse(r1.review_ok)
        self.assertIn("mismatch", r1.reason)
        self.assertEqual(report.buckets_needing_details(), [1])

        request = A.create_detail_request(rid)
        self.assertEqual(request.buckets, [1])
        response = B.answer_detail_request(request)
        final = A.receive_detail_response(wire_copy(response))
        self.assertEqual(final.local_only, frozenset({2, 101}))
        self.assertEqual(final.peer_only, frozenset({6, 103}))
        self.assertEqual(final.sources[0], "summary_review")
        self.assertEqual(final.sources[1], "details")

    def test_create_request_without_needed_buckets_is_error(self):
        cfg = sr.ReconcileConfig(
            num_buckets=1,
            cells_per_bucket=9,
            cell_mapping=sr.ExplicitThreeCellMapping({1: (0, 1, 2), 2: (3, 4, 5)}),
        )
        A = sr.ReconciliationEndpoint("A", cfg, sr.MemoryCheckpointStore())
        B = sr.ReconciliationEndpoint("B", cfg, sr.MemoryCheckpointStore())
        rid = "R00000001-" + "c" * 32
        A.open_round(round_id=rid, candidates=[1, 2], local_confirmed={1})
        B.open_round(round_id=rid, candidates=[1, 2], local_confirmed={2})
        A.receive_summary(rid, B.build_summary(rid))
        self.assertTrue(A.is_finalized(rid))
        with self.assertRaises(sr.ReconcileError):
            A.create_detail_request(rid)


# ---------------------------------------------------------------------------
# Old-round late response with checkpoint / restart / interleaving
# ---------------------------------------------------------------------------

class TestLateOldRoundResponse(unittest.TestCase):
    def test_late_response_after_new_round_and_restart_matches_details(self):
        cfg = late_round_config()
        with tempfile.TemporaryDirectory() as tmp:
            path_a = os.path.join(tmp, "broker-A-checkpoints.json")
            path_b = os.path.join(tmp, "broker-B-checkpoints.json")
            store_a = sr.JsonCheckpointStore(path_a)
            store_b = sr.JsonCheckpointStore(path_b)
            A = sr.ReconciliationEndpoint("A", cfg, store_a)
            B = sr.ReconciliationEndpoint("B", cfg, store_b)

            rid1 = sr.RoundId.create(1, nonce="1" * 32).value
            rid2 = sr.RoundId.create(2, nonce="2" * 32).value

            # ---- Round 1: stalls -> detail request; response delayed ----
            A.open_round(round_id=rid1, candidates=R1_CANDIDATES, local_confirmed={2, 4})
            B.open_round(round_id=rid1, candidates=R1_CANDIDATES, local_confirmed={6})

            rep1 = A.receive_summary(rid1, wire_copy(B.build_summary(rid1)))
            self.assertEqual(rep1.buckets_needing_details(), [0])
            request = A.create_detail_request(rid1)
            response = wire_copy(B.answer_detail_request(request))
            self.assertEqual(response.buckets, {0: [6]})

            # ---- Round 2 opens and fully reconciles via summaries ----
            A.open_round(round_id=rid2, candidates=R2_CANDIDATES, local_confirmed={10})
            B.open_round(round_id=rid2, candidates=R2_CANDIDATES, local_confirmed={11})
            rep2 = A.receive_summary(rid2, wire_copy(B.build_summary(rid2)))
            self.assertEqual(rep2.buckets[0].status, "verified")
            self.assertTrue(A.is_finalized(rid2))

            # ---- A restarts from its JSON checkpoint store ----
            restored_cfg = sr.ReconcileConfig.from_dict(store_a.get(rid1).config)
            restarted_store = sr.JsonCheckpointStore(path_a)
            A2 = sr.ReconciliationEndpoint("A2", restored_cfg, restarted_store)
            self.assertEqual(set(A2.list_rounds()), {rid1, rid2})
            pending = A2.get_round(rid1).pending_requests
            self.assertEqual(list(pending.keys()), [request.request_id])

            # ---- The old-round detail response finally arrives ----
            final1 = A2.receive_detail_response(response)
            self.assertEqual(final1.round_id, rid1)
            self.assertEqual(set(final1.local_only), {2, 4})
            self.assertEqual(set(final1.peer_only), {6})
            # Same result as comparing the exact detail set directly.
            lo, po = sr.exact_bucket_diff({2, 4}, response.buckets[0])
            self.assertEqual(set(final1.local_only), lo)
            self.assertEqual(set(final1.peer_only), po)

            # Newer round is untouched and still correct.
            final2 = A2.final_result(rid2)
            self.assertEqual(set(final2.local_only), {10})
            self.assertEqual(set(final2.peer_only), {11})
            self.assertEqual(final2.sources[0], "summary_review")

            # Duplicate delivery of the same old response is idempotent.
            again = A2.receive_detail_response(wire_copy(response))
            self.assertEqual(again.as_dict(), final1.as_dict())

            # Checkpoint file records both rounds and the finalized old round.
            with open(path_a, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual(doc["format"], "set-reconcile-checkpoints/v1")
            phases = {rid: cp["phase"] for rid, cp in doc["rounds"].items()}
            self.assertEqual(phases[rid1], "finalized")
            self.assertEqual(phases[rid2], "finalized")
            cp1 = doc["rounds"][rid1]
            self.assertEqual(cp1["pending_requests"], {})
            self.assertIn(request.request_id, cp1["applied_requests"])
            self.assertEqual(cp1["final_diff"]["local_only"], [2, 4])
            self.assertEqual(cp1["final_diff"]["peer_only"], [6])

    def test_late_response_in_other_direction(self):
        # B is the requester; A holds the exact detail set.
        cfg = late_round_config()
        A = sr.ReconciliationEndpoint("A", cfg, sr.MemoryCheckpointStore())
        B = sr.ReconciliationEndpoint("B", cfg, sr.MemoryCheckpointStore())
        rid1 = sr.RoundId.create(1, nonce="3" * 32).value
        rid2 = sr.RoundId.create(2, nonce="4" * 32).value

        A.open_round(round_id=rid1, candidates=R1_CANDIDATES, local_confirmed={6})
        B.open_round(round_id=rid1, candidates=R1_CANDIDATES, local_confirmed={2, 4})
        B.receive_summary(rid1, A.build_summary(rid1))
        request = B.create_detail_request(rid1)
        response = A.answer_detail_request(request)

        # Newer round interleaves.
        A.open_round(round_id=rid2, candidates=R2_CANDIDATES, local_confirmed={12})
        B.open_round(round_id=rid2, candidates=R2_CANDIDATES, local_confirmed={10, 11})
        B.receive_summary(rid2, A.build_summary(rid2))
        self.assertTrue(B.is_finalized(rid2))

        # Late R1 reply arrives at B.
        final1 = B.receive_detail_response(response)
        self.assertEqual(set(final1.local_only), {2, 4})  # B's own confirmed only
        self.assertEqual(set(final1.peer_only), {6})      # A's detail set
        lo, po = sr.exact_bucket_diff({2, 4}, response.buckets[0])
        self.assertEqual(set(final1.local_only), lo)
        self.assertEqual(set(final1.peer_only), po)
        final2 = B.final_result(rid2)
        self.assertEqual(set(final2.local_only), {10, 11})
        self.assertEqual(set(final2.peer_only), {12})


class TestProtocolDefensiveCases(unittest.TestCase):
    def test_response_for_unknown_round_raises(self):
        A = sr.ReconciliationEndpoint("A", sr.ReconcileConfig(), sr.MemoryCheckpointStore())
        response = sr.DetailResponse(
            round_id="R00000099-" + "f" * 32, request_id="q", buckets={0: [1]}
        )
        with self.assertRaises(sr.UnknownRoundError):
            A.receive_detail_response(response)

    def test_response_for_unknown_request_id_raises(self):
        cfg = sr.ReconcileConfig(num_buckets=1, cells_per_bucket=3,
                                 cell_mapping=sr.ConstantThreeCellMapping((0, 1, 2)))
        A = sr.ReconciliationEndpoint("A", cfg, sr.MemoryCheckpointStore())
        rid = "R00000001-" + "d" * 32
        A.open_round(round_id=rid, candidates=[1, 2], local_confirmed={1})
        response = sr.DetailResponse(round_id=rid, request_id="bogus", buckets={0: [2]})
        with self.assertRaises(sr.DetailProtocolError):
            A.receive_detail_response(response)

    def test_checkpoint_store_listing_and_memory_isolation(self):
        store = sr.MemoryCheckpointStore()
        ep = sr.ReconciliationEndpoint("ep", sr.ReconcileConfig(), store)
        ep.open_round(round_id="R00000001-" + "0" * 32, candidates=[1], local_confirmed=[1])
        ep.open_round(round_id="R00000002-" + "1" * 32, candidates=[1], local_confirmed=[1])
        self.assertEqual(store.list_rounds(),
                         ["R00000001-" + "0" * 32, "R00000002-" + "1" * 32])
        self.assertIn("R00000001-" + "0" * 32, store)


if __name__ == "__main__":
    unittest.main(verbosity=2)
