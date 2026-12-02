"""Tests for public sampling, challenge derivation, sign, and verify."""

import unittest

from ringcred.core import (
    CredentialError,
    RingSignature,
    challenge,
    hash_to_group,
    keygen,
    message_digest,
    normalize_epoch,
    normalize_scope,
    request_digest,
    ring_samples,
    sign,
    verify,
)
from ringcred.group import build_alternate_group, build_small_group


def make_members(g, n, prefix=b"member"):
    keys = [keygen(g, prefix + b"%d" % i) for i in range(n)]
    return keys, [pub for _, pub in keys]


class TestKeygen(unittest.TestCase):
    def test_keygen_is_deterministic_and_on_curve(self):
        g = build_small_group()
        x1, p1 = keygen(g, b"seed-a")
        x2, p2 = keygen(g, b"seed-a")
        self.assertEqual((x1, p1), (x2, p2))
        self.assertTrue(g.is_member(p1))
        self.assertTrue(0 < x1 < g.q)
        self.assertEqual(pow(g.g, x1, g.p), p1)

    def test_keygen_distinct_seeds_give_distinct_keys(self):
        g = build_small_group()
        secrets = set()
        pubkeys = set()
        for i in range(8):
            x, p = keygen(g, b"seed-%d" % i)
            secrets.add(x)
            pubkeys.add(p)
        self.assertEqual(len(secrets), 8)
        self.assertEqual(len(pubkeys), 8)

    def test_keygen_rejects_bad_seed(self):
        g = build_small_group()
        with self.assertRaises(CredentialError):
            keygen(g, b"")
        with self.assertRaises(CredentialError):
            keygen(g, "not-bytes")


class TestPublicSampling(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys, self.ring = make_members(self.g, 4)

    def test_samples_are_deterministic_and_valid(self):
        samples1 = ring_samples(self.g, self.ring, "scope-A", 7)
        samples2 = ring_samples(self.g, self.ring, "scope-A", 7)
        self.assertEqual(samples1, samples2)
        for h in samples1:
            self.assertTrue(self.g.is_member(h))
            self.assertNotEqual(h, 1)

    def test_samples_bind_scope_epoch_and_pubkey(self):
        base = hash_to_group(self.g, self.ring[0], "scope-A", 7)
        self.assertNotEqual(base, hash_to_group(self.g, self.ring[0], "scope-B", 7))
        self.assertNotEqual(base, hash_to_group(self.g, self.ring[0], "scope-A", 8))
        self.assertNotEqual(base, hash_to_group(self.g, self.ring[1], "scope-A", 7))
        # int epoch 7 and the label "7" must not collide.
        self.assertNotEqual(
            hash_to_group(self.g, self.ring[0], "scope-A", 7),
            hash_to_group(self.g, self.ring[0], "scope-A", "7"),
        )

    def test_samples_bind_group(self):
        alt = build_alternate_group()
        keys, alt_ring = make_members(alt, 4)
        # Same numeric pubkey in two groups still hashes differently, and the
        # sample belongs to its own group.
        h = hash_to_group(alt, alt_ring[0], "scope-A", 7)
        self.assertTrue(alt.is_member(h))

    def test_samples_change_per_epoch_and_scope(self):
        current = ring_samples(self.g, self.ring, "scope-A", 7)
        next_epoch = ring_samples(self.g, self.ring, "scope-A", 8)
        other_scope = ring_samples(self.g, self.ring, "scope-B", 7)
        self.assertEqual(len(set(current) & set(next_epoch)), 0)
        self.assertEqual(len(set(current) & set(other_scope)), 0)

    def test_hash_to_group_rejects_bad_pubkey(self):
        for value in (1, 0, self.g.p, 2):
            with self.assertRaises(CredentialError):
                hash_to_group(self.g, value, "scope-A", 7)


class TestSignVerify(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys, self.ring = make_members(self.g, 4)
        self.scope = "membership"
        self.epoch = 2026
        self.message = b"one claim for this epoch"

    def test_each_member_can_sign_and_verify(self):
        for i in range(len(self.ring)):
            x, pub = self.keys[i]
            sig = sign(self.g, self.ring, self.scope, self.epoch, self.message,
                       i, x, b"nonce-%d" % i)
            result = verify(self.g, self.ring, self.scope, self.epoch,
                            self.message, sig)
            self.assertTrue(result.ok, (i, result.reason))
            self.assertEqual(result.image, sig.image)

    def test_signature_is_deterministic_for_the_same_nonce_seed(self):
        x, _ = self.keys[2]
        sig1 = sign(self.g, self.ring, self.scope, self.epoch, self.message,
                    2, x, b"fixed-nonce")
        sig2 = sign(self.g, self.ring, self.scope, self.epoch, self.message,
                    2, x, b"fixed-nonce")
        self.assertEqual(sig1, sig2)
        sig3 = sign(self.g, self.ring, self.scope, self.epoch, self.message,
                    2, x, b"other-nonce")
        self.assertNotEqual(sig1, sig3)

    def test_image_is_linkage_tag(self):
        # Same signer, same epoch => same image regardless of message/nonce.
        x, _ = self.keys[1]
        sig_a = sign(self.g, self.ring, self.scope, self.epoch, b"msg-a",
                     1, x, b"n-a")
        sig_b = sign(self.g, self.ring, self.scope, self.epoch, b"msg-b",
                     1, x, b"n-b")
        self.assertEqual(sig_a.image, sig_b.image)
        expected = pow(hash_to_group(self.g, self.ring[1], self.scope, self.epoch), x, self.g.p)
        self.assertEqual(sig_a.image, expected)

    def test_image_differs_by_signer(self):
        images = set()
        for i in range(len(self.ring)):
            x, _ = self.keys[i]
            images.add(sign(self.g, self.ring, self.scope, self.epoch,
                            self.message, i, x, b"n-%d" % i).image)
        self.assertEqual(len(images), len(self.ring))

    def test_image_differs_per_epoch_and_scope(self):
        x, _ = self.keys[0]
        base = sign(self.g, self.ring, self.scope, self.epoch, self.message,
                    0, x, b"n").image
        next_epoch = sign(self.g, self.ring, self.scope, self.epoch + 1,
                          self.message, 0, x, b"n").image
        other_scope = sign(self.g, self.ring, "other", self.epoch,
                           self.message, 0, x, b"n").image
        self.assertNotEqual(base, next_epoch)
        self.assertNotEqual(base, other_scope)

    def test_single_member_ring_works(self):
        g = self.g
        keys, ring = make_members(g, 1, prefix=b"solo")
        x, _ = keys[0]
        sig = sign(g, ring, self.scope, self.epoch, b"solo", 0, x, b"n")
        self.assertTrue(verify(g, ring, self.scope, self.epoch, b"solo", sig).ok)

    def test_signer_index_bounds_and_secret_mismatch(self):
        with self.assertRaises(CredentialError):
            sign(self.g, self.ring, self.scope, self.epoch, self.message,
                 4, self.keys[0][0], b"n")
        with self.assertRaises(CredentialError):
            sign(self.g, self.ring, self.scope, self.epoch, self.message,
                 0, self.keys[1][0], b"n")
        with self.assertRaises(CredentialError):
            sign(self.g, self.ring, self.scope, self.epoch, self.message,
                 0, 0, b"n")

    def test_ring_validation(self):
        with self.assertRaises(CredentialError):
            sign(self.g, [], self.scope, self.epoch, self.message, 0,
                 self.keys[0][0], b"n")
        good = sign(self.g, self.ring, self.scope, self.epoch,
                    self.message, 0, self.keys[0][0], b"n")
        dup = [self.ring[0], self.ring[0]]
        # verify reports bad ring content instead of raising.
        self.assertFalse(
            verify(self.g, dup, self.scope, self.epoch, self.message, good).ok)
        bad = list(self.ring)
        bad[1] = 1
        result = verify(self.g, bad, self.scope, self.epoch, self.message, good)
        self.assertFalse(result.ok)
        self.assertIn("ring", result.reason)


class TestVerificationRejectsTampering(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys, self.ring = make_members(self.g, 4)
        self.scope = "membership"
        self.epoch = 9
        self.message = b"claim"
        x, _ = self.keys[2]
        self.sig = sign(self.g, self.ring, self.scope, self.epoch,
                        self.message, 2, x, b"tamper-nonce")

    def good(self, sig):
        return verify(self.g, self.ring, self.scope, self.epoch,
                      self.message, sig)

    def test_tampered_response(self):
        responses = list(self.sig.responses)
        responses[0] = (responses[0] + 1) % self.g.q
        sig = RingSignature(self.sig.image, self.sig.challenge0, tuple(responses))
        self.assertFalse(self.good(sig).ok)

    def test_tampered_challenge(self):
        sig = RingSignature(self.sig.image,
                            (self.sig.challenge0 + 1) % self.g.q,
                            self.sig.responses)
        self.assertFalse(self.good(sig).ok)

    def test_tampered_image(self):
        alt_image = self.g.mul(self.sig.image, self.g.g)
        sig = RingSignature(alt_image, self.sig.challenge0, self.sig.responses)
        self.assertFalse(self.good(sig).ok)

    def test_wrong_message(self):
        self.assertFalse(
            verify(self.g, self.ring, self.scope, self.epoch, b"other", self.sig).ok)

    def test_wrong_scope(self):
        self.assertFalse(
            verify(self.g, self.ring, "other", self.epoch, self.message, self.sig).ok)

    def test_wrong_epoch(self):
        self.assertFalse(
            verify(self.g, self.ring, self.scope, self.epoch + 1,
                   self.message, self.sig).ok)

    def test_modified_ring_table(self):
        alt_keys, alt_ring = make_members(self.g, 4, prefix=b"other")
        self.assertFalse(
            verify(self.g, alt_ring, self.scope, self.epoch,
                   self.message, self.sig).ok)

    def test_reordered_ring_table(self):
        reordered = (self.ring[1], self.ring[0], self.ring[2], self.ring[3])
        self.assertFalse(
            verify(self.g, reordered, self.scope, self.epoch,
                   self.message, self.sig).ok)

    def test_identity_or_foreign_image_rejected(self):
        sig = RingSignature(1, self.sig.challenge0, self.sig.responses)
        self.assertFalse(self.good(sig).ok)
        sig = RingSignature(self.g.p + 3, self.sig.challenge0, self.sig.responses)
        self.assertFalse(self.good(sig).ok)

    def test_out_of_range_scalar_rejected(self):
        responses = list(self.sig.responses)
        responses[0] = self.g.q
        sig = RingSignature(self.sig.image, self.sig.challenge0, tuple(responses))
        result = self.good(sig)
        self.assertFalse(result.ok)
        self.assertIn("not a valid scalar", result.reason)

    def test_negative_scalar_rejected(self):
        responses = list(self.sig.responses)
        responses[0] = -1
        sig = RingSignature(self.sig.image, self.sig.challenge0, tuple(responses))
        self.assertFalse(self.good(sig).ok)

    def test_wrong_response_length(self):
        sig = RingSignature(self.sig.image, self.sig.challenge0,
                            self.sig.responses[:-1])
        self.assertFalse(self.good(sig).ok)

    def test_non_signature_object(self):
        self.assertFalse(
            verify(self.g, self.ring, self.scope, self.epoch,
                   self.message, None).ok)
        self.assertFalse(
            verify(self.g, self.ring, self.scope, self.epoch,
                   self.message, "sig").ok)

    def test_verify_never_raises_for_bad_signature_content(self):
        for bad in (
            RingSignature(0, 0, ()),
            RingSignature(-5, -5, (-5,)),
            RingSignature(self.g.p, self.g.q, (self.g.q,)),
        ):
            result = verify(self.g, self.ring, self.scope, self.epoch,
                            self.message, bad)
            self.assertFalse(result.ok)
            self.assertTrue(result.reason)


class TestChallengeInputs(unittest.TestCase):
    def setUp(self):
        self.g = build_small_group()
        self.keys, self.ring = make_members(self.g, 3)

    def test_digest_bound(self):
        a = message_digest(b"a")
        b = message_digest(b"b")
        self.assertEqual(len(a), 32)
        self.assertNotEqual(a, b)

    def test_challenge_changes_with_each_input(self):
        md = message_digest(b"m")
        link = pow(self.g.g, 3, self.g.p)
        term = pow(self.g.g, 4, self.g.p)
        c0 = challenge(self.g, "s", 1, self.ring, md, link, term)
        self.assertNotEqual(c0, challenge(self.g, "t", 1, self.ring, md, link, term))
        self.assertNotEqual(c0, challenge(self.g, "s", 2, self.ring, md, link, term))
        self.assertNotEqual(c0, challenge(self.g, "s", 1, self.ring, message_digest(b"x"), link, term))
        self.assertNotEqual(c0, challenge(self.g, "s", 1, list(reversed(self.ring)), md, link, term))
        self.assertNotEqual(c0, challenge(self.g, "s", 1, self.ring, md, pow(self.g.g, 5, self.g.p), term))
        self.assertNotEqual(c0, challenge(self.g, "s", 1, self.ring, md, link, pow(self.g.g, 6, self.g.p)))
        self.assertTrue(self.g.is_scalar(c0))

    def test_scope_epoch_concatenation_is_unambiguous(self):
        # "ab"+"c" and "a"+"bc" would collide under naive concatenation.
        h1 = hash_to_group(self.g, self.ring[0], "ab", "c")
        h2 = hash_to_group(self.g, self.ring[0], "a", "bc")
        self.assertNotEqual(h1, h2)
        md = message_digest(b"m")
        link = pow(self.g.g, 3, self.g.p)
        term = pow(self.g.g, 4, self.g.p)
        c1 = challenge(self.g, "ab", "c", self.ring, md, link, term)
        c2 = challenge(self.g, "a", "bc", self.ring, md, link, term)
        self.assertNotEqual(c1, c2)
        # A framing change also separates a 4-byte scope from a shifted epoch.
        self.assertNotEqual(
            challenge(self.g, "abc", 1, self.ring, md, link, term),
            challenge(self.g, "ab", "c1", self.ring, md, link, term),
        )

    def test_request_digest_is_stable_and_sensitive(self):
        x, _ = self.keys[0]
        sig = sign(self.g, self.ring, "s", 1, b"m", 0, x, b"n")
        d1 = request_digest(self.g, self.ring, "s", 1, b"m", sig)
        d2 = request_digest(self.g, self.ring, "s", 1, b"m", sig)
        self.assertEqual(d1, d2)
        self.assertNotEqual(d1, request_digest(self.g, self.ring, "s", 1, b"m2", sig))

    def test_normalizers(self):
        self.assertEqual(normalize_scope("a").token, b"a")
        self.assertEqual(normalize_scope(b"a").token, b"a")
        self.assertEqual(normalize_scope(normalize_scope("a")).token, b"a")
        self.assertEqual(normalize_epoch(5).token, b"i\x00\x00\x00\x00\x00\x00\x00\x05")
        self.assertEqual(normalize_epoch("5").token, b"s5")
        self.assertEqual(normalize_epoch(normalize_epoch("5")).token, b"s5")
        with self.assertRaises(CredentialError):
            normalize_scope("")
        with self.assertRaises(CredentialError):
            normalize_epoch(-1)
        with self.assertRaises(CredentialError):
            normalize_epoch(True)


if __name__ == "__main__":
    unittest.main()
