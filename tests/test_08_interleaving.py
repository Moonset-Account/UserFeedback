"""Synthetic interleaving workloads: mixed reads, writes, misses, creates.

The workload script and tape are generated with a fixed-seed PRNG *inside
the test*; the module under test itself remains purely tape-driven and
deterministic.  After every step we check structural invariants and
client-visible data against a local oracle, and finally replay the whole
script from a fresh session and compare the complete storage sequence.
"""

import random
import unittest

from replay_oram import ReplayORAM, make_payload


def build_workload(seed, depth, K, steps):
    """Generate a deterministic mixed script and its initial block image.

    The returned script tuples carry write payloads inline.  The caller is
    responsible for maintaining the expected-value oracle *while executing*
    the script (the generator itself must not pre-apply future writes).
    """
    rng = random.Random(seed)
    num_leaves = 1 << depth
    initial_bids = list(range(8))
    blocks = {bid: make_payload(bid, 16) for bid in initial_bids}
    tape = [rng.randrange(num_leaves) for _ in range(steps + 16)]

    script = []
    known = list(initial_bids)
    for i in range(steps):
        kind = rng.random()
        if kind < 0.45:
            bid = rng.choice(known)
            script.append(("read", bid))
        elif kind < 0.75:
            bid = rng.choice(known)
            data = bytes(rng.randrange(256) for _ in range(16))
            script.append(("write", bid, data))
        elif kind < 0.9:
            # Query a block number that has never been hosted.
            bid = 1000 + i
            script.append(("read", bid))
        else:
            # Create a brand-new block via write.
            bid = 500 + i
            data = bytes(rng.randrange(256) for _ in range(16))
            script.append(("write", bid, data))
            known.append(bid)
    return blocks, tape, script


class TestInterleavingInvariants(unittest.TestCase):
    def check_workload(self, seed, depth, K, steps):
        blocks, tape, script = build_workload(seed, depth, K, steps)
        # Time-aware oracle: updated only as write steps are executed.
        oracle = dict(blocks)
        sess = ReplayORAM(
            depth=depth,
            bucket_capacity=K,
            block_size=16,
            tape=list(tape),
            initial_blocks=dict(blocks),
            stash_capacity=64,
        )

        for index, step in enumerate(script):
            op, bid = step[0], step[1]
            data = step[2] if len(step) == 3 else None
            result = sess.execute(op, bid, data)

            # Trace shape for this tree geometry.
            n_levels = depth + 1
            phases = [o.phase for o in result.ops]
            self.assertEqual(phases, ["read"] * n_levels + ["write"] * n_levels)
            read_addrs = [o.address for o in result.ops if o.phase == "read"]
            write_addrs = [o.address for o in result.ops if o.phase == "write"]
            self.assertEqual(write_addrs, list(reversed(read_addrs)))

            # Client result matches the oracle at this point in the script.
            if op == "read":
                if bid in oracle:
                    self.assertTrue(result.found, f"step {index} bid {bid}")
                    self.assertEqual(
                        result.data, oracle[bid],
                        f"data mismatch at step {index} bid {bid}",
                    )
                else:
                    self.assertFalse(result.found)
                    self.assertIsNone(result.data)
                    self.assertTrue(result.answer.decoy)
            else:
                self.assertTrue(result.found)
                self.assertEqual(result.data, data)
                oracle[bid] = data  # apply the write to the expected state

            sess.assert_invariants()

        # Tape consumption is exactly one symbol per step.
        self.assertEqual(sess.tape.cursor, steps)

        # Full deterministic replay from a fresh session.
        replay = ReplayORAM(
            depth=depth,
            bucket_capacity=K,
            block_size=16,
            tape=list(tape),
            initial_blocks=dict(blocks),
            stash_capacity=64,
        )
        run = replay.run_script(script)
        self.assertTrue(run.ok, run.failure)
        sig = lambda s: [  # noqa: E731
            (o.seq, o.request_id, o.phase, o.depth, o.address, o.block_ids)
            for o in s.storage.events
        ]
        self.assertEqual(sig(replay), sig(sess))
        self.assertEqual(replay.fingerprint(), sess.fingerprint())
        replay.assert_invariants()

    def test_small_tree_mixed_workload(self):
        self.check_workload(seed=11, depth=2, K=2, steps=80)

    def test_medium_tree_mixed_workload(self):
        self.check_workload(seed=22, depth=3, K=4, steps=120)

    def test_deep_tree_single_slot_workload(self):
        self.check_workload(seed=33, depth=4, K=1, steps=60)

    def test_many_alternating_reads_writes_same_block(self):
        # Tight interleaving on one hot block plus periodic decoy queries.
        sess = ReplayORAM(
            depth=3, bucket_capacity=3, block_size=16,
            tape=[(i * 13 + 5) % 8 for i in range(120)],
            initial_blocks={7: make_payload(7, 16)},
            stash_capacity=32,
        )
        expected = make_payload(7, 16)
        for i in range(60):
            if i % 3 == 0:
                expected = bytes([i & 0xFF]) * 16
                rw = sess.write(7, expected)
                self.assertEqual(rw.data, expected)
            elif i % 3 == 1:
                rr = sess.read(7)
                self.assertEqual(rr.data, expected)
            else:
                miss = sess.read(900 + i)
                self.assertFalse(miss.found)
                self.assertTrue(miss.answer.decoy)
            sess.assert_invariants()
        final = sess.read(7)
        self.assertEqual(final.data, expected)
        # 60 loop requests plus the final read.
        self.assertEqual(sess.tape.cursor, 61)


if __name__ == "__main__":
    unittest.main()
