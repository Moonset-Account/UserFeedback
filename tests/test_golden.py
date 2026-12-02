"""End-to-end replay vector and demo call sequence.

These tests pin exact numeric outputs of the fixture protocol, so a
regression in hashing, encoding, or loop order is caught even if sign/verify
still agree with each other.
"""

import unittest

from ringcred.core import keygen, verify
from ringcred.group import build_small_group
from ringcred.ledger import CredentialService

# Fixture group: p=23747, q=383, g=11364, element_size=4.
# Keypairs derived by keygen(g, b"member-<i>").
DEMO_SECRETS = (105, 68, 365, 220)
DEMO_PUBKEYS = (19467, 3274, 7288, 21988)
DEMO_SAMPLES = (18924, 13773, 10355, 4591)


class TestGoldenVector(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys = [keygen(self.g, b"member-%d" % i) for i in range(4)]
        self.ring = DEMO_PUBKEYS
        self.svc = CredentialService(self.g, "membership", 41, self.ring)

    def test_keygen_matches_pinned_secrets(self):
        for (x, pub), want_x, want_pub in zip(self.keys, DEMO_SECRETS,
                                              DEMO_PUBKEYS):
            self.assertEqual(x, want_x)
            self.assertEqual(pub, want_pub)
            self.assertTrue(self.g.is_member(pub))

    def test_public_samples_are_pinned(self):
        self.assertEqual(self.svc.samples(), DEMO_SAMPLES)
        self.assertEqual(tuple(self.ring), DEMO_PUBKEYS)

    def test_signature_vector(self):
        sig = self.svc.sign(b"golden-claim", 2, DEMO_SECRETS[2], b"golden-nonce")
        self.assertEqual(sig.image, 7206)
        self.assertEqual(sig.challenge0, 159)
        self.assertEqual(sig.responses, (201, 106, 107, 73))
        ver = verify(self.g, self.ring, "membership", 41, b"golden-claim", sig)
        self.assertTrue(ver.ok, ver.reason)
        self.assertEqual(ver.image, 7206)

    def test_receipt_vector(self):
        sig = self.svc.sign(b"golden-claim", 2, DEMO_SECRETS[2], b"golden-nonce")
        outcome = self.svc.redeem(b"golden-claim", sig)
        self.assertTrue(outcome.accepted)
        self.assertEqual(
            outcome.receipt.receipt_id,
            "a78b261602501b1d32aee3af10b50068f6547d9c1ec2dc0d7e765092a55316e0",
        )
        replay = self.svc.redeem(b"golden-claim", sig)
        self.assertEqual(replay.status, "replayed")
        self.assertEqual(replay.receipt.receipt_id, outcome.receipt.receipt_id)


class TestCallSequenceIsReplayable(unittest.TestCase):
    def test_full_demo_call_sequence(self):
        g = build_small_group()
        keys = [keygen(g, b"member-%d" % i) for i in range(4)]
        ring = [pub for _, pub in keys]
        svc = CredentialService(g, "membership", 41, ring)

        issued = []
        for i in range(4):
            message = b"demo-claim-%d" % i
            sig = svc.sign(message, i, keys[i][0], b"demo-nonce-%d" % i)
            outcome = svc.redeem(message, sig)
            self.assertTrue(outcome.accepted)
            issued.append(outcome.receipt.receipt_id)

        self.assertEqual(len(set(issued)), 4)
        self.assertEqual(svc.ledger.used_image_count(), 4)

        # Re-running the same sequence returns the same receipts, nothing new.
        for i in range(4):
            message = b"demo-claim-%d" % i
            sig = svc.sign(message, i, keys[i][0], b"demo-nonce-%d" % i)
            outcome = svc.redeem(message, sig)
            self.assertEqual(outcome.status, "replayed")
            self.assertEqual(outcome.receipt.receipt_id, issued[i])
        self.assertEqual(svc.ledger.used_image_count(), 4)


if __name__ == "__main__":
    unittest.main()
