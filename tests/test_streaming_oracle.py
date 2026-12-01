"""Core validation: kernel vs an independent brute-force enumeration oracle.

Covers the task's mandated scenario (two consecutive identical tokens with a
mid-stream score tie, checked against whole-segment enumeration), the two legal
terminal tie case, the "insufficient remaining frames" pruning rule, and
deterministic randomized synthetic cases with interleaved shard schedules.
"""

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from online_forced_align import (  # noqa: E402
    OnlineForcedAligner,
    align_full,
    compute_consensus,
    forward_dp,
)
from oracle_ref import checkpoint_reference, full_enumeration  # noqa: E402


def feed_schedule(aligner, frames, chunks, *, use_dict=False, shard_prefix="s"):
    """Feed ``frames`` in ``chunks`` (list of chunk sizes) with global starts."""
    pos = 0
    publications = []
    for i, size in enumerate(chunks):
        batch = frames[pos:pos + size]
        if use_dict:
            labels = aligner.labels
            batch = [{lab: int(row[j]) for j, lab in enumerate(labels)}
                     for row in batch]
        pub = aligner.feed_frames(batch, start=pos, shard_id=f"{shard_prefix}-{i}")
        publications.append(pub)
        pos += size
    assert pos == len(frames)
    return publications


class TestMandatedSameWordMidTie(unittest.TestCase):
    """两个连续同词且中段出现平分 —— 对照整段枚举。"""

    TOKENS = ["早", "早"]
    BLANK = "<B>"
    LABELS = ["<B>", "早"]
    # columns: [<B>, 早]
    # frame 2 gives both "stay on first 早 (state 1)" and "move into the
    # middle blank (state 2)" score 3; the two routes tie at total 24 and
    # reconverge at state 2 on frame 3.
    FRAMES = [
        [0, 5],
        [0, 4],
        [3, 3],   # <-- mid-segment tie point at frame 2
        [4, 2],
        [1, 6],
        [2, 1],
    ]

    def test_one_frame_shards_match_checkpoint_oracle_at_every_step(self):
        aligner = OnlineForcedAligner(self.TOKENS, self.BLANK, 6, labels=self.LABELS)
        expected_L = [0, 0, 0, 1, 2, 2]
        for f in range(1, 7):
            pub = aligner.push(self.FRAMES[f - 1], frame_index=f - 1)
            L_ref, cand_ref, _union, _states = checkpoint_reference(
                self.TOKENS, self.BLANK, self.LABELS, self.FRAMES, 6, f
            )
            self.assertEqual(pub.received_prefix, f)
            self.assertEqual(pub.committed_frames, expected_L[f - 1],
                             msg=f"locked length at f={f}")
            self.assertEqual(pub.committed_frames, L_ref, msg=f"oracle L at f={f}")
            self.assertEqual(pub.candidate_states, cand_ref,
                             msg=f"candidates at f={f}")
            self.assertEqual(pub.locked_states,
                             tuple(
                                 # rebuild the unanimous prefix from oracle union
                                 _unanimous_prefix_states(
                                     self.TOKENS, self.BLANK, self.LABELS,
                                     self.FRAMES, 6, f, pub.committed_frames
                                 )
                             ))

    def test_coarse_shards_also_match_oracle(self):
        aligner = OnlineForcedAligner(self.TOKENS, self.BLANK, 6, labels=self.LABELS)
        pubs = feed_schedule(aligner, self.FRAMES, [2, 2, 2])
        for pub, f in zip(pubs, [2, 4, 6]):
            L_ref, cand_ref, _u, _s = checkpoint_reference(
                self.TOKENS, self.BLANK, self.LABELS, self.FRAMES, 6, f
            )
            self.assertEqual(pub.committed_frames, L_ref)
            self.assertEqual(pub.candidate_states, cand_ref)
        # Publication events announce frames 0 and 1 exactly once, in order.
        self.assertEqual([(e.from_frame, e.to_frame) for e in aligner.events],
                         [(0, 1), (1, 2)])
        announced = aligner.published_assignments()
        self.assertEqual(sorted(announced), [0, 1])
        self.assertEqual([announced[0].state_id, announced[1].state_id], [1, 1])

    def test_final_matches_whole_segment_enumeration(self):
        final = align_full(self.TOKENS, self.FRAMES, self.BLANK, labels=self.LABELS)
        best, top, winners, common, frame_sets, states = full_enumeration(
            self.TOKENS, self.BLANK, self.LABELS, self.FRAMES
        )
        self.assertEqual(final.best_score, best)
        self.assertEqual(best, 24)
        self.assertEqual(final.winning_terminals, winners)
        self.assertEqual(winners, (4,))  # trailing blank wins outright
        self.assertFalse(final.terminal_tie)
        self.assertEqual(final.optimal_path_count, len(top))
        self.assertEqual(final.optimal_path_count, 2)
        self.assertEqual(final.committed_frames, common)
        self.assertEqual(common, 2)

        # The two globally optimal paths are exactly the mid-tie alternatives.
        self.assertEqual(set(top), {
            (1, 1, 2, 2, 3, 4),  # advance into middle blank at frame 2
            (1, 1, 1, 2, 3, 4),  # stay on first same-word token through frame 2
        })
        # The forbidden same-word skip (state 1 -> state 3 in one frame) is
        # absent from every enumerated / kernel path.
        for path in top:
            for a, b in zip(path, path[1:]):
                self.assertFalse(a == 1 and b == 3)
        self.assertEqual(final.best_path, (1, 1, 2, 2, 3, 4))

        # The mid-segment equal-score divergence is reported as its own item.
        self.assertEqual([tp.frame for tp in final.tie_points], [2])
        self.assertEqual(
            {a.state_id for a in final.tie_points[0].alternatives}, {1, 2}
        )
        # Same label for states 1 and 3, but the divergence at frame 2 is
        # between state 1 (word position #0) and state 2 (middle blank):
        # positions are never merged by label.
        alt_by_id = {a.state_id: a for a in final.tie_points[0].alternatives}
        self.assertEqual(alt_by_id[1].token_index, 0)
        self.assertIsNone(alt_by_id[2].token_index)

        # Locked token attribution inside the stable prefix: token #0 occupies
        # frames 0 and 1 (its two distinct position id is state 1).
        lock0 = final.token_spans[0]
        self.assertEqual((lock0.token_index, lock0.state_id, lock0.frames),
                         (0, 1, (0, 1)))
        self.assertEqual(final.token_spans[1].state_id, 3)
        self.assertEqual(final.token_spans[1].frames, (4,))

    def test_dict_frames_produce_identical_crosscheck(self):
        dict_frames = [{lab: v for lab, v in zip(self.LABELS, row)}
                       for row in self.FRAMES]
        final = align_full(self.TOKENS, dict_frames, self.BLANK,
                           labels=self.LABELS)
        best, top, winners, common, _, _ = full_enumeration(
            self.TOKENS, self.BLANK, self.LABELS, dict_frames
        )
        self.assertEqual(final.best_score, best)
        self.assertEqual(final.optimal_path_count, len(top))
        self.assertEqual(final.committed_frames, common)


class TestTerminalTieReportedSeparately(unittest.TestCase):
    """Stream end: last token and trailing blank tie at equal score."""

    TOKENS = ["x"]
    BLANK = "<B>"
    LABELS = ["<B>", "x"]
    FRAMES = [[0, 3], [0, 3], [3, 3]]

    def test_terminal_tie_and_divergence_match_enumeration(self):
        aligner = OnlineForcedAligner(self.TOKENS, self.BLANK, 3, labels=self.LABELS)
        pubs = feed_schedule(aligner, self.FRAMES, [1, 1, 1])
        last_pub = pubs[-1]
        # At f=T the legal current states are exactly the two terminals.
        self.assertEqual(last_pub.candidate_states, (1, 2))
        self.assertEqual(last_pub.committed_frames, 2)
        self.assertEqual(last_pub.locked_states, (1, 1))

        final = aligner.finish()
        best, top, winners, common, frame_sets, _ = full_enumeration(
            self.TOKENS, self.BLANK, self.LABELS, self.FRAMES
        )
        self.assertEqual(final.best_score, 9)
        self.assertEqual(best, 9)
        self.assertEqual(final.terminal_scores, {1: 9, 2: 9})
        self.assertTrue(final.terminal_tie)
        self.assertEqual(final.winning_terminals, (1, 2))
        self.assertEqual(winners, (1, 2))
        self.assertEqual(final.optimal_path_count, len(top))
        self.assertEqual(len(top), 2)
        self.assertEqual(set(top), {(1, 1, 1), (1, 1, 2)})
        self.assertEqual(final.committed_frames, common)
        self.assertEqual(common, 2)
        # The equal-price terminal divergence is listed separately.
        self.assertEqual([tp.frame for tp in final.tie_points], [2])
        self.assertEqual(
            [tuple(a.state_id for a in tp.alternatives)
             for tp in final.tie_points],
            [(1, 2)],
        )
        # Every frame's state set agrees with enumeration.
        self.assertEqual(
            tuple(tp.frame for tp in final.tie_points),
            tuple(t for t, s in enumerate(frame_sets) if len(s) > 1),
        )


class TestViabilityPruning(unittest.TestCase):
    """States without enough remaining frames to reach the end must not block
    publication."""

    TOKENS = ["a", "b"]
    BLANK = "<B>"
    LABELS = ["<B>", "a", "b"]
    TOTAL = 4
    # At f=3 the all-leading-blank state 0 has accumulated score 200 but
    # needs 2 transitions to a terminal while only 1 frame remains.
    FRAMES_FIRST3 = [[0, 100, 0], [100, 1, 0], [100, 1, 0]]
    FRAME_LAST = [0, 0, 10]
    FRAMES = FRAMES_FIRST3 + [FRAME_LAST]

    def test_dead_state_excluded_and_prefix_publishes(self):
        aligner = OnlineForcedAligner(self.TOKENS, self.BLANK, self.TOTAL,
                                      labels=self.LABELS)
        for i, row in enumerate(self.FRAMES_FIRST3):
            aligner.push(row, frame_index=i)
        pub = aligner.current_publication()
        self.assertEqual(pub.received_prefix, 3)
        # state 0 (dist 2 > remaining 1) is pruned; the viable set starts at 1.
        self.assertNotIn(0, pub.candidate_states)
        self.assertEqual(pub.candidate_states, (1, 2, 3, 4))
        self.assertEqual(pub.committed_frames, 1)
        self.assertEqual(pub.locked_states, (1,))

        L_ref, cand_ref, _u, _s = checkpoint_reference(
            self.TOKENS, self.BLANK, self.LABELS, self.FRAMES, self.TOTAL, 3
        )
        self.assertEqual(pub.committed_frames, L_ref)
        self.assertEqual(pub.candidate_states, cand_ref)

        # Contrast: without the viability filter the dead high-score state's
        # all-blank history disagrees at frame 0 and blocks everything.
        rows = [tuple(r) for r in self.FRAMES_FIRST3]
        best, preds = forward_dp(aligner.states, aligner._column_of_state, rows)
        reachable = [p for p in range(len(aligner.states))
                     if best[2][p] is not None]
        unfiltered = compute_consensus(aligner.states, best, preds, reachable)
        self.assertEqual(unfiltered.length, 0)
        self.assertEqual(set(unfiltered.frame_state_sets[0]), {0, 1})

        # Complete the request and cross-check the final result.
        aligner.push(self.FRAME_LAST, frame_index=3)
        final = aligner.finish()
        best, top, winners, common, _fs, _ = full_enumeration(
            self.TOKENS, self.BLANK, self.LABELS, self.FRAMES
        )
        self.assertEqual(final.best_score, best)
        self.assertEqual(final.winning_terminals, winners)
        self.assertEqual(final.optimal_path_count, len(top))
        self.assertEqual(final.committed_frames, common)
        # The canonical reconstructed path is one of the enumerated optima.
        self.assertIn(final.best_path, top)


class TestRandomizedSyntheticCrossCheck(unittest.TestCase):
    """Deterministic local synthetic data across normal / boundary / interleaved
    shard schedules, always compared with whole/prefix enumeration."""

    SEED = 20261202

    def _generate_case(self, rng: random.Random, case_index: int):
        n_tokens = rng.choice([1, 2, 2, 3])
        # Draw words from a small pool so consecutive repeats happen often.
        pool = ["a", "b", "a", "x"]
        tokens = [rng.choice(pool) for _ in range(n_tokens)]
        blank = "<B>"
        extra_label = "z" if rng.random() < 0.3 else None
        labels = [blank] + list(dict.fromkeys(tokens))
        if extra_label:
            labels.append(extra_label)
        states = [(0, blank)]
        # minimum feasible frames (mirrors graph distance via kernel helper)
        from online_forced_align import shortest_distances, build_states, terminal_state_ids
        st = build_states(tokens, blank)
        dist0 = shortest_distances(st, terminal_state_ids(n_tokens))[0]
        total = dist0 + rng.randint(0, 4)
        # integer scores in a range that produces frequent ties (small range)
        lo, hi = rng.choice([(-2, 4), (0, 5), (1, 6), (-5, 2)])
        frames = []
        for _ in range(total):
            frames.append([rng.randint(lo, hi) for _ in labels])
        use_dict = rng.random() < 0.5
        # shard schedule: one-frame shards or random chunk boundaries
        if rng.random() < 0.4:
            chunks = [1] * total
        else:
            cuts = sorted(rng.sample(range(1, total), rng.randint(1, min(3, total - 1)))) \
                if total > 1 else []
            bounds = [0, *cuts, total]
            chunks = [bounds[i + 1] - bounds[i] for i in range(len(bounds) - 1)]
        return tokens, blank, labels, frames, total, chunks, use_dict

    def test_many_cases_every_checkpoint_matches_oracle(self):
        rng = random.Random(self.SEED)
        for case_index in range(16):
            tokens, blank, labels, frames, total, chunks, use_dict = \
                self._generate_case(rng, case_index)
            with self.subTest(case=case_index, tokens=tokens, total=total,
                              chunks=chunks, use_dict=use_dict):
                aligner = OnlineForcedAligner(
                    tokens, blank, total, labels=labels
                )
                pos = 0
                for chunk_index, size in enumerate(chunks):
                    batch = frames[pos:pos + size]
                    if use_dict:
                        batch = [
                            {lab: int(row[j]) for j, lab in enumerate(labels)}
                            for row in batch
                        ]
                    pub = aligner.feed_frames(
                        batch, start=pos,
                        shard_id=f"c{case_index}-s{chunk_index}",
                    )
                    pos += size
                    f = pos
                    L_ref, cand_ref, _union, _states = checkpoint_reference(
                        tokens, blank, labels, frames, total, f
                    )
                    self.assertEqual(
                        pub.committed_frames, L_ref,
                        msg=f"case {case_index} f={f}: L kernel={pub.committed_frames} "
                            f"oracle={L_ref}",
                    )
                    self.assertEqual(pub.candidate_states, cand_ref)
                    # Locked state prefix must equal the unanimous oracle prefix.
                    oracle_locked = _unanimous_prefix_states(
                        tokens, blank, labels, frames, total, f, L_ref
                    )
                    self.assertEqual(pub.locked_states, tuple(oracle_locked))
                self.assertEqual(pos, total)

                final = aligner.finish()
                best, top, winners, common, frame_sets, _st = full_enumeration(
                    tokens, blank, labels, frames
                )
                self.assertEqual(final.best_score, best)
                self.assertEqual(final.winning_terminals, winners)
                self.assertEqual(final.optimal_path_count, len(top))
                self.assertEqual(final.committed_frames, common)
                kernel_tie_frames = [tp.frame for tp in final.tie_points]
                oracle_tie_frames = [
                    t for t, states_at_t in enumerate(frame_sets)
                    if len(states_at_t) > 1
                ]
                self.assertEqual(kernel_tie_frames, oracle_tie_frames)
                # Canonical best path is one of the enumerated optimal paths.
                self.assertIn(final.best_path, top)
                # Every token position gets a span on the canonical path.
                self.assertEqual(len(final.token_spans), len(tokens))
                for span in final.token_spans:
                    self.assertGreaterEqual(span.first_frame, 0)


def _unanimous_prefix_states(tokens, blank, labels, frames, total_frames, f, length):
    """Return the fixed state id at each frame of the oracle consensus prefix.

    Uses the oracle union paths; only valid for ``length`` <= oracle L.
    """
    _L, _cand, union, _states = checkpoint_reference(
        tokens, blank, labels, frames, total_frames, f
    )
    locked = []
    for t in range(length):
        states_at_t = {seq[t] for seq in union}
        assert len(states_at_t) == 1
        locked.append(next(iter(states_at_t)))
    return locked


if __name__ == "__main__":
    unittest.main(verbosity=2)
