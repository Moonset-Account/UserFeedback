"""Atomic rollback on staging overflow and same-failure-point replay.

Primary hand-derived scenario (D=1, K=1, C=0):

Initial bulk placement (leaf = bid mod 2, deepest fit, bid-sorted slots):
    addr 0 (root)  = [bid 2]   (bid 2 maps to leaf 0, leaf bucket full)
    addr 1 (leaf0) = [bid 0]
    addr 2 (leaf1) = [bid 1]
Tape is all zeros, so every reassignment picks leaf 0.

Step 0 (read bid 0) succeeds and restores the same image; cursor -> 1.
Step 1 (read bid 1): reads root [2] and leaf1 [1]; bid 1 is reassigned to
leaf 0; the leaf-1 bucket cannot accept any staged block (both bid 1 and
bid 2 now map to leaf 0), and the single root slot can hold only the
smallest bid (1).  Bid 2 remains staged -> 1 > capacity 0 -> failure and
full rollback.
"""

import unittest

from replay_oram import FILLER_BID, ReplayORAM, StashCapacityError, make_payload


def derived_session(capacity=0):
    return ReplayORAM(
        depth=1,
        bucket_capacity=1,
        block_size=8,
        tape=[0] * 64,
        initial_blocks={0: make_payload(0, 8),
                        1: make_payload(1, 8),
                        2: make_payload(2, 8)},
        stash_capacity=capacity,
    )


def op_signature(ops):
    return [
        (op.phase, op.depth, op.address, op.block_ids)
        for op in ops
    ]


class TestDerivedRollbackScenario(unittest.TestCase):
    def test_setup_matches_hand_derived_image(self):
        sess = derived_session()
        self.assertEqual([b.bid for b in sess.storage.buckets[0]], [2])
        self.assertEqual([b.bid for b in sess.storage.buckets[1]], [0])
        self.assertEqual([b.bid for b in sess.storage.buckets[2]], [1])
        self.assertEqual(sess.position, {0: 0, 1: 1, 2: 0})
        sess.assert_invariants()

    def test_step_zero_succeeds_at_capacity_boundary(self):
        sess = derived_session()
        r0 = sess.read(0)
        self.assertEqual(r0.answer.stash_size_after, 0)  # exactly at C=0
        self.assertEqual(
            op_signature(r0.ops),
            [
                ("read", 0, 0, (2,)),
                ("read", 1, 1, (0,)),
                ("write", 1, 1, (0,)),
                ("write", 0, 0, (2,)),
            ],
        )
        self.assertEqual(sess.tape.cursor, 1)
        sess.assert_invariants()

    def test_overflow_raises_and_everything_rolls_back(self):
        sess = derived_session()
        sess.read(0)
        fingerprint_after_step0 = sess.fingerprint()

        with self.assertRaises(StashCapacityError) as ctx:
            sess.read(1)
        err = ctx.exception

        # Failure details.
        self.assertEqual(err.request_id, 1)
        self.assertEqual(err.bid, 1)
        self.assertEqual(err.capacity, 0)
        self.assertEqual(err.remaining, 1)
        self.assertEqual(err.tape_cursor, 2)  # advanced during the attempt

        # The storage side observed the complete attempted access sequence.
        self.assertEqual(
            op_signature(err.ops),
            [
                ("read", 0, 0, (2,)),
                ("read", 1, 2, (1,)),
                ("write", 1, 2, (FILLER_BID,)),
                ("write", 0, 0, (1,)),
            ],
        )

        # ---- Rollback contract: data, position map, stash, tape cursor.
        self.assertEqual(sess.fingerprint(), fingerprint_after_step0)
        self.assertEqual([b.bid for b in sess.storage.buckets[0]], [2])
        self.assertEqual([b.bid for b in sess.storage.buckets[1]], [0])
        self.assertEqual([b.bid for b in sess.storage.buckets[2]], [1])
        self.assertEqual(sess.position, {0: 0, 1: 1, 2: 0})
        self.assertEqual([b.bid for b in sess.stash], [])
        self.assertEqual(sess.tape.cursor, 1)

        # The append-only storage audit retains the failed attempt's ops.
        failed_audit = [
            op for op in sess.storage.events if op.request_id == 1
        ]
        self.assertEqual(op_signature(failed_audit), op_signature(err.ops))
        # Init (3) + step0 (4) + failed attempt (4) = 11 events.
        self.assertEqual(len(sess.storage.events), 11)
        sess.assert_invariants()

    def test_same_session_retry_reaches_same_failure_point(self):
        sess = derived_session()
        sess.read(0)
        with self.assertRaises(StashCapacityError) as ctx1:
            sess.read(1)
        first_sig = op_signature(ctx1.exception.ops)
        fp = sess.fingerprint()

        with self.assertRaises(StashCapacityError) as ctx2:
            sess.read(1)
        self.assertEqual(ctx2.exception.remaining, ctx1.exception.remaining)
        self.assertEqual(ctx2.exception.capacity, ctx1.exception.capacity)
        # Per-attempt bucket sequence is identical (global seq numbers differ).
        self.assertEqual(op_signature(ctx2.exception.ops), first_sig)
        # State stays rolled back after every retry.
        self.assertEqual(sess.fingerprint(), fp)
        self.assertEqual(sess.tape.cursor, 1)

    def test_fresh_replay_same_input_same_failure_point(self):
        script = [("read", 0), ("read", 1)]

        run1 = derived_session().run_script(script)
        run2 = derived_session().run_script(script)

        self.assertIsNotNone(run1.failure)
        self.assertIsNotNone(run2.failure)
        self.assertEqual(run1.failure_index, 1)
        self.assertEqual(run2.failure_index, 1)
        e1, e2 = run1.failure, run2.failure
        self.assertEqual((e1.bid, e1.capacity, e1.remaining),
                         (e2.bid, e2.capacity, e2.remaining))
        self.assertEqual(op_signature(e1.ops), op_signature(e2.ops))

        # Both sessions end in the same rolled-back state.
        s1 = derived_session()
        s2 = derived_session()
        s1.run_script(script)
        s2.run_script(script)
        self.assertEqual(s1.fingerprint(), s2.fingerprint())

        # And replaying the whole script from scratch on a third session via
        # explicit step loop fails at exactly the same step.
        s3 = derived_session()
        failures = []
        for index, (op, bid) in enumerate(script):
            try:
                s3.execute(op, bid)
            except StashCapacityError as exc:
                failures.append((index, exc.remaining, op_signature(exc.ops)))
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0][0], 1)
        self.assertEqual(failures[0][1], 1)
        self.assertEqual(failures[0][2], op_signature(e1.ops))


class TestMultiStepAccumulationRollback(unittest.TestCase):
    """A larger synthetic workload where stash accumulates over several
    successful requests before a genuinely overflowing request."""

    def build(self):
        return ReplayORAM(
            depth=1,
            bucket_capacity=2,
            block_size=8,
            tape=[0] * 64,
            initial_blocks={i: make_payload(i, 8) for i in range(6)},
            stash_capacity=1,
        )

    def script(self):
        return [("read", i % 6) for i in range(24)]

    def test_failure_after_prefix_and_exact_contract(self):
        sess = self.build()
        run = sess.run_script(self.script())
        self.assertIsNotNone(run.failure)
        self.assertEqual(run.failure_index, 5)
        err = run.failure
        self.assertEqual(err.request_id, 5)
        self.assertEqual(err.bid, 5)
        self.assertEqual(err.capacity, 1)
        self.assertEqual(err.remaining, 2)
        # All completed prefix requests respected the committed capacity.
        self.assertEqual(len(run.results), 5)
        for result in run.results:
            self.assertLessEqual(result.answer.stash_size_after, 1)
        # Rolled back to the state after the first five requests.
        ref = self.build()
        for i in range(5):
            ref.execute("read", i % 6)
        self.assertEqual(sess.fingerprint(), ref.fingerprint())
        sess.assert_invariants()
        ref.assert_invariants()

        # Fresh replay reproduces the same failure index and trace signature.
        other = self.build()
        run2 = other.run_script(self.script())
        self.assertEqual(run2.failure_index, run.failure_index)
        self.assertEqual(run2.failure.remaining, err.remaining)
        self.assertEqual(
            op_signature(run2.failure.ops), op_signature(err.ops)
        )


if __name__ == "__main__":
    unittest.main()
