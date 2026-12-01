"""Tests for conv_receiver.

Every decoding result is checked against an independent brute-force
enumerator over all information sequences (and, for tail-biting frames, all
start states), so agreement is evidence about semantics rather than about the
implementation checking itself.
"""

from __future__ import annotations

import itertools
import pathlib
import random
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import conv_receiver as cr  # noqa: E402


# ---------------------------------------------------------------------------
# Reference codes (four states, two memory bits)
# ---------------------------------------------------------------------------
def nasa_rate_half():
    """K=3, rate 1/2, G1=7, G2=5.  State bits are (u[t-1], u[t-2])."""
    rows = []
    for state in range(4):
        a, b = state >> 1, state & 1
        row = []
        for u in (0, 1):
            out1 = u ^ a ^ b
            out2 = u ^ b
            row.append(((u << 1) | a, (out1, out2)))
        rows.append(row)
    return rows


def simple_rate_half():
    """State = (s1, s0) with s0 newest; out = (u ^ s1, u ^ s0)."""
    rows = []
    for state in range(4):
        s1, s0 = state >> 1, state & 1
        row = []
        for u in (0, 1):
            row.append((((u << 1) | s1) & 3, (u ^ s1, u ^ s0)))
        rows.append(row)
    return rows


def rate_third():
    """Three output bits per input; arbitrary but deterministic."""
    rows = []
    for state in range(4):
        s1, s0 = state >> 1, state & 1
        row = []
        for u in (0, 1):
            row.append(((u << 1) | s1, (u ^ s1, u ^ s0, s1 ^ s0 ^ u)))
        rows.append(row)
    return rows


def relays_code():
    """A random-looking but fixed four-state table."""
    rows = []
    for state in range(4):
        row = []
        for u in (0, 1):
            nxt = (state * 3 + u * 5 + state * u) % 4
            row.append((nxt, (u ^ (state >> 1), u ^ (state & 1) ^ 1)))
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Independent brute-force decoder
# ---------------------------------------------------------------------------
def survivors(info_len, code, puncture):
    n = code.symbol_bits
    if isinstance(puncture, str):
        pattern = [int(char) for char in puncture]
    else:
        pattern = [int(value) for value in puncture]
    return [raw for raw in range(info_len * n) if pattern[raw % len(pattern)] == 1]


def brute_force(
    code,
    puncture,
    perm,
    costs,
    info_len,
    mode,
    start_state=None,
    end_state=None,
):
    """Enumerate every candidate; return (cost, bits, definite, start, end).

    ``perm`` maps transmission index to punctured-stream index.  Returns None
    if no valid path exists.  The returned bits are the lexicographically
    smallest optimal sequence.
    """
    survivors_list = survivors(info_len, code, puncture)
    if perm is None:
        perm = tuple(range(len(survivors_list)))
    if len(costs) != len(survivors_list):
        raise AssertionError(
            f"reference given {len(costs)} cost pairs for "
            f"{len(survivors_list)} survivors"
        )

    def total_cost(raw_bits):
        total = 0
        for k in range(len(perm)):
            raw_index = survivors_list[perm[k]]
            total += costs[k][raw_bits[raw_index]]
        return total

    best_cost = None
    best_sequences = []
    for bits in itertools.product((0, 1), repeat=info_len):
        candidates = []
        if mode == "terminated":
            raw, final = code.encode(bits, start_state)
            if final == end_state:
                candidates.append((raw, start_state, final))
        else:
            for start in range(4):
                raw, final = code.encode(bits, start)
                if final == start:
                    candidates.append((raw, start, final))
        for raw, start, final in candidates:
            cost = total_cost(raw)
            if best_cost is None or cost < best_cost:
                best_cost = cost
                best_sequences = [(bits, start)]
            elif cost == best_cost:
                best_sequences.append((bits, start))

    if best_cost is None:
        return None
    bits, start = min(best_sequences)
    definite = tuple(
        len({seq[0][i] for seq in best_sequences}) == 1
        for i in range(info_len)
    )
    end = start if mode == "tail-biting" else end_state
    return best_cost, bits, definite, start, end


def naive_per_end_state(code, puncture, perm, costs, info_len):
    """The tempting-but-wrong tail-biting shortcut, used only in one test.

    A single forward pass from cost 0 in *every* state, then the cheapest
    final state is chosen -- without checking that the path's own initial
    state equals its final state.
    """
    survivors_list = survivors(info_len, code, puncture)
    if perm is None:
        perm = tuple(range(len(survivors_list)))
    pair_at = {}
    for k, stream_index in enumerate(perm):
        pair_at[survivors_list[stream_index]] = costs[k]

    metrics = {s: (0, [], s) for s in range(4)}
    for t in range(info_len):
        new = {}
        for state, (base, bits, start) in metrics.items():
            for u in (0, 1):
                nxt, outs = code.transition(state, u)
                extra = sum(
                    pair_at[t * code.symbol_bits + off][out]
                    for off, out in enumerate(outs)
                )
                cand = (base + extra, bits + [u], start)
                if nxt not in new or cand < new[nxt]:
                    new[nxt] = cand
        metrics = new
    end, (cost, bits, start) = min(metrics.items(), key=lambda item: item[1][0])
    return cost, bits, start, end


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
class RandomCrossCheck(unittest.TestCase):
    """Random frames of every shape decode identically to brute force."""

    def _check(self, seed):
        rng = random.Random(seed)
        code = cr.ConvolutionalCode(
            rng.choice([nasa_rate_half(), simple_rate_half(), rate_third(), relays_code()])
        )
        info_len = rng.randint(1, 7)
        raw_len = info_len * code.symbol_bits
        pattern_len = rng.randint(1, min(6, raw_len))
        pattern = tuple(rng.choice((0, 1)) for _ in range(pattern_len))
        if not any(pattern):
            pattern = tuple(1 if i == 0 else 0 for i in range(pattern_len))
        surv = survivors(info_len, code, pattern)
        perm = list(range(len(surv)))
        rng.shuffle(perm)
        if rng.random() < 0.3:
            perm = None
        perm_t = tuple(range(len(surv))) if perm is None else tuple(perm)
        costs = [(rng.randint(0, 5), rng.randint(0, 5)) for _ in range(len(surv))]
        mode = rng.choice(("tail-biting", "terminated"))
        if mode == "terminated":
            start = rng.randrange(4)
            end = rng.randrange(4)
        else:
            start = end = None

        expected = brute_force(
            code, pattern, perm_t, costs, info_len, mode, start, end
        )
        try:
            result = cr.decode_frame(
                code,
                pattern,
                perm,
                costs,
                info_len,
                termination=mode,
                start_state=start,
                end_state=end,
            )
        except cr.NoValidPathError:
            self.assertIsNone(expected, f"seed={seed}: unexpected no-path")
            return

        self.assertIsNotNone(expected, f"seed={seed}: reference found no path")
        exp_cost, exp_bits, exp_definite, exp_start, exp_end = expected
        self.assertEqual(result.cost, exp_cost, f"seed={seed}")
        self.assertEqual(result.info_bits, exp_bits, f"seed={seed}")
        self.assertEqual(result.definite, exp_definite, f"seed={seed}")
        self.assertEqual(result.start_state, exp_start, f"seed={seed}")
        self.assertEqual(result.end_state, exp_end, f"seed={seed}")

    def test_random_cross_check(self):
        for seed in range(120):
            self._check(seed)


class SliceInvariance(unittest.TestCase):
    """Any batching of the arriving costs decodes the same frame."""

    def test_exhaustive_splits_on_punctured_frame(self):
        code = cr.ConvolutionalCode(nasa_rate_half())
        pattern = (1, 0, 1, 1, 0, 1)  # period 6; cuts fall inside periods
        info_len = 4
        surv = survivors(info_len, code, pattern)
        self.assertEqual(len(surv), 5)  # raw bits 0..7, pattern[0..5,0,1]
        costs = [(0, 4), (2, 3), (5, 1), (1, 1), (3, 0)]
        perm = (3, 0, 4, 1, 2)
        reference = cr.decode_frame(
            code, pattern, perm, costs, info_len, termination="tail-biting"
        )
        total = len(costs)
        for cut1 in range(total + 1):
            for cut2 in range(cut1, total + 1):
                receiver = cr.FrameReceiver(
                    code, pattern, perm, info_len, termination="tail-biting"
                )
                receiver.feed([])
                receiver.feed(costs[:cut1])
                receiver.feed([])
                receiver.feed(costs[cut1:cut2])
                receiver.feed(costs[cut2:])
                receiver.feed([])
                self.assertEqual(receiver.finalize(), reference, f"cuts={cut1},{cut2}")

    def test_every_single_cut_matches_single_shot(self):
        code = cr.ConvolutionalCode(rate_third())
        pattern = (1, 1, 0, 1, 1)  # period 5 with a puncture inside each period
        info_len = 4
        surv = survivors(info_len, code, pattern)
        self.assertEqual(len(surv), 10)
        perm = (7, 0, 5, 2, 8, 1, 4, 6, 3, 9)
        costs = [
            (0, 2), (1, 1), (3, 0), (0, 1), (1, 0),
            (4, 4), (0, 3), (2, 0), (2, 2), (5, 1),
        ]
        reference = cr.decode_frame(
            code,
            pattern,
            perm,
            costs,
            info_len,
            termination="terminated",
            start_state=2,
            end_state=1,
        )
        for cut in range(len(costs) + 1):
            receiver = cr.FrameReceiver(
                code,
                pattern,
                perm,
                info_len,
                termination="terminated",
                start_state=2,
                end_state=1,
            )
            receiver.feed(costs[:cut])
            receiver.feed(costs[cut:])
            self.assertEqual(receiver.finalize(), reference, f"cut={cut}")

    def test_mid_symbol_split_is_equivalent(self):
        # A split exactly between the two bits of one encoded symbol.
        code = cr.ConvolutionalCode(nasa_rate_half())
        pattern = "101"
        info_len = 5
        surv = survivors(info_len, code, pattern)
        costs = [(i % 3, (i + 1) % 3) for i in range(len(surv))]
        receiver = cr.FrameReceiver(code, pattern, None, info_len)
        receiver.feed(costs)
        expected = receiver.finalize()

        receiver = cr.FrameReceiver(code, pattern, None, info_len)
        receiver.feed(costs[:1])  # one transmitted bit = half a symbol
        receiver.feed(costs[1:])
        self.assertEqual(receiver.finalize(), expected)

    def test_one_bit_per_call_matches_single_shot(self):
        code = cr.ConvolutionalCode(simple_rate_half())
        pattern = (1, 1, 0)  # rate 2/3 after puncturing
        info_len = 4
        surv = survivors(info_len, code, pattern)
        costs = [(i, len(surv) - i) for i in range(len(surv))]
        reference = cr.decode_frame(code, pattern, None, costs, info_len)
        receiver = cr.FrameReceiver(code, pattern, None, info_len)
        for pair in costs:
            receiver.feed([pair])
        self.assertEqual(receiver.finalize(), reference)


class TailBitingTrap(unittest.TestCase):
    """The wrong-start-state trap the task calls out."""

    @classmethod
    def setUpClass(cls):
        cls.frame = cls._find_trap_frame()

    @staticmethod
    def _find_trap_frame():
        """Seeded search for a frame exposing the per-end-state shortcut.

        The frame contains a genuine middle erasure: a transmitted pair that
        costs the same for both values, so that bit carries no evidence.
        """
        code = cr.ConvolutionalCode(nasa_rate_half())
        info_len = 6
        total_bits = info_len * code.symbol_bits  # 12 raw bits, no puncturing
        middle = total_bits // 2
        rng = random.Random(2024)
        for _ in range(20000):
            costs = [(rng.randint(0, 4), rng.randint(0, 4)) for _ in range(total_bits)]
            costs[middle] = (0, 0)  # erasure in the middle of the frame
            truth = brute_force(
                code, (1,), tuple(range(total_bits)), costs, info_len, "tail-biting"
            )
            if truth is None:
                continue
            naive = naive_per_end_state(code, (1,), None, costs, info_len)
            naive_cost, naive_bits, naive_start, naive_end = naive
            if naive_start != naive_end and naive_cost < truth[0]:
                return {
                    "code": code,
                    "costs": costs,
                    "truth": truth,
                    "naive": naive,
                }
        raise AssertionError("seeded search found no trap frame")

    def test_wrong_start_is_rejected(self):
        frame = self.frame
        truth = frame["truth"]
        naive_cost, naive_bits, naive_start, naive_end = frame["naive"]
        result = cr.decode_frame(
            frame["code"], (1,), None, frame["costs"], len(truth[1])
        )
        # The shortcut's cheaper path is not closed: its initial state differs
        # from its final state, so it is not a valid tail-biting codeword.
        self.assertNotEqual(naive_start, naive_end)
        self.assertLess(naive_cost, truth[0])
        # Correct decoding refuses that path and returns the best closed one.
        self.assertEqual(result.cost, truth[0])
        self.assertEqual(result.info_bits, truth[1])
        self.assertEqual(result.start_state, result.end_state)
        self.assertNotEqual(tuple(naive_bits), result.info_bits)

    def test_brute_force_agrees_on_that_frame(self):
        frame = self.frame
        truth = frame["truth"]
        result = cr.decode_frame(
            frame["code"], (1,), None, frame["costs"], len(truth[1])
        )
        self.assertEqual(result.info_bits, truth[1])
        self.assertEqual(result.cost, truth[0])
        self.assertEqual(result.definite, truth[2])

    def test_tail_biting_shortcut_would_fail(self):
        # Explicitly demonstrate that a comparison over per-end-state local
        # optima yields a cheaper but start!=end answer on this frame, i.e.
        # that closure checking is essential rather than cosmetic.
        frame = self.frame
        naive_cost, _, naive_start, naive_end = frame["naive"]
        self.assertTrue(naive_start != naive_end)
        self.assertLess(naive_cost, frame["truth"][0])

    def test_fully_erased_frame_flags_all_bits_ambiguous(self):
        code = cr.ConvolutionalCode(simple_rate_half())
        info_len = 3
        costs = [(0, 0)] * (2 * info_len)
        result = cr.decode_frame(code, (1,), None, costs, info_len)
        truth = brute_force(
            code, (1,), tuple(range(6)), costs, info_len, "tail-biting"
        )
        self.assertEqual(result.info_bits, truth[1])
        self.assertEqual(result.definite, truth[2])
        self.assertEqual(result.definite, (False, False, False))


class PuncturedBits(unittest.TestCase):
    def test_punctured_positions_never_enter_the_cost(self):
        code = cr.ConvolutionalCode(nasa_rate_half())
        pattern = (1, 0, 0, 1)  # raw positions 1 and 2 are dormant
        info_len = 4
        surv = survivors(info_len, code, pattern)
        self.assertEqual(len(surv), 4)
        costs = [(0, 1), (2, 0), (0, 2), (1, 1)]
        reference = cr.decode_frame(code, pattern, None, costs, info_len)
        raw, _ = code.encode(reference.info_bits, reference.start_state)
        total = 0
        for stream_index, cost_pair in enumerate(costs):
            raw_index = surv[stream_index]
            total += cost_pair[raw[raw_index]]
        self.assertEqual(reference.cost, total)

    def test_puncturing_changes_transmission_length(self):
        code = cr.ConvolutionalCode(rate_third())
        pattern = "101"
        info_len = 5
        receiver = cr.FrameReceiver(code, pattern, None, info_len)
        raw_len = info_len * 3
        expected = sum(
            1 for i in range(raw_len) if pattern[i % len(pattern)] == "1"
        )
        self.assertEqual(receiver.expected_cost_count, expected)


class FixedStates(unittest.TestCase):
    def test_terminated_frame_honours_start_and_end(self):
        code = cr.ConvolutionalCode(nasa_rate_half())
        info_len = 5
        n = code.symbol_bits
        costs = [(0, 2), (1, 1)] * info_len
        for start in range(4):
            for end in range(4):
                truth = brute_force(
                    code,
                    (1,),
                    tuple(range(info_len * n)),
                    costs,
                    info_len,
                    "terminated",
                    start,
                    end,
                )
                if truth is None:
                    with self.assertRaises(cr.NoValidPathError):
                        cr.decode_frame(
                            code,
                            (1,),
                            None,
                            costs,
                            info_len,
                            termination="terminated",
                            start_state=start,
                            end_state=end,
                        )
                    continue
                result = cr.decode_frame(
                    code,
                    (1,),
                    None,
                    costs,
                    info_len,
                    termination="terminated",
                    start_state=start,
                    end_state=end,
                )
                self.assertEqual(result.cost, truth[0], f"{start}->{end}")
                self.assertEqual(result.info_bits, truth[1], f"{start}->{end}")
                self.assertEqual(result.start_state, start)
                self.assertEqual(result.end_state, end)

    def test_tail_biting_rejects_explicit_states(self):
        code = cr.ConvolutionalCode(nasa_rate_half())
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(
                code, (1,), None, 4, termination="tail-biting", start_state=1
            )

    def test_terminated_requires_states(self):
        code = cr.ConvolutionalCode(nasa_rate_half())
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(code, (1,), None, 4, termination="terminated")


class ErrorHandling(unittest.TestCase):
    def setUp(self):
        self.code = cr.ConvolutionalCode(nasa_rate_half())
        self.receiver = cr.FrameReceiver(self.code, (1,), None, 3)
        self.costs = [(0, 1)] * 6

    def test_incomplete_frame_raises(self):
        self.receiver.feed(self.costs[:5])
        with self.assertRaises(cr.FrameIncompleteError):
            self.receiver.finalize()

    def test_rejected_slice_leaves_receiver_unchanged(self):
        with self.assertRaises(cr.InvalidInputError):
            self.receiver.feed([(0, 1), (0, 1, 2)])
        self.assertEqual(self.receiver.received_cost_count, 0)
        self.receiver.feed(self.costs)
        self.assertIsNotNone(self.receiver.finalize())

    def test_overfeed_raises(self):
        with self.assertRaises(cr.InvalidInputError):
            self.receiver.feed(self.costs + [(0, 1)])

    def test_feed_after_finalize_raises(self):
        self.receiver.feed(self.costs)
        self.receiver.finalize()
        with self.assertRaises(cr.InvalidInputError):
            self.receiver.feed([(0, 1)])

    def test_bad_cost_pair_rejected(self):
        with self.assertRaises(cr.InvalidInputError):
            self.receiver.feed([(0, 1, 2)])
        with self.assertRaises(cr.InvalidInputError):
            self.receiver.feed([(0.5, 1)])

    def test_reset_allows_reuse(self):
        self.receiver.feed(self.costs)
        first = self.receiver.finalize()
        self.receiver.reset()
        self.assertEqual(self.receiver.received_cost_count, 0)
        self.receiver.feed(self.costs)
        second = self.receiver.finalize()
        self.assertIsInstance(first, cr.DecodeResult)
        self.assertEqual(second, first)

    def test_all_zero_mask_is_degenerate_but_coherent(self):
        # Nothing is transmitted: every value costs nothing, so the result is
        # the lexicographically smallest valid frame and all bits are tied.
        code = cr.ConvolutionalCode(simple_rate_half())
        info_len = 3
        receiver = cr.FrameReceiver(code, (0, 0), None, info_len)
        self.assertEqual(receiver.expected_cost_count, 0)
        result = receiver.finalize()
        truth = brute_force(
            code, (0, 0), tuple(), [], info_len, "tail-biting"
        )
        self.assertEqual(result.cost, truth[0])
        self.assertEqual(result.info_bits, truth[1])
        self.assertEqual(result.definite, truth[2])

    def test_bad_puncture(self):
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(self.code, (), None, 3)
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(self.code, (2,), None, 3)
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(self.code, (0, 1.0), None, 3)

    def test_bad_interleaver(self):
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(self.code, (1,), (0, 1, 2, 3, 4), 3)
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(self.code, (1,), (0, 0, 1, 2, 3, 4), 3)

    def test_bad_info_len(self):
        with self.assertRaises(cr.ConfigurationError):
            cr.FrameReceiver(self.code, (1,), None, 0)

    def test_bad_transition_table(self):
        with self.assertRaises(cr.ConfigurationError):
            cr.ConvolutionalCode([[0, 0], [0, 0]])
        bad = nasa_rate_half()
        bad[0][0] = (9, (0, 1))
        with self.assertRaises(cr.ConfigurationError):
            cr.ConvolutionalCode(bad)
        bad = nasa_rate_half()
        bad[0][0] = (0, (0, 2))
        with self.assertRaises(cr.ConfigurationError):
            cr.ConvolutionalCode(bad)
        bad = nasa_rate_half()
        bad[0][0] = (0, (0,))
        with self.assertRaises(cr.ConfigurationError):
            cr.ConvolutionalCode(bad)

    def test_impossible_frame_reports_no_path(self):
        code = cr.ConvolutionalCode(nasa_rate_half())
        # From state 0 one input bit can only reach 0 or 2, never 3.
        receiver = cr.FrameReceiver(
            code, (1,), None, 1, termination="terminated", start_state=0, end_state=3
        )
        receiver.feed([(0, 0), (0, 0)])
        with self.assertRaises(cr.NoValidPathError):
            receiver.finalize()


class BlockInterleaver(unittest.TestCase):
    def test_block_interleaver_is_a_permutation(self):
        self.assertEqual(cr.build_block_interleaver(2, 3), (0, 3, 1, 4, 2, 5))
        for rows, cols in ((2, 3), (3, 4), (1, 5), (5, 1), (4, 4)):
            perm = cr.build_block_interleaver(rows, cols)
            self.assertEqual(len(perm), rows * cols)
            self.assertEqual(sorted(perm), list(range(rows * cols)))

    def test_block_interleaver_decode_matches_reference(self):
        code = cr.ConvolutionalCode(nasa_rate_half())
        info_len = 3
        perm = cr.build_block_interleaver(2, 3)
        stream = [(0, 2), (1, 1), (3, 0), (2, 2), (0, 3), (1, 0)]
        reference = cr.decode_frame(code, (1,), perm, stream, info_len)
        truth = brute_force(code, (1,), perm, stream, info_len, "tail-biting")
        self.assertEqual(reference.cost, truth[0])
        self.assertEqual(reference.info_bits, truth[1])
        self.assertEqual(reference.definite, truth[2])

    def test_bad_block_shapes(self):
        with self.assertRaises(cr.ConfigurationError):
            cr.build_block_interleaver(0, 3)


class EncoderSanity(unittest.TestCase):
    def test_encode_round_trip_shape(self):
        code = cr.ConvolutionalCode(rate_third())
        raw, end = code.encode([1, 0, 1, 1], start_state=2)
        self.assertEqual(len(raw), 12)
        self.assertIn(end, range(4))
        self.assertEqual(set(raw) <= {0, 1}, True)


if __name__ == "__main__":
    unittest.main()
