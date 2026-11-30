"""Tests for the clock-drift token resynchronisation state machine."""

from __future__ import annotations

import json
import unittest

from authsync import (
    OffsetInterval,
    ResyncEngine,
    ResyncTransaction,
    Sample,
    Status,
    TransactionState,
    VerifierReport,
    base_cell,
    candidate_offsets,
    compatible_trajectories,
    matched_window_cells,
)


PERIOD = 30


def sample(mono: int, matched_cells, *, restart_seq: int = 0, also=None) -> Sample:
    """Build a sample whose verifier matched exactly ``matched_cells``."""

    matches = {cell: True for cell in matched_cells}
    if also:
        matches.update(also)
    return Sample(mono=mono, restart_seq=restart_seq, report=matches)


class HelperTests(unittest.TestCase):
    def test_base_cell_uses_period(self):
        self.assertEqual(base_cell(0, 30), 0)
        self.assertEqual(base_cell(29, 30), 0)
        self.assertEqual(base_cell(30, 30), 1)
        self.assertEqual(base_cell(59, 30), 1)

    def test_base_cell_rejects_bad_period(self):
        with self.assertRaises(ValueError):
            base_cell(10, 0)

    def test_offset_interval_inclusive_and_immutable(self):
        window = OffsetInterval(-2, 2)
        self.assertIn(-2, window)
        self.assertIn(2, window)
        self.assertNotIn(-3, window)
        self.assertNotIn(True, window)
        with self.assertRaises(ValueError):
            OffsetInterval(3, 1)

    def test_candidates_only_inside_window(self):
        reading = sample(100, [1, 2, 3, 4])  # base cell 3
        window = OffsetInterval(-1, 1)
        self.assertEqual(candidate_offsets(reading, PERIOD, window), frozenset({-1, 0, 1}))
        self.assertEqual(
            matched_window_cells(reading, PERIOD, window), frozenset({2, 3, 4})
        )

    def test_verifier_reports_negative_matches_are_ignored(self):
        reading = Sample(100, report={3: True, 4: False})
        self.assertEqual(matched_window_cells(reading, PERIOD, OffsetInterval(-1, 1)), {3})

    def test_trajectories_bound_drift(self):
        pairs = compatible_trajectories({-1, 0}, {0, 1, 2}, max_drift=1)
        self.assertEqual(pairs, ((-1, 0), (0, 0), (0, 1)))
        self.assertEqual(compatible_trajectories({0}, {2}, 1), ())
        with self.assertRaises(ValueError):
            compatible_trajectories({0}, {0}, -1)


class AdmissionFlowTests(unittest.TestCase):
    def setUp(self):
        self.engine = ResyncEngine(period=PERIOD, allowed=(-1, 1), generation=7)

    def test_single_end_state_is_admitted(self):
        txn = self.engine.begin()
        first = self.engine.submit(txn, sample(100, [2, 3, 4]))
        self.assertIs(first.status, Status.RECORDED)
        self.assertEqual(first.remaining_offsets, (-1, 0, 1))

        second = self.engine.submit(txn, sample(130, [5]))
        self.assertIs(second.status, Status.READY)
        self.assertEqual(second.remaining_offsets, (1,))
        self.assertEqual(second.trajectories, ((0, 1), (1, 1)))
        self.assertIs(second.transaction_state, TransactionState.READY)

        admitted = self.engine.confirm(txn)
        self.assertIs(admitted.status, Status.ADMIT)
        self.assertTrue(admitted.admitted)
        self.assertEqual(admitted.remaining_offsets, (1,))
        self.assertEqual(admitted.newly_consumed_cells, (2, 3, 4, 5))
        self.assertEqual(self.engine.consumed_cells, (2, 3, 4, 5))
        self.assertEqual(txn.state, TransactionState.ADMITTED)

    def test_first_reading_ambiguous_second_disambiguates(self):
        txn = self.engine.begin()
        first = self.engine.submit(txn, sample(300, [9, 10, 11]))  # base 10
        self.assertEqual(first.remaining_offsets, (-1, 0, 1))
        result = self.engine.submit(txn, sample(331, [11]))  # base 11 -> offset 0
        self.assertEqual(result.trajectories, ((-1, 0), (0, 0), (1, 0)))
        self.assertEqual(result.remaining_offsets, (0,))
        self.assertIs(result.status, Status.READY)
        self.assertIs(self.engine.confirm(txn).status, Status.ADMIT)

    def test_two_samples_are_the_limit(self):
        txn = self.engine.begin()
        self.engine.submit(txn, sample(100, [3]))
        self.engine.submit(txn, sample(130, [4]))
        extra = self.engine.submit(txn, sample(160, [5]))
        self.assertIs(extra.status, Status.REJECT_STATE)
        self.assertEqual(len(txn.samples), 2)

    def test_collecting_transaction_cannot_be_confirmed(self):
        txn = self.engine.begin()
        self.engine.submit(txn, sample(100, [3]))
        result = self.engine.confirm(txn)
        self.assertIs(result.status, Status.REJECT_STATE)
        self.assertEqual(self.engine.consumed_cells, ())


class AmbiguityTests(unittest.TestCase):
    def setUp(self):
        self.engine = ResyncEngine(period=PERIOD, allowed=(-2, 2))

    def test_multiple_end_states_stay_pending(self):
        txn = self.engine.begin()
        self.engine.submit(txn, sample(100, [3, 4]))  # base 3 -> offsets 0, 1
        result = self.engine.submit(txn, sample(130, [4, 5]))  # base 4
        self.assertIs(result.status, Status.PENDING_REVIEW)
        self.assertEqual(result.remaining_offsets, (0, 1))
        self.assertEqual(
            result.trajectories, ((0, 0), (0, 1), (1, 0), (1, 1))
        )
        self.assertIs(result.transaction_state, TransactionState.PENDING_REVIEW)

    def test_pending_review_refuses_to_burn_cells(self):
        txn = self.engine.begin()
        self.engine.submit(txn, sample(100, [3, 4]))
        self.engine.submit(txn, sample(130, [4, 5]))
        result = self.engine.confirm(txn)
        self.assertIs(result.status, Status.PENDING_REVIEW)
        self.assertEqual(self.engine.consumed_cells, ())
        self.assertEqual(txn.state, TransactionState.PENDING_REVIEW)

    def test_pending_review_survives_restore(self):
        txn = self.engine.begin()
        self.engine.submit(txn, sample(100, [3, 4]))
        self.engine.submit(txn, sample(130, [4, 5]))
        payload = txn.to_json()

        other = ResyncEngine(period=PERIOD, allowed=(-2, 2))
        restored, result = other.restore(payload)
        self.assertIs(result.status, Status.PENDING_REVIEW)
        self.assertEqual(restored.remaining_offsets, (0, 1))
        self.assertIs(other.confirm(restored).status, Status.PENDING_REVIEW)
        self.assertEqual(other.consumed_cells, ())


class RejectionTests(unittest.TestCase):
    def setUp(self):
        self.engine = ResyncEngine(period=PERIOD, allowed=(-1, 1))

    def test_incompatible_second_reading_is_not_recorded(self):
        txn = self.engine.begin()
        self.engine.submit(txn, sample(100, [3]))
        result = self.engine.submit(txn, sample(131, [6]))  # offset +3, drift 3
        self.assertIs(result.status, Status.REJECT_NO_MATCH)
        self.assertEqual(len(txn.samples), 1)
        self.assertEqual(txn.state, TransactionState.COLLECTING)

        retry = self.engine.submit(txn, sample(160, [5]))  # cell 5, offset +0
        self.assertIs(retry.status, Status.READY)
        self.assertEqual(retry.remaining_offsets, (0,))

    def test_drift_of_one_is_allowed_drift_of_two_is_not(self):
        engine = ResyncEngine(period=PERIOD, allowed=(-3, 3))
        txn = engine.begin()
        engine.submit(txn, sample(100, [2]))  # base 3, offset -1
        ok = engine.submit(txn, sample(130, [4]))  # base 4, offset 0, drift 1
        self.assertIs(ok.status, Status.READY)
        self.assertEqual(ok.trajectories, ((-1, 0),))

        engine4 = ResyncEngine(period=PERIOD, allowed=(-3, 3))
        txn4 = engine4.begin()
        engine4.submit(txn4, sample(100, [2]))  # base 3, offset -1
        far = engine4.submit(txn4, sample(130, [5]))  # base 4, offset +1, drift 2
        self.assertIs(far.status, Status.REJECT_NO_MATCH)
        self.assertEqual(len(txn4.samples), 1)

    def test_out_of_window_match_is_still_burned(self):
        # Offset -2 is outside this window but the OTP was nonetheless valid
        # for that cell, so the cell may never be admitted again.
        txn = self.engine.begin()
        self.engine.submit(txn, sample(100, [3], also={1: True}))  # base 3
        ready = self.engine.submit(txn, sample(130, [4]))
        self.assertIs(ready.status, Status.READY)
        admitted = self.engine.confirm(txn)
        self.assertIs(admitted.status, Status.ADMIT)
        self.assertEqual(admitted.newly_consumed_cells, (1, 3, 4))
        self.assertEqual(admitted.matched_cells, (1, 3, 4))

    def test_verifier_match_outside_window_rejects(self):
        txn = self.engine.begin()
        result = self.engine.submit(txn, sample(100, [10]))
        self.assertIs(result.status, Status.REJECT_NO_MATCH)
        self.assertEqual(txn.samples, [])

    def test_empty_verifier_result_rejects(self):
        txn = self.engine.begin()
        result = self.engine.submit(txn, Sample(100, report={}))
        self.assertIs(result.status, Status.REJECT_NO_MATCH)

    def test_unknown_transaction_is_refused(self):
        txn = ResyncTransaction(
            txn_id="foreign", generation=0, allowed=(-1, 1), period=PERIOD
        )
        with self.assertRaises(ValueError):
            self.engine.submit(txn, sample(100, [3]))


class ClockTests(unittest.TestCase):
    def test_timestamp_must_advance(self):
        engine = ResyncEngine(period=PERIOD)
        txn = engine.begin()
        self.assertIs(engine.submit(txn, sample(100, [3])).status, Status.RECORDED)
        result = engine.submit(txn, sample(100, [3]))
        self.assertIs(result.status, Status.REJECT_ROLLBACK)
        self.assertEqual(len(txn.samples), 1)
        self.assertEqual(engine.high_water, (0, 100))

    def test_older_timestamp_is_rollback(self):
        engine = ResyncEngine(period=PERIOD)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        result = engine.submit(txn, sample(99, [3]))
        self.assertIs(result.status, Status.REJECT_ROLLBACK)

    def test_restart_sequence_advances_clock(self):
        engine = ResyncEngine(period=PERIOD)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3], restart_seq=0))
        result = engine.submit(txn, sample(5, [0], restart_seq=1))
        self.assertIs(result.status, Status.READY)
        self.assertEqual(engine.high_water, (1, 5))

    def test_lower_restart_sequence_is_rollback(self):
        engine = ResyncEngine(period=PERIOD)
        engine.submit(engine.begin(), sample(100, [3], restart_seq=2))
        txn = engine.begin()
        result = engine.submit(txn, sample(500, [5], restart_seq=1))
        self.assertIs(result.status, Status.REJECT_ROLLBACK)

    def test_initial_high_water_is_enforced(self):
        engine = ResyncEngine(period=PERIOD, high_water=(0, 1000))
        txn = engine.begin()
        result = engine.submit(txn, sample(999, [35], restart_seq=0))
        self.assertIs(result.status, Status.REJECT_ROLLBACK)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        # Generous window so a clock rollback could reach old cells.
        self.engine = ResyncEngine(period=PERIOD, allowed=(-3, 3))

    def _admitted_transaction(self):
        txn = self.engine.begin()
        self.engine.submit(txn, sample(1000, [33]))  # base 33, offset 0
        self.engine.submit(txn, sample(1030, [34]))  # base 34, offset 0
        admitted = self.engine.confirm(txn)
        self.assertIs(admitted.status, Status.ADMIT)
        return txn, admitted

    def test_consumed_cell_cannot_be_admitted_after_time_rollback(self):
        _, admitted = self._admitted_transaction()
        self.assertEqual(admitted.newly_consumed_cells, (33, 34))

        # Server clock restarts; monotonic replay lands on cell 33 again.
        replay_txn = self.engine.begin()
        blocked = self.engine.submit(
            replay_txn, sample(1000, [33], restart_seq=1)
        )
        self.assertIs(blocked.status, Status.REJECT_REPLAY)
        self.assertIs(replay_txn.state, TransactionState.ABORTED)
        self.assertEqual(self.engine.consumed_cells, (33, 34))

    def test_partially_consumed_evidence_is_refused(self):
        _, _ = self._admitted_transaction()
        txn = self.engine.begin()
        # base 33: offsets 0 and +3, the first of which is already spent.
        blocked = self.engine.submit(
            txn, sample(990, [33, 36], restart_seq=1)
        )
        self.assertIs(blocked.status, Status.REJECT_REPLAY)
        self.assertEqual(txn.samples, [])
        self.assertIs(txn.state, TransactionState.ABORTED)
        self.assertEqual(self.engine.consumed_cells, (33, 34))

    def test_consumption_between_ready_and_confirm_blocks_admission(self):
        # Replay may only surface at confirm time when another transaction
        # spends a cell after this one is already READY.
        winner = self.engine.begin()
        self.engine.submit(winner, sample(500, [16]))  # base 16
        self.engine.submit(winner, sample(530, [17]))
        loser = self.engine.begin()
        self.engine.submit(loser, sample(560, [18]))  # base 18, offsets 0, +1
        ready = self.engine.submit(loser, sample(590, [19]))  # base 19
        self.assertIs(ready.status, Status.READY)
        self.assertIn(19, ready.matched_cells)

        self.assertIs(self.engine.confirm(winner).status, Status.ADMIT)
        extra = self.engine.begin()
        self.engine.submit(extra, sample(620, [19]))
        self.engine.submit(extra, sample(650, [20]))
        self.assertIs(self.engine.confirm(extra).status, Status.ADMIT)

        blocked = self.engine.confirm(loser)
        self.assertIs(blocked.status, Status.REJECT_REPLAY)
        self.assertIs(loser.state, TransactionState.ABORTED)
        self.assertEqual(blocked.newly_consumed_cells, ())
        self.assertEqual(self.engine.consumed_cells, (16, 17, 19, 20))

    def test_restoring_an_admitted_transaction_is_refused(self):
        txn, _ = self._admitted_transaction()
        payload = txn.to_json()
        restored, result = self.engine.restore(payload)
        self.assertIs(result.status, Status.REJECT_REPLAY)
        self.assertEqual(restored.state, TransactionState.ADMITTED)

    def test_replay_is_refused_at_submit_time(self):
        _, _ = self._admitted_transaction()
        txn = self.engine.begin()
        blocked = self.engine.submit(
            txn, sample(1000, [33], restart_seq=1)
        )
        self.assertIs(blocked.status, Status.REJECT_REPLAY)
        self.assertEqual(txn.samples, [])
        self.assertIs(txn.state, TransactionState.ABORTED)

    def test_replay_burns_nothing_new(self):
        _, _ = self._admitted_transaction()
        txn = self.engine.begin()
        self.engine.submit(txn, sample(1000, [33], restart_seq=1))
        self.assertEqual(self.engine.consumed_cells, (33, 34))


class GenerationTests(unittest.TestCase):
    def test_confirm_verifies_generation(self):
        engine = ResyncEngine(period=PERIOD, generation=1)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        engine.submit(txn, sample(130, [4]))
        engine.generation = 2  # token re-provisioned
        result = engine.confirm(txn)
        self.assertIs(result.status, Status.REJECT_GENERATION)
        self.assertEqual(txn.state, TransactionState.ABORTED)
        self.assertEqual(engine.consumed_cells, ())

    def test_explicit_generation_mismatch(self):
        engine = ResyncEngine(period=PERIOD, generation=3)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        engine.submit(txn, sample(130, [4]))
        self.assertIs(
            engine.confirm(txn, generation=4).status, Status.REJECT_GENERATION
        )

    def test_submit_also_verifies_generation(self):
        engine = ResyncEngine(period=PERIOD, generation=1)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        engine.generation = 2  # token re-provisioned mid-collection
        result = engine.submit(txn, sample(130, [4]))
        self.assertIs(result.status, Status.REJECT_GENERATION)
        self.assertEqual(txn.state, TransactionState.ABORTED)
        self.assertEqual(engine.consumed_cells, ())

    def test_restore_validates_generation_before_confirming(self):
        engine = ResyncEngine(period=PERIOD, generation=1)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        engine.submit(txn, sample(130, [4]))
        payload = txn.to_dict()

        rekeyed = ResyncEngine(period=PERIOD, generation=2)
        rekeyed._high_water = engine.high_water  # same console timeline
        restored, result = rekeyed.restore(payload)
        self.assertIs(result.status, Status.REJECT_GENERATION)
        self.assertEqual(restored.state, TransactionState.ABORTED)
        self.assertIs(rekeyed.confirm(restored).status, Status.REJECT_STATE)

    def test_restore_accepts_matching_generation(self):
        engine = ResyncEngine(period=PERIOD, generation=5)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        engine.submit(txn, sample(130, [4]))
        payload = txn.to_dict()

        fresh = ResyncEngine(
            period=PERIOD, generation=5, high_water=engine.high_water
        )
        restored, result = fresh.restore(payload)
        self.assertIs(result.status, Status.READY)
        self.assertEqual(restored.remaining_offsets, (0,))
        admitted = fresh.confirm(restored)
        self.assertIs(admitted.status, Status.ADMIT)
        self.assertEqual(fresh.consumed_cells, (3, 4))

    def test_restore_rejects_foreign_parameters(self):
        engine = ResyncEngine(period=PERIOD, generation=1)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        payload = txn.to_dict()

        foreign = ResyncEngine(period=60, generation=1)
        _, result = foreign.restore(payload)
        self.assertIs(result.status, Status.REJECT_STATE)

    def test_restore_rejects_changed_drift_budget(self):
        engine = ResyncEngine(period=PERIOD, generation=1, max_drift=1)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        engine.submit(txn, sample(130, [4]))
        payload = txn.to_dict()

        relaxed = ResyncEngine(period=PERIOD, generation=1, max_drift=5)
        _, result = relaxed.restore(payload)
        self.assertIs(result.status, Status.REJECT_STATE)

    def test_transaction_records_its_drift_budget(self):
        engine = ResyncEngine(period=PERIOD, generation=1, max_drift=2)
        txn = engine.begin()
        self.assertEqual(txn.max_drift, 2)
        engine.submit(txn, sample(100, [3]))
        result = engine.submit(txn, sample(130, [5]))  # offsets 0 -> +1
        self.assertIs(result.status, Status.READY)
        self.assertEqual(json.loads(txn.to_json())["max_drift"], 2)

    def test_restore_of_empty_transaction_is_allowed(self):
        engine = ResyncEngine(period=PERIOD, generation=1)
        txn = engine.begin()
        fresh = ResyncEngine(period=PERIOD, generation=1)
        restored, result = fresh.restore(txn.to_dict())
        self.assertIs(result.status, Status.RECORDED)
        self.assertEqual(restored.state, TransactionState.COLLECTING)
        self.assertIs(
            fresh.submit(restored, sample(100, [3])).status, Status.RECORDED
        )

    def test_restore_recomputes_and_keeps_evidence(self):
        engine = ResyncEngine(period=PERIOD, generation=1)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3], also={2: False}))
        engine.submit(txn, sample(130, [4]))
        fresh = ResyncEngine(period=PERIOD, generation=1)
        restored, result = fresh.restore(txn.to_json())
        self.assertIs(result.status, Status.READY)
        self.assertEqual(restored.matched_cells, (3, 4))
        self.assertIs(fresh.confirm(restored).status, Status.ADMIT)


class RestoreIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.engine = ResyncEngine(period=PERIOD, allowed=(-2, 2), generation=3)
        self.txn = self.engine.begin()
        self.engine.submit(self.txn, sample(100, [4, 5]))
        self.engine.submit(self.txn, sample(130, [6]))

    def test_restore_rejects_edited_offsets(self):
        payload = self.txn.to_dict()
        payload["remaining_offsets"] = [1]
        fresh = ResyncEngine(period=PERIOD, allowed=(-2, 2), generation=3)
        restored, result = fresh.restore(payload)
        self.assertIs(result.status, Status.REJECT_STATE)
        self.assertIs(restored.state, TransactionState.ABORTED)
        self.assertEqual(fresh.consumed_cells, ())

    def test_restore_rejects_edited_state(self):
        payload = self.txn.to_dict()
        payload["state"] = "pending_review"  # actually a single end state
        fresh = ResyncEngine(period=PERIOD, allowed=(-2, 2), generation=3)
        _, result = fresh.restore(payload)
        self.assertIs(result.status, Status.REJECT_STATE)

    def test_restore_rejects_out_of_order_samples(self):
        payload = self.txn.to_dict()
        payload["samples"] = list(reversed(payload["samples"]))
        fresh = ResyncEngine(period=PERIOD, allowed=(-2, 2), generation=3)
        _, result = fresh.restore(payload)
        self.assertIs(result.status, Status.REJECT_STATE)

    def test_restore_raises_high_water(self):
        fresh = ResyncEngine(period=PERIOD, allowed=(-2, 2), generation=3)
        fresh.restore(self.txn.to_dict())
        self.assertEqual(fresh.high_water, (0, 130))
        rollback = fresh.submit(fresh.begin(), sample(120, [4]))
        self.assertIs(rollback.status, Status.REJECT_ROLLBACK)

    def test_duplicate_id_with_different_evidence_is_refused(self):
        payload = self.txn.to_dict()
        self.engine.restore(payload)
        tampered = dict(payload)
        tampered["samples"] = payload["samples"][:1]
        _, result = self.engine.restore(tampered)
        self.assertIs(result.status, Status.REJECT_STATE)

    def test_repeated_identical_restore_keeps_live_handle(self):
        payload = self.txn.to_dict()
        first, _ = self.engine.restore(payload)
        second, result = self.engine.restore(payload)
        self.assertIs(second, first)
        self.assertIs(result.status, Status.READY)
        self.assertIs(self.engine.confirm(second).status, Status.ADMIT)

    def test_aborted_transaction_cannot_be_revived(self):
        bad = self.engine.begin()
        self.engine.submit(bad, sample(100, [3]))  # base 3
        payload = bad.to_dict()
        self.engine.generation += 1
        restored, result = self.engine.restore(payload)
        self.assertIs(result.status, Status.REJECT_GENERATION)
        self.assertIs(restored.state, TransactionState.ABORTED)
        again, result2 = self.engine.restore(payload)
        self.assertIs(result2.status, Status.REJECT_STATE)
        self.assertIs(again.state, TransactionState.ABORTED)


class SerializationTests(unittest.TestCase):
    def test_round_trip_preserves_evidence(self):
        engine = ResyncEngine(period=PERIOD, allowed=(-2, 2))
        txn = engine.begin()
        engine.submit(txn, sample(100, [4, 5]))
        engine.submit(txn, sample(130, [5, 6]))
        text = txn.to_json()
        self.assertIn('"txn_id"', text)
        rebuilt = ResyncTransaction.from_json(text)
        self.assertEqual(rebuilt, txn)
        self.assertEqual(
            rebuilt.to_dict(),
            json.loads(text),
        )

    def test_json_uses_stringified_cells(self):
        engine = ResyncEngine(period=PERIOD)
        txn = engine.begin()
        engine.submit(txn, sample(100, [3]))
        payload = json.loads(txn.to_json())
        self.assertEqual(payload["samples"][0]["matches"], {"3": True})

    def test_malformed_payloads_are_refused(self):
        with self.assertRaises(ValueError):
            ResyncTransaction.from_dict({})
        with self.assertRaises(ValueError):
            ResyncTransaction.from_dict(
                {
                    "txn_id": "t",
                    "generation": 0,
                    "allowed": [1, 2],
                    "period": 30,
                    "state": "collecting",
                    "samples": [
                        {"mono": 1, "restart_seq": 0, "matches": {}},
                        {"mono": 2, "restart_seq": 0, "matches": {}},
                        {"mono": 3, "restart_seq": 0, "matches": {}},
                    ],
                }
            )

    def test_verifier_report_is_read_only(self):
        report = VerifierReport({3: True})
        with self.assertRaises(TypeError):
            report.matches[4] = True  # type: ignore[index]


class InterleavingTests(unittest.TestCase):
    def setUp(self):
        self.engine = ResyncEngine(period=PERIOD, allowed=(-2, 2))

    def test_interleaved_transactions_are_independent(self):
        good = self.engine.begin()
        bad = self.engine.begin()
        self.engine.submit(good, sample(100, [5]))
        self.engine.submit(bad, sample(110, [9]))
        self.engine.submit(good, sample(130, [6]))
        failed = self.engine.submit(bad, sample(140, [12]))
        self.assertIs(failed.status, Status.REJECT_NO_MATCH)
        self.assertIs(good.state, TransactionState.READY)
        self.assertIs(self.engine.confirm(good).status, Status.ADMIT)
        self.assertIs(self.engine.confirm(good).status, Status.REJECT_STATE)

    def test_consumption_by_one_blocks_the_other(self):
        first = self.engine.begin()
        second = self.engine.begin()
        self.engine.submit(first, sample(100, [3]))
        self.engine.submit(first, sample(130, [4]))
        self.engine.submit(second, sample(160, [4]))
        self.engine.submit(second, sample(190, [5]))
        self.assertIs(self.engine.confirm(first).status, Status.ADMIT)
        blocked = self.engine.confirm(second)
        self.assertIs(blocked.status, Status.REJECT_REPLAY)
        self.assertEqual(blocked.newly_consumed_cells, ())

    def test_rollback_on_one_does_not_advance_the_other(self):
        a = self.engine.begin()
        b = self.engine.begin()
        self.engine.submit(a, sample(100, [3]))
        stale = self.engine.submit(b, sample(90, [3]))
        self.assertIs(stale.status, Status.REJECT_ROLLBACK)
        self.assertEqual(self.engine.high_water, (0, 100))
        self.assertIs(self.engine.submit(b, sample(120, [4])).status, Status.RECORDED)


class InputValidationTests(unittest.TestCase):
    def test_sample_rejects_negative_clock(self):
        with self.assertRaises(ValueError):
            Sample(-1, report={})
        with self.assertRaises(ValueError):
            Sample(1, restart_seq=-1, report={})

    def test_sample_rejects_bad_report(self):
        with self.assertRaises(TypeError):
            Sample(1, report=[3, 4])  # type: ignore[arg-type]

    def test_engine_rejects_bad_parameters(self):
        with self.assertRaises(ValueError):
            ResyncEngine(period=0)
        with self.assertRaises(ValueError):
            ResyncEngine(allowed=(2, 1))
        with self.assertRaises(ValueError):
            ResyncEngine(max_drift=-1)


if __name__ == "__main__":
    unittest.main()
