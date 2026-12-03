"""Tests for the 3-party RSS multiplication protocol and calculator engine."""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rss_crosscount.engine import RSSCalculator
from rss_crosscount.mailbox import Envelope
from rss_crosscount.party import ProtocolError
from rss_crosscount.sharing import split_secret

P = 7


class ScriptedRNG:
    """Deterministic RNG returning a fixed script of field draws."""

    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def randrange(self, n):
        if self.calls >= len(self.values):
            raise AssertionError(f"unexpected RNG draw #{self.calls}")
        v = self.values[self.calls]
        self.calls += 1
        if not (0 <= v < n):
            raise AssertionError(f"scripted value {v} out of range for n={n}")
        return v


def make_engine(p=P, seed=1234):
    return RSSCalculator(p=p, seed=seed)


class TestAdditionGate(unittest.TestCase):
    def test_add_is_local_and_correct(self):
        eng = make_engine()
        cid = eng.create_circuit("c")
        eng.add_input(cid, "x", 3)
        eng.add_input(cid, "y", 4)
        w = eng.add(cid, "add-g", "x", "y")
        self.assertEqual(w, "add-g")
        self.assertEqual(eng.accept(cid, w), (3 + 4) % P)
        # Addition needs no messages at all.
        self.assertEqual(eng.mailbox.sent, [])

    def test_add_chain(self):
        eng = make_engine(p=13)
        cid = eng.create_circuit("c")
        vals = [2, 5, 7, 11]
        for j, v in enumerate(vals):
            eng.add_input(cid, f"v{j}", v)
        acc = "v0"
        for j in range(1, len(vals)):
            acc = eng.add(cid, f"add{j}", acc, f"v{j}")
        self.assertEqual(eng.accept(cid, acc), sum(vals) % 13)

    def test_add_matches_componentwise_pair_sums(self):
        eng = make_engine()
        cid = eng.create_circuit("c")
        eng.add_input(cid, "x", 1)
        eng.add_input(cid, "y", 2)
        eng.add(cid, "s", "x", "y")
        for party in eng.parties:
            px = party.pair(cid, "x")
            py = party.pair(cid, "y")
            ps = party.pair(cid, "s")
            self.assertEqual(ps, ((px[0] + py[0]) % P, (px[1] + py[1]) % P))


class TestMultiplicationGate(unittest.TestCase):
    def test_exhaustive_value_table_small_fields(self):
        # Every (x, y) pair over several small primes through the full
        # prepare+deliver+reconstruct path.
        for p in (2, 3, 5, 7, 11):
            eng = RSSCalculator(p=p, seed=99 + p)
            cid = eng.create_circuit("table")
            for x in range(p):
                for y in range(p):
                    wx = f"x_{x}_{y}"
                    wy = f"y_{x}_{y}"
                    g = f"mul_{x}_{y}"
                    eng.add_input(cid, wx, x)
                    eng.add_input(cid, wy, y)
                    eng.mul(cid, g, wx, wy)
                    self.assertTrue(eng.all_outputs_ready(cid, g))
                    got = eng.accept(cid, g)
                    self.assertEqual(got, (x * y) % p, (p, x, y, got))

    def test_three_terms_cover_all_nine_products(self):
        # Direct invariant of the specified local decomposition:
        # sum_i T_i == x*y for arbitrary adjacent pairs.
        for seed in range(6):
            p = 7
            eng = make_engine(p=p, seed=seed)
            cid = eng.create_circuit("c")
            rng = random.Random(seed * 77 + 1)
            tx = split_secret(eng.field, rng.randrange(p), rng)
            ty = split_secret(eng.field, rng.randrange(p), rng)
            for node in range(3):
                eng.parties[node].store_input_pair(cid, "X", tx.node_pair(node))
                eng.parties[node].store_input_pair(cid, "Y", ty.node_pair(node))
            total_t = sum(
                eng.parties[i].multiplication_terms(cid, "X", "Y")
                for i in range(3)
            ) % p
            self.assertEqual(total_t, (sum(tx.as_tuple()) * sum(ty.as_tuple())) % p)

    def test_mask_formula_and_message_direction_scripted(self):
        # Input splits consume 4 RNG draws (two per input); masks consume 3.
        rng = ScriptedRNG([0, 0, 1, 1, 5, 6, 2])
        eng = RSSCalculator(p=P, rng=rng)
        cid = eng.create_circuit("c")
        eng.add_input(cid, "x", 3)   # s0=0,s1=0 -> c=3
        eng.add_input(cid, "y", 4)   # s0=1,s1=1 -> c=2
        self.assertEqual(rng.calls, 4)

        run = eng.prepare_mul(cid, "g", "x", "y")
        self.assertEqual(rng.calls, 7)
        self.assertEqual(run.masks, (5, 6, 2))  # r0, r1, r2 fresh draws

        # Verify z_i = T_i + r_i - r_{i-1} with the exact shared-mask roles.
        for i, party in enumerate(eng.parties):
            t = party.multiplication_terms(cid, "x", "y")
            r_next = run.masks[i]
            r_prev = run.masks[(i - 1) % 3]
            expected_z = (t + r_next - r_prev) % P
            self.assertEqual(party.own_share(cid, "g"), expected_z)
            usage = party.mask_usage[-1]
            self.assertEqual(usage["r_next"], r_next)
            self.assertEqual(usage["r_prev"], r_prev)

        # Envelopes: node i sends z_i to the previous node i-1.
        for i, env in enumerate(run.envelopes):
            self.assertEqual(env.sender, i)
            self.assertEqual(env.recipient, (i - 1) % 3)
            self.assertEqual(env.value, eng.parties[i].own_share(cid, "g"))
            self.assertEqual(env.message_id, f"{cid}|g|r0|s{i}")

        eng.deliver_gate(cid, "g")
        self.assertTrue(eng.all_outputs_ready(cid, "g"))
        shares = eng.output_shares(cid, "g")
        self.assertEqual(sum(shares) % P, (3 * 4) % P)
        self.assertEqual(eng.accept(cid, "g"), 12 % P)

        # Each party's completed pair is (z_i, z_{i+1}).
        for i, party in enumerate(eng.parties):
            pair = party.pair(cid, "g")
            self.assertEqual(pair[0], shares[i])
            self.assertEqual(pair[1], shares[(i + 1) % 3])

    def test_full_expression_random_circuits(self):
        for trial in range(20):
            p = 13
            eng = RSSCalculator(p=p, seed=1000 + trial)
            cid = eng.create_circuit(f"c{trial}")
            rng = random.Random(500 + trial)
            x, y, z = (rng.randrange(p) for _ in range(3))
            eng.add_input(cid, "x", x)
            eng.add_input(cid, "y", y)
            eng.add_input(cid, "z", z)
            xy = eng.mul(cid, "mul_xy", "x", "y")
            xz = eng.mul(cid, "mul_xz", "x", "z")
            sx = eng.add(cid, "add_x_y", "x", "y")
            sy = eng.add(cid, "add_xy_xz", xy, xz)
            # expr = (x + y) * (x*y + x*z)
            expr = eng.mul(cid, "expr", sx, sy)
            expected = ((x + y) * ((x * y + x * z) % p)) % p
            self.assertEqual(eng.accept(cid, expr), expected)

    def test_input_own_shares_reconstruct_secret(self):
        eng = make_engine(p=11)
        cid = eng.create_circuit("c")
        for v in range(11):
            w = eng.add_input(cid, f"w{v}", v)
            shares = eng.output_shares(cid, w)
            self.assertEqual(sum(shares) % 11, v)


class TestDeliveryAndRedelivery(unittest.TestCase):
    def test_repeated_gate_delivery_is_idempotent(self):
        eng = make_engine()
        cid = eng.create_circuit("c")
        eng.add_input(cid, "x", 5)
        eng.add_input(cid, "y", 6)
        run = eng.prepare_mul(cid, "g", "x", "y")

        # First delivery: all three envelopes applied once.
        attempts = eng.deliver_gate(cid, "g")
        self.assertEqual(attempts, 3)
        self.assertEqual(sum(p.applied_count for p in eng.parties), 3)
        self.assertEqual(sum(p.duplicate_count for p in eng.parties), 0)
        self.assertEqual(eng.accept(cid, "g"), 30 % P)

        # Repeat the whole gate delivery three more rounds (9 hand-offs).
        for _ in range(3):
            eng.redeliver_gate(cid, "g", times=1)
        self.assertEqual(sum(p.duplicate_count for p in eng.parties), 9)
        # State and reconstructed total unchanged.
        self.assertEqual(eng.accept(cid, "g"), 30 % P)
        self.assertTrue(eng.all_outputs_ready(cid, "g"))

        # Delivering with repeats=N on a fresh run counts duplicates exactly.
        eng2 = make_engine()
        c2 = eng2.create_circuit("c")
        eng2.add_input(c2, "x", 2)
        eng2.add_input(c2, "y", 3)
        eng2.prepare_mul(c2, "g", "x", "y")
        eng2.deliver_gate(c2, "g", repeats=4)  # 1 apply + 3 dups per envelope
        self.assertEqual(sum(p.duplicate_count for p in eng2.parties), 9)
        self.assertEqual(eng2.accept(c2, "g"), 6)

    def test_mailbox_queue_drain_then_gate_redelivery(self):
        eng = make_engine()
        cid = eng.create_circuit("c")
        eng.add_input(cid, "x", 4)
        eng.add_input(cid, "y", 5)
        eng.prepare_mul(cid, "g", "x", "y")
        self.assertEqual(len(eng.mailbox.pending()), 3)
        drained = eng.deliver_pending()
        self.assertEqual(drained, 3)
        self.assertTrue(eng.all_outputs_ready(cid, "g"))
        self.assertEqual(eng.accept(cid, "g"), 20 % P)
        # Gate-keyed redelivery goes through the same idempotent receivers.
        eng.redeliver_gate(cid, "g", times=2)
        self.assertEqual(sum(p.duplicate_count for p in eng.parties), 6)
        self.assertEqual(eng.accept(cid, "g"), 20 % P)

    def test_party_rejects_misaddressed_envelope(self):
        eng = make_engine()
        party0 = eng.parties[0]
        # P0's inbound result share must come from the next node P1
        # (P1 sends z_1 to its previous node P0).
        bad_sender = Envelope(
            message_id="bad-sender",
            circuit_id="c",
            gate_id="g",
            round=0,
            sender=2,  # wrong sender for P0 (expected 1)
            recipient=0,
            wire_id="g",
            value=1,
        )
        with self.assertRaises(ProtocolError):
            party0.receive(bad_sender)

        bad_recipient = Envelope(
            message_id="bad-recipient",
            circuit_id="c",
            gate_id="g",
            round=0,
            sender=1,
            recipient=1,  # addressed to P1, not P0
            wire_id="g",
            value=1,
        )
        with self.assertRaises(ProtocolError):
            party0.receive(bad_recipient)

    def test_duplicate_prepare_and_unknown_wires_rejected(self):
        eng = make_engine()
        cid = eng.create_circuit("c")
        eng.add_input(cid, "x", 1)
        eng.add_input(cid, "y", 2)
        eng.prepare_mul(cid, "g", "x", "y")
        with self.assertRaises(ProtocolError):
            eng.prepare_mul(cid, "g", "x", "y")
        with self.assertRaises(ProtocolError):
            eng.create_circuit("c")
        with self.assertRaises(ProtocolError):
            eng.add_input(cid, "x", 3)  # wire name reused
        with self.assertRaises(ProtocolError):
            eng.mul(cid, "g2", "x", "missing")
        with self.assertRaises(ProtocolError):
            eng.accept("no-such-circuit", "x")


class TestMaskIndependence(unittest.TestCase):
    def test_masks_fresh_per_gate_and_round_scripted(self):
        p = 101
        rng = ScriptedRNG([10, 20, 30, 40, 50, 60])
        eng = RSSCalculator(p=p, rng=rng)
        cid = eng.create_circuit("c")
        eng.add_constant(cid, "c0", 3)
        eng.add_constant(cid, "c1", 4)

        r0 = eng.prepare_mul(cid, "g", "c0", "c1", round=0, output_wire="o0")
        r1 = eng.prepare_mul(cid, "g", "c0", "c1", round=1, output_wire="o1")
        self.assertEqual(r0.masks, (10, 20, 30))
        self.assertEqual(r1.masks, (40, 50, 60))
        self.assertEqual(rng.calls, 6)
        self.assertEqual([e.message_id for e in r0.envelopes][0], "c|g|r0|s0")
        self.assertEqual([e.message_id for e in r1.envelopes][0], "c|g|r1|s0")

        eng.deliver_gate(cid, "g", round=0)
        eng.deliver_gate(cid, "g", round=1)
        self.assertEqual(eng.accept(cid, "o0"), 12)
        self.assertEqual(eng.accept(cid, "o1"), 12)
        # Mask log records independent draws per gate run.
        self.assertEqual(len(eng.mask_log), 2)
        self.assertEqual(eng.mask_log[0]["round"], 0)
        self.assertEqual(eng.mask_log[1]["round"], 1)

    def test_mask_triples_distinct_across_many_gates(self):
        p = 101
        eng = RSSCalculator(p=p, seed=31337)
        cid = eng.create_circuit("c")
        eng.add_constant(cid, "a", 1)
        eng.add_constant(cid, "b", 1)
        for g in range(10):
            eng.mul(cid, f"g{g}", "a", "b")
        triples = [entry["masks"] for entry in eng.mask_log]
        self.assertEqual(len(triples), 10)
        self.assertEqual(len({t for t in triples}), 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
