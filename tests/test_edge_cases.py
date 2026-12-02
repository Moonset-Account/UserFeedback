"""Interleaved / edge-of-range cases.

The fixture group is small enough that challenge values legitimately hit
``0``.  When ``c_j == 0`` the term ``P_j^{c_j}`` (or ``I^{c_j}``) is the
identity, so ``L_j = g^{s_j}``.  These cases must verify exactly like any
other, and the image/one-claim rules must be unchanged.
"""

import unittest

from ringcred.core import (
    RingSignature,
    challenge,
    keygen,
    message_digest,
    ring_samples,
    sign,
    verify,
)
from ringcred.group import build_small_group
from ringcred.ledger import CredentialService

# Vectors produced by scanning messages until a loop challenge equals 0.
# Each tuple is (signer_index, message, challenge0, responses, image,
# index_of_zero_challenge_in_the_loop).
ZERO_CHALLENGE_VECTORS = (
    (1, b"scan-1-193", 188, (60, 17, 17, 184), 6561, 3),
    (2, b"scan-2-302", 121, (347, 149, 268, 194), 7206, 1),
    (3, b"scan-3-243", 84, (198, 70, 2, 107), 17750, 2),
)


class TestZeroChallenge(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys = [keygen(self.g, b"member-%d" % i) for i in range(4)]
        self.ring = [pub for _, pub in self.keys]
        self.svc = CredentialService(self.g, "membership", 41, self.ring)

    def test_pinned_vectors_reproduce_and_have_a_zero_challenge(self):
        for idx, msg, c0, resp, image, zero_at in ZERO_CHALLENGE_VECTORS:
            sig = self._sign_vector(idx, msg)
            self.assertEqual(sig.challenge0, c0)
            self.assertEqual(sig.responses, resp)
            self.assertEqual(sig.image, image)
            # Independently recompute the loop and confirm the zero.
            cs = self._loop_challenges(msg, sig)
            self.assertEqual(cs[zero_at], 0, cs)

    def _sign_vector(self, idx, msg):
        # Nonce seed used during the scan: b"n-<index>-<scan counter>".
        counter = msg.split(b"-")[-1]
        return self.svc.sign(msg, idx, self.keys[idx][0],
                             b"n-%d-%s" % (idx, counter))

    def _loop_challenges(self, msg, sig):
        g = self.g
        md = message_digest(msg)
        samples = ring_samples(g, self.ring, "membership", 41)
        c = sig.challenge0
        out = []
        for j in range(len(self.ring)):
            link = g.mul(pow(g.g, sig.responses[j], g.p), g.exp(self.ring[j], c))
            term = g.mul(pow(samples[j], sig.responses[j], g.p), g.exp(sig.image, c))
            out.append(c)
            c = challenge(g, "membership", 41, self.ring, md, link, term)
        return out

    def test_zero_challenge_signature_verifies(self):
        for idx, msg, c0, resp, image, _zero in ZERO_CHALLENGE_VECTORS:
            sig = RingSignature(image, c0, resp)
            result = verify(self.g, self.ring, "membership", 41, msg, sig)
            self.assertTrue(result.ok, (msg, result.reason))
            self.assertEqual(result.image, image)

    def test_zero_challenge_signature_claims_once(self):
        idx, msg, c0, resp, image, _zero = ZERO_CHALLENGE_VECTORS[0]
        sig = RingSignature(image, c0, resp)
        first = self.svc.redeem(msg, sig)
        self.assertEqual(first.status, "issued")
        second = self.svc.redeem(msg, sig)
        self.assertEqual(second.status, "replayed")
        self.assertEqual(first.receipt, second.receipt)

        # Same image, another message/nonce => rejected, still one claim.
        x = self.keys[idx][0]
        other = self.svc.sign(b"another-message", idx, x, b"another-nonce")
        self.assertEqual(other.image, image)
        third = self.svc.redeem(b"another-message", other)
        self.assertEqual(third.status, "rejected")
        self.assertEqual(self.svc.ledger.used_image_count(), 1)

    def test_zero_challenge_tamper_still_rejected(self):
        idx, msg, c0, resp, image, _zero = ZERO_CHALLENGE_VECTORS[1]
        for bad_resp in (
            tuple((r + 1) % self.g.q for r in resp),
            (0,) * len(resp),
        ):
            bad = RingSignature(image, c0, bad_resp)
            self.assertFalse(
                verify(self.g, self.ring, "membership", 41, msg, bad).ok)


class TestLoopOrderEdges(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys = [keygen(self.g, b"member-%d" % i) for i in range(4)]
        self.ring = [pub for _, pub in self.keys]

    def test_two_member_ring(self):
        ring = self.ring[:2]
        keys = self.keys[:2]
        for i in range(2):
            svc = CredentialService(self.g, "membership", 3, ring)
            sig = svc.sign(b"m-%d" % i, i, keys[i][0], b"n-%d" % i)
            self.assertTrue(
                verify(self.g, ring, "membership", 3, b"m-%d" % i, sig).ok)
            self.assertEqual(svc.redeem(b"m-%d" % i, sig).status, "issued")

    def test_signer_at_last_position(self):
        svc = CredentialService(self.g, "membership", 3, self.ring)
        sig = svc.sign(b"last", 3, self.keys[3][0], b"nl")
        self.assertTrue(verify(self.g, self.ring, "membership", 3, b"last", sig).ok)

    def test_longer_ring(self):
        keys = [keygen(self.g, b"long-%d" % i) for i in range(7)]
        ring = [pub for _, pub in keys]
        svc = CredentialService(self.g, "membership", 5, ring)
        for i in (0, 3, 6):
            sig = svc.sign(b"long-%d" % i, i, keys[i][0], b"nl-%d" % i)
            self.assertTrue(verify(self.g, ring, "membership", 5,
                                   b"long-%d" % i, sig).ok)
            self.assertEqual(svc.redeem(b"long-%d" % i, sig).status, "issued")

    def test_alternate_group_full_cycle(self):
        from ringcred.group import build_alternate_group

        g = build_alternate_group()
        keys = [keygen(g, b"alt-%d" % i) for i in range(3)]
        ring = [pub for _, pub in keys]
        svc = CredentialService(g, "membership", 11, ring)
        for i in range(3):
            sig = svc.sign(b"alt-%d" % i, i, keys[i][0], b"na-%d" % i)
            self.assertTrue(verify(g, ring, "membership", 11,
                                   b"alt-%d" % i, sig).ok)
            self.assertEqual(svc.redeem(b"alt-%d" % i, sig).status, "issued")

    def test_alternate_group_cannot_verify_primary_signature(self):
        from ringcred.group import build_alternate_group

        alt = build_alternate_group()
        # A primary-group signature cannot be checked against another group.
        sig = sign(self.g, self.ring, "membership", 3, b"m", 0,
                   self.keys[0][0], b"n")
        result = verify(alt, self.ring, "membership", 3, b"m", sig)
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()
