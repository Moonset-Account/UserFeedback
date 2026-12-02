"""Tests for the redemption ledger: single-use, replay, concurrency, receipts."""

import hashlib
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from ringcred.core import RingSignature, keygen, receipt_id, sign
from ringcred.group import build_small_group
from ringcred.ledger import ClaimOutcome, CredentialService, Receipt, RedemptionLedger


def build_epoch(scope="membership", epoch=41, n=4, prefix=b"member"):
    g = build_small_group()
    keys = [keygen(g, prefix + b"%d" % i) for i in range(n)]
    ring = [pub for _, pub in keys]
    svc = CredentialService(g, scope, epoch, ring)
    return g, keys, ring, svc


class TestSingleUse(unittest.TestCase):
    def setUp(self):
        self.g, self.keys, self.ring, self.svc = build_epoch()

    def test_first_claim_issued_then_replay_returns_original(self):
        x, _ = self.keys[1]
        sig = self.svc.sign(b"claim", 1, x, b"n1")
        first = self.svc.redeem(b"claim", sig)
        self.assertTrue(first.accepted)
        self.assertEqual(first.status, "issued")
        second = self.svc.redeem(b"claim", sig)
        self.assertTrue(second.accepted)
        self.assertEqual(second.status, "replayed")
        self.assertEqual(second.receipt, first.receipt)
        self.assertEqual(self.svc.ledger.used_image_count(), 1)

    def test_different_request_same_image_rejected(self):
        # Same signer, same epoch => same image, but a different message =>
        # a different request digest.  That must not create a second claim.
        x, _ = self.keys[1]
        sig_a = self.svc.sign(b"first", 1, x, b"na")
        sig_b = self.svc.sign(b"second", 1, x, b"nb")
        self.assertEqual(sig_a.image, sig_b.image)
        first = self.svc.redeem(b"first", sig_a)
        self.assertEqual(first.status, "issued")
        second = self.svc.redeem(b"second", sig_b)
        self.assertFalse(second.accepted)
        self.assertEqual(second.status, "rejected")
        self.assertIn("already redeemed", second.reason)
        self.assertEqual(self.svc.ledger.used_image_count(), 1)

    def test_all_members_claim_once_each(self):
        receipts = []
        for i in range(len(self.ring)):
            x, _ = self.keys[i]
            sig = self.svc.sign(b"claim-%d" % i, i, x, b"n-%d" % i)
            outcome = self.svc.redeem(b"claim-%d" % i, sig)
            self.assertTrue(outcome.accepted, outcome.reason)
            self.assertEqual(outcome.status, "issued")
            receipts.append(outcome.receipt.receipt_id)
        self.assertEqual(len(set(receipts)), len(self.ring))
        self.assertEqual(self.svc.ledger.used_image_count(), len(self.ring))

    def test_invalid_signature_never_reaches_the_ledger(self):
        x, _ = self.keys[0]
        sig = self.svc.sign(b"claim", 0, x, b"n")
        tampered = RingSignature(sig.image, sig.challenge0,
                                 sig.responses[:-1] + ((sig.responses[-1] + 1) % self.g.q,))
        outcome = self.svc.redeem(b"claim", tampered)
        self.assertFalse(outcome.accepted)
        self.assertEqual(outcome.status, "rejected")
        self.assertIsNone(outcome.receipt)
        self.assertEqual(self.svc.ledger.used_image_count(), 0)
        self.assertTrue(self.svc.ledger.audit_events())

    def test_wrong_message_does_not_burn_the_image(self):
        x, _ = self.keys[0]
        sig = self.svc.sign(b"claim", 0, x, b"n")
        self.assertFalse(self.svc.redeem(b"wrong", sig).accepted)
        # The correctly-bound request still succeeds afterwards.
        good = self.svc.redeem(b"claim", sig)
        self.assertTrue(good.accepted)
        self.assertEqual(good.status, "issued")

    def test_non_signature_rejected(self):
        for bad in (None, "sig", 42):
            outcome = self.svc.redeem(b"claim", bad)
            self.assertFalse(outcome.accepted)
            self.assertIsNone(outcome.receipt)


class TestEpochAndScopeSeparation(unittest.TestCase):
    def test_image_is_not_reusable_in_another_epoch(self):
        g, keys, ring, svc = build_epoch(epoch=41)
        x, _ = keys[0]
        sig = svc.sign(b"claim", 0, x, b"n")
        self.assertTrue(svc.redeem(b"claim", sig).accepted)

        next_svc = CredentialService(g, "membership", 42, ring)
        # The epoch-41 signature replayed into epoch 42 must fail verification.
        outcome = next_svc.redeem(b"claim", sig)
        self.assertFalse(outcome.accepted)
        self.assertIn("verification", outcome.reason)
        self.assertEqual(next_svc.ledger.used_image_count(), 0)

    def test_epoch_42_image_has_a_different_value(self):
        g, keys, ring, svc = build_epoch(epoch=41)
        x, _ = keys[0]
        sig41 = svc.sign(b"claim", 0, x, b"n")
        svc42 = CredentialService(g, "membership", 42, ring)
        sig42 = svc42.sign(b"claim", 0, x, b"n")
        self.assertNotEqual(sig41.image, sig42.image)

    def test_scope_separation(self):
        g, keys, ring, svc = build_epoch(scope="membership")
        other = CredentialService(g, "payments", 41, ring)
        x, _ = keys[0]
        sig = svc.sign(b"claim", 0, x, b"n")
        self.assertFalse(other.redeem(b"claim", sig).accepted)

    def test_receipts_differ_across_epochs_for_the_same_member(self):
        g, keys, ring, svc = build_epoch(epoch=41)
        x, _ = keys[0]
        sig41 = svc.sign(b"claim", 0, x, b"n")
        self.assertTrue(svc.redeem(b"claim", sig41).accepted)
        svc42 = CredentialService(g, "membership", 42, ring)
        sig42 = svc42.sign(b"claim", 0, x, b"n")
        out42 = svc42.redeem(b"claim", sig42)
        self.assertTrue(out42.accepted)
        r41 = svc.ledger.audit_events()[0]["receipt_id"]
        self.assertNotEqual(r41, out42.receipt.receipt_id)


class TestParallelClaims(unittest.TestCase):
    def test_two_parallel_requests_same_image_one_new_claim(self):
        g, keys, ring, svc = build_epoch()
        x, _ = keys[2]
        # Two independently produced, byte-identical requests (same nonce seed).
        sig_a = svc.sign(b"claim", 2, x, b"parallel-nonce")
        sig_b = svc.sign(b"claim", 2, x, b"parallel-nonce")
        self.assertEqual(sig_a, sig_b)
        results = []

        barrier = threading.Barrier(2)

        def attempt():
            barrier.wait()
            results.append(svc.redeem(b"claim", sig_a))

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(results), 2)
        issued = [r for r in results if r.status == "issued"]
        replayed = [r for r in results if r.status == "replayed"]
        self.assertEqual(len(issued), 1, results)
        self.assertEqual(len(replayed), 1, results)
        self.assertEqual(issued[0].receipt.receipt_id,
                         replayed[0].receipt.receipt_id)
        self.assertEqual(svc.ledger.used_image_count(), 1)

    def test_many_parallel_distinct_requests_one_image_one_claim(self):
        # Eight differently-nonced requests share one epoch image.  Exactly
        # one may be issued; the rest must be rejected as re-use.
        g, keys, ring, svc = build_epoch()
        x, _ = keys[1]
        sigs = [svc.sign(b"claim-%d" % i, 1, x, b"n-%d" % i) for i in range(8)]
        self.assertEqual(len({s.image for s in sigs}), 1)

        barrier = threading.Barrier(len(sigs))
        results = []

        def attempt(sig, msg):
            barrier.wait()
            results.append(svc.redeem(msg, sig))

        with ThreadPoolExecutor(max_workers=len(sigs)) as pool:
            futures = [pool.submit(attempt, s, b"claim-%d" % i)
                       for i, s in enumerate(sigs)]
            for f in futures:
                f.result(timeout=60)

        self.assertEqual(len(results), len(sigs))
        issued = [r for r in results if r.status == "issued"]
        rejected = [r for r in results if r.status == "rejected"]
        self.assertEqual(len(issued), 1, results)
        self.assertEqual(len(rejected), len(sigs) - 1, results)
        self.assertEqual(svc.ledger.used_image_count(), 1)

    def test_parallel_distinct_members_all_succeed(self):
        g, keys, ring, svc = build_epoch(n=6)
        sigs = [(b"claim-%d" % i, svc.sign(b"claim-%d" % i, i, keys[i][0], b"n-%d" % i))
                for i in range(len(ring))]
        barrier = threading.Barrier(len(sigs))
        results = []

        def attempt(msg, sig):
            barrier.wait()
            results.append(svc.redeem(msg, sig))

        with ThreadPoolExecutor(max_workers=len(sigs)) as pool:
            futures = [pool.submit(attempt, m, s) for m, s in sigs]
            for f in futures:
                f.result(timeout=60)

        self.assertEqual(len(results), len(sigs))
        self.assertEqual(svc.ledger.used_image_count(), len(sigs))
        self.assertTrue(all(r.accepted for r in results), results)
        self.assertEqual(len({r.receipt.receipt_id for r in results}), len(sigs))


class TestReceiptOpacity(unittest.TestCase):
    def setUp(self):
        self.g, self.keys, self.ring, self.svc = build_epoch()

    def test_receipt_is_only_an_opaque_business_id(self):
        x, _ = self.keys[3]
        outcome = self.svc.redeem(b"claim", self.svc.sign(b"claim", 3, x, b"n"))
        self.assertTrue(outcome.accepted)
        receipt = outcome.receipt
        self.assertIsInstance(receipt, Receipt)
        # The only exposed field is the request-scoped business id.
        self.assertEqual(set(receipt.__dataclass_fields__), {"receipt_id"})
        self.assertEqual(set(vars(receipt)), {"receipt_id"})
        self.assertIsInstance(receipt.receipt_id, str)
        # It is a fixed-width digest hex string (64 chars).
        self.assertEqual(len(receipt.receipt_id), 64)
        int(receipt.receipt_id, 16)  # valid hex
        # It must not leak the member index, the image, the ring, or the scope.
        rid = receipt.receipt_id
        image = self.svc.sign(b"claim", 3, x, b"n").image
        # It is a hash-derived hex digest, never a plain serialisation of the
        # member position, the image, the epoch, the scope, or a ring key.
        forbidden = [
            b"3", b"member3", b"membership", b"41",
            str(image).encode(), image.to_bytes(4, "big"),
        ]
        forbidden += [pub.to_bytes(4, "big") for pub in self.ring]
        for candidate in forbidden:
            self.assertNotEqual(rid, hashlib.sha256(candidate).hexdigest(),
                                candidate)
            self.assertNotEqual(rid, candidate.decode("latin-1"))
        self.assertNotEqual(
            rid,
            hashlib.sha256(b"member3" + image.to_bytes(4, "big")).hexdigest())

    def test_receipt_carries_no_cross_epoch_reusable_identifier(self):
        g = self.g
        # Same member, two epochs -> different receipts; neither equals the
        # other and neither is derived from the public key alone.
        x, pub = self.keys[0]
        r_epoch41 = receipt_id(g, "membership", 41, self.svc.sign(b"c", 0, x, b"n").image)
        self.assertEqual(r_epoch41, self.svc.redeem(b"c", self.svc.sign(b"c", 0, x, b"n")).receipt.receipt_id)
        r_epoch42 = receipt_id(g, "membership", 42, self.svc.sign(b"c", 0, x, b"n").image)
        self.assertNotEqual(r_epoch41, r_epoch42)
        self.assertNotEqual(r_epoch41, receipt_id(g, "other", 41, self.svc.sign(b"c", 0, x, b"n").image))
        self.assertNotEqual(r_epoch41, hashlib.sha256(pub.to_bytes(4, "big")).hexdigest())

    def test_receipt_not_leaked_in_audit_events(self):
        x, _ = self.keys[1]
        self.svc.redeem(b"claim", self.svc.sign(b"claim", 1, x, b"n"))
        for event in self.svc.ledger.audit_events():
            self.assertNotIn("image", event)
            self.assertNotIn("member", event)
            self.assertNotIn("position", event)


class TestLedgerApi(unittest.TestCase):
    def test_ledger_can_be_used_directly(self):
        g = build_small_group()
        keys = [keygen(g, b"k%d" % i) for i in range(3)]
        ring = [p for _, p in keys]
        ledger = RedemptionLedger(g, "scope", 5, ring)
        x, _ = keys[1]
        sig = sign(g, ring, "scope", 5, b"m", 1, x, b"n")
        outcome = ledger.redeem(b"m", sig)
        self.assertIsInstance(outcome, ClaimOutcome)
        self.assertTrue(outcome.accepted)
        self.assertTrue(ledger.is_image_used(sig.image))
        self.assertFalse(ledger.is_image_used(sig.image + 1))

    def test_ledger_rejects_invalid_construction(self):
        g = build_small_group()
        with self.assertRaises(Exception):
            RedemptionLedger(g, "", 5, [pow(g.g, 2, g.p)])
        with self.assertRaises(Exception):
            RedemptionLedger(g, "s", 5, [])


if __name__ == "__main__":
    unittest.main()
