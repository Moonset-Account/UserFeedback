"""Replayability: same synthetic input -> identical client results and
identical storage-side bucket read/write sequences."""

import unittest

from replay_oram import ReplayORAM, ScriptStep, make_payload


SCRIPT = [
    ("read", 0),
    ("read", 5),
    ("write", 2, b"A" * 32),
    ("read", 2),
    ("read", 404),            # nonexistent -> decoy path
    ("write", 9, make_payload(9, 32)),   # create a new block
    ("read", 9),
    ("read", 1),
    ("write", 5, b"B" * 32),
    ("read", 404),
    ("read", 3),
    ("write", 0, b"C" * 32),
    ("read", 0),
]
TAPE = [3, 1, 2, 0, 3, 2, 1, 0, 3, 2, 1, 0, 3, 1, 2, 0]
BLOCKS = {i: make_payload(i, 32) for i in range(6)}


def signature(sess):
    return [
        (op.seq, op.request_id, op.phase, op.depth, op.address, op.block_ids)
        for op in sess.storage.events
    ]


class TestReplayDeterminism(unittest.TestCase):
    def build(self):
        return ReplayORAM(
            depth=2,
            bucket_capacity=3,
            block_size=32,
            tape=list(TAPE),
            initial_blocks=dict(BLOCKS),
            stash_capacity=32,
        )

    def test_two_fresh_replays_produce_identical_everything(self):
        a = self.build()
        b = self.build()
        run_a = a.run_script(SCRIPT)
        run_b = b.run_script(SCRIPT)
        self.assertTrue(run_a.ok, run_a.failure)
        self.assertTrue(run_b.ok, run_b.failure)

        # Client results (payloads + answer metadata) identical step by step.
        self.assertEqual(len(run_a.results), len(SCRIPT))
        for ra, rb in zip(run_a.results, run_b.results):
            self.assertEqual(ra.answer, rb.answer)
            self.assertEqual(ra.data, rb.data)
            self.assertEqual(ra.sequence, rb.sequence)

        # Storage-side full audit sequence identical, including seq numbers.
        self.assertEqual(signature(a), signature(b))
        # Full logical state identical.
        self.assertEqual(a.fingerprint(), b.fingerprint())
        a.assert_invariants()
        b.assert_invariants()

    def test_script_step_objects_and_client_values(self):
        sess = self.build()
        steps = [ScriptStep.coerce(s) for s in SCRIPT]
        run = sess.run_script(steps)
        self.assertTrue(run.ok)
        values = run.client_values()
        # The two writes are immediately visible through later reads.
        self.assertEqual(values[3], b"A" * 32)   # read bid 2 after write
        self.assertEqual(values[6], make_payload(9, 32))  # created bid 9
        self.assertIsNone(values[4])             # missing bid 404
        self.assertIsNone(values[9])             # second decoy query
        self.assertEqual(values[12], b"C" * 32)  # read bid 0 after write

    def test_replay_is_independent_of_caller_tape_object(self):
        # A pre-built RandomTape with the same contents behaves the same as
        # a plain list (the engine wraps lists itself).
        from replay_oram import RandomTape

        a = self.build()
        b = ReplayORAM(
            depth=2, bucket_capacity=3, block_size=32,
            tape=RandomTape(TAPE), initial_blocks=dict(BLOCKS),
            stash_capacity=32,
        )
        self.assertTrue(a.run_script(SCRIPT).ok)
        self.assertTrue(b.run_script(SCRIPT).ok)
        self.assertEqual(signature(a), signature(b))
        self.assertEqual(a.fingerprint(), b.fingerprint())


if __name__ == "__main__":
    unittest.main()
