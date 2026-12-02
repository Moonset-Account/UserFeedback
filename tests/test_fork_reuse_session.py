"""Forking, withdrawal, continuation and common-prefix state reuse."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from constrained_decoding import (  # noqa: E402
    EosNotAllowed,
    Session,
    TokenNotAllowed,
)

from fixtures import W1, decoder1  # noqa: E402


class PrefixTreeReuseTests(unittest.TestCase):
    def setUp(self):
        self.d = decoder1(max_output_bytes=12, eos_id=99)
        self.root = self.d.root

    def test_child_state_is_cached_per_parent(self):
        first = self.root.fork(0)
        second = self.root.fork(0)
        self.assertIs(first, second)
        self.assertEqual(first.path, (0,))
        self.assertIs(first.parent, self.root)
        self.assertEqual(first.last_token_id, 0)

        c1 = first.fork(1)
        c2 = first.fork(1)
        self.assertIs(c1, c2)
        self.assertIs(c1.parent, first)
        self.assertEqual(c1.path, (0, 1))

    def test_undo_returns_parent(self):
        state = self.root.fork(0).fork(1).fork(2)
        self.assertEqual(state.path, (0, 1, 2))
        self.assertEqual(state.undo().path, (0, 1))
        self.assertEqual(state.undo().undo().path, (0,))
        self.assertIs(state.undo().undo().undo(), self.root)
        self.assertIsNone(self.root.undo())

    def test_session_advance_and_back_reuse_same_nodes(self):
        session = Session(self.d)
        s1 = session.advance(0)
        s2 = s1.advance(1)
        s3 = s2.advance(2)

        # The session cursor states are exactly the cached tree nodes.
        self.assertIs(s3.state, self.root.fork(0).fork(1).fork(2))
        self.assertIs(s2.state, self.root.fork(0).fork(1))
        self.assertIs(s1.state, self.root.fork(0))

        back2 = s3.back()
        self.assertIs(back2.state, s2.state)
        back1 = back2.back()
        self.assertIs(back1.state, s1.state)
        back0 = back1.back()
        self.assertIs(back0.state, self.root)

    def test_two_branches_share_common_prefix_state(self):
        branch_a = Session(self.d).advance(0).advance(1).advance(2)  # 你好汉
        branch_b = Session(self.d).advance(0).advance(1).advance(5)  # 你好+汉头
        # Both branches pass through the identical 你好 node.
        self.assertIs(branch_a.back().state, branch_b.back().state)
        common = branch_a.back().state
        self.assertEqual(common.data, b"\xe4\xbd\xa0\xe5\xa5\xbd")
        # Forking the same next id from the shared node yields one child.
        self.assertIs(common.fork(2), common.fork(2))
        self.assertEqual(branch_a.state.data, W1)

    def test_strict_advance_rejects_masked_token(self):
        session = Session(self.d)
        # At root only id 0 is allowed.
        with self.assertRaises(TokenNotAllowed) as ctx:
            session.advance(1)
        self.assertEqual(ctx.exception.token_id, 1)
        # strict=False still takes the raw tree edge (low-level exploration).
        raw = session.advance(1, strict=False)
        self.assertEqual(raw.state.path, (1,))

    def test_finish_requires_complete_sentence_and_back_withdraws_eos(self):
        incomplete = Session(self.d).advance(0)  # 你
        with self.assertRaises(EosNotAllowed):
            incomplete.finish()

        complete = Session(self.d).advance(0).advance(1).advance(2)  # 你好汉
        ended = complete.finish()
        self.assertTrue(ended.ended)
        self.assertEqual(ended.visible_text, "你好汉")
        with self.assertRaises(Exception):
            ended.advance(3)
        # Withdraw EOS -> same complete state, active again.
        reopened = ended.back()
        self.assertFalse(reopened.ended)
        self.assertIs(reopened.state, complete.state)
        # Withdrawing the last byte action returns to 你好.
        self.assertIs(reopened.back().state, complete.state.parent)

    def test_continue_from_arbitrary_bytes_shares_engine_caches(self):
        # Resume at 你好 (a prefix that another component may have produced).
        resumed = Session.continue_from(self.d, b"\xe4\xbd\xa0\xe5\xa5\xbd")
        self.assertTrue(resumed.state.external)
        self.assertEqual(resumed.visible_text, "你好")
        self.assertEqual(resumed.allowed().token_ids, (2, 5))

        # Continue along the split-character route to the same W1 bytes that
        # the token-path tree reached via [0,1,2].
        reached = resumed.advance(5).advance(6)
        self.assertEqual(reached.state.data, W1)
        tree_w1 = self.root.fork(0).fork(1).fork(2)
        self.assertEqual(reached.state.allowed(), tree_w1.allowed())
        # Parse analysis objects for equal bytes are memoized/shared.
        self.assertIs(self.d.analyze(W1), self.d.analyze(reached.state.data))
        self.assertIs(self.d.analyze(W1), self.d.analyze(tree_w1.data))

    def test_different_tokenizations_same_bytes_share_analysis_and_mask(self):
        paths = [
            (0, 1, 2),          # 你 + 好 + 汉
            (0, 1, 5, 6),       # 你 + 好 + 汉头2 + 汉尾1
            (0, 9, 8, 6),       # 你 + E5 + cross token + 89
        ]
        states = []
        for path in paths:
            state = self.root
            for tid in path:
                state = state.fork(tid)
            states.append(state)
        for state in states:
            self.assertEqual(state.data, W1)
            self.assertTrue(state.is_complete)
            self.assertEqual(state.allowed().token_ids, (3, 4))
            self.assertTrue(state.allowed().eos_allowed)
        # All three byte prefixes hit the same cached analysis entry.
        analyses = {id(self.d.analyze(s.data)) for s in states}
        self.assertEqual(len(analyses), 1)
        stats = self.d.cache_stats()
        self.assertGreaterEqual(stats["analysis_entries"], 1)
        self.assertGreaterEqual(stats["completion_entries"], 1)

    def test_session_fork_returns_independent_cursor_at_shared_child(self):
        session = Session(self.d).advance(0).advance(1)
        branch_x = session.fork(2)
        branch_y = session.fork(5)
        # The parent session cursor is unchanged; branches share cached nodes.
        self.assertEqual(session.path, (0, 1))
        self.assertIs(branch_x.state, session.state.fork(2))
        self.assertIs(branch_y.state, session.state.fork(5))
        self.assertEqual(branch_x.state.parent, branch_y.state.parent)


if __name__ == "__main__":
    unittest.main(verbosity=2)
