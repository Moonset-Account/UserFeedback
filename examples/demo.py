#!/usr/bin/env python3
"""Local synthetic demonstration for the ``set_reconcile`` module.

Three scenarios are exercised with synthetic data only (no network, no
credentials, no third-party dependencies):

1. Normal fixed-size summary reconciliation across several buckets;
2. A crafted peeling stall in one bucket -> exact details requested only for
   that bucket, while another bucket is verified from summaries;
3. An old-round detail response arriving after a newer round and after a
   checkpoint-store restart -> the old round still yields the same final
   add/remove sets as a direct exact detail comparison.

Run from the workspace root::

    python3 examples/demo.py
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import set_reconcile as sr  # noqa: E402


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def show_diff(label: str, result: sr.FinalDiff) -> None:
    print(f"[{label}] round={result.round_id}")
    print(f"  local-only (local confirmed, peer missing): {sorted(result.local_only)}")
    print(f"  peer-only  (peer confirmed, local missing): {sorted(result.peer_only)}")
    print(f"  per-bucket sources: {result.sources}")


def scenario_1_normal() -> None:
    banner("Scenario 1: normal fixed-size summary path (4 buckets)")
    cfg = sr.ReconcileConfig(num_buckets=4, cells_per_bucket=10, check_seed=42)
    candidates = list(range(80))
    local = {1, 2, 3, 10, 11, 20, 40, 55, 70}
    peer = {2, 3, 9, 11, 20, 41, 55, 71}

    summary_local = sr.build_summary(
        round_id="demo-round-1", candidates=candidates, confirmed=local, config=cfg
    )
    summary_peer = sr.build_summary(
        round_id="demo-round-1", candidates=candidates, confirmed=peer, config=cfg
    )
    size_local = len(summary_local.to_bytes())
    # Same roster/config but a very different confirmed cardinality -> same size.
    huge = sr.build_summary(
        round_id="demo-round-1", candidates=candidates, confirmed=set(candidates), config=cfg
    )
    print(f"encoded summary size: {size_local} bytes "
          f"(identical for 9 ids and 80 ids: {len(huge.to_bytes()) == size_local})")
    print(f"config fingerprint: {cfg.fingerprint()}")

    outcome = sr.reconcile_sets(local, peer, candidates=candidates, config=cfg)
    print(f"used detail fallback: {outcome.used_details}; "
          f"bucket statuses: {[r.status for r in outcome.report.buckets]}")
    show_diff("normal", outcome.result)
    assert outcome.result.local_only == frozenset(local - peer)
    assert outcome.result.peer_only == frozenset(peer - local)
    assert not outcome.used_details


def scenario_2_selective_details() -> None:
    banner("Scenario 2: stall in bucket 0 -> details only for bucket 0")
    mapping = sr.ExplicitThreeCellMapping({
        2: (0, 1, 2), 4: (0, 1, 2), 6: (0, 1, 2), 8: (0, 1, 2),
        101: (0, 1, 2), 103: (3, 4, 5), 105: (6, 7, 8), 107: (9, 10, 11),
    })
    cfg = sr.ReconcileConfig(num_buckets=2, cells_per_bucket=12, cell_mapping=mapping)
    candidates = [2, 4, 6, 8, 101, 103, 105, 107]

    a = sr.ReconciliationEndpoint("broker-A", cfg, sr.MemoryCheckpointStore())
    b = sr.ReconciliationEndpoint("broker-B", cfg, sr.MemoryCheckpointStore())
    rid = sr.RoundId.create(1, nonce="d" * 32).value
    a.open_round(round_id=rid, candidates=candidates, local_confirmed={2, 4, 101})
    b.open_round(round_id=rid, candidates=candidates, local_confirmed={6, 103})

    report = a.receive_summary(rid, b.build_summary(rid))
    for r in report.buckets:
        print(f"  bucket {r.bucket}: {r.status}" + (f" ({r.reason})" if r.reason else ""))
    request = a.create_detail_request(rid)
    print(f"  detail request buckets: {request.buckets} (request_id={request.request_id[:8]}...)")
    response = b.answer_detail_request(request)
    final = a.receive_detail_response(response)
    show_diff("selective-fallback", final)
    assert request.buckets == [0]
    assert final.local_only == frozenset({2, 4, 101})
    assert final.peer_only == frozenset({6, 103})


def scenario_3_late_old_round() -> None:
    banner("Scenario 3: late old-round reply + newer round + checkpoint restart")
    mapping = sr.ExplicitThreeCellMapping({
        2: (0, 1, 2), 4: (0, 1, 2), 6: (0, 1, 2), 8: (0, 1, 2),
        10: (3, 4, 5), 11: (6, 7, 8), 12: (9, 10, 11),
    })
    cfg = sr.ReconcileConfig(num_buckets=1, cells_per_bucket=12, cell_mapping=mapping)
    r1_candidates = [2, 4, 6, 8]
    r2_candidates = [10, 11, 12]

    with tempfile.TemporaryDirectory(prefix="sr-demo-") as tmp:
        path_a = os.path.join(tmp, "A-checkpoints.json")
        path_b = os.path.join(tmp, "B-checkpoints.json")
        a = sr.ReconciliationEndpoint("A", cfg, sr.JsonCheckpointStore(path_a))
        b = sr.ReconciliationEndpoint("B", cfg, sr.JsonCheckpointStore(path_b))

        rid1 = sr.RoundId.create(1, nonce="1" * 32).value
        rid2 = sr.RoundId.create(2, nonce="2" * 32).value

        # Round 1 stalls and A asks B for details; the reply is "delayed".
        a.open_round(round_id=rid1, candidates=r1_candidates, local_confirmed={2, 4})
        b.open_round(round_id=rid1, candidates=r1_candidates, local_confirmed={6})
        a.receive_summary(rid1, b.build_summary(rid1))
        request = a.create_detail_request(rid1)
        late_response = b.answer_detail_request(request)
        print(f"R1 detail request {request.request_id[:8]}... answered by B; "
              f"response held in transit: {late_response.buckets}")

        # Round 2 is opened and fully reconciles while R1's reply is pending.
        a.open_round(round_id=rid2, candidates=r2_candidates, local_confirmed={10})
        b.open_round(round_id=rid2, candidates=r2_candidates, local_confirmed={11})
        rep2 = a.receive_summary(rid2, b.build_summary(rid2))
        print(f"R2 summary reconciliation status: {[r.status for r in rep2.buckets]}")

        # A restarts from its JSON checkpoint before the old reply is delivered.
        restored_cfg = sr.ReconcileConfig.from_dict(a.store.get(rid1).config)
        a_restarted = sr.ReconciliationEndpoint(
            "A-restarted", restored_cfg, sr.JsonCheckpointStore(path_a)
        )
        print(f"restarted A retains rounds: {a_restarted.list_rounds()}")

        final_r1 = a_restarted.receive_detail_response(late_response)
        final_r2 = a_restarted.final_result(rid2)
        show_diff("late R1", final_r1)
        show_diff("current R2", final_r2)

        lo, po = sr.exact_bucket_diff({2, 4}, late_response.buckets[0])
        assert set(final_r1.local_only) == lo == {2, 4}
        assert set(final_r1.peer_only) == po == {6}
        assert set(final_r2.local_only) == {10}
        assert set(final_r2.peer_only) == {11}

        with open(path_a, encoding="utf-8") as fh:
            phases = {rid: cp["phase"] for rid, cp in json.load(fh)["rounds"].items()}
        print(f"checkpoint phases on disk: {phases}")
        print("\nAll demo scenarios passed; late old-round result equals exact detail set.")


if __name__ == "__main__":
    scenario_1_normal()
    scenario_2_selective_details()
    scenario_3_late_old_round()
