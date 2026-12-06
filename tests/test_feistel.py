"""HMAC mask golden vectors, byte-order locks and Feistel bijection tests."""

import hashlib
import hmac
import random
import sys
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent
for _p in (str(_ROOT), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pseudonym_perm import (  # noqa: E402
    DEMO_HI,
    DEMO_KEY,
    DEMO_LO,
    DEMO_RESERVED,
    LicenseDomain,
    feistel_forward,
    feistel_inverse,
    round_mask,
    round_message,
)
import reference_impl as ref  # noqa: E402

DEMO_KEY_HEX_DIGEST_R0_R0 = (
    "4ffc70b0f8342fcaf5b549e24ff9312923625109e2150568675032772603b76b"
)
DEMO_KEY_HEX_DIGEST_R3_R3 = (
    "6bc195d2ef91f60b6d94a21ea8a22707b6b97cd054665f84c87b59fa8aa4cc3f"
)
WIDE_H9_DIGEST = (
    "a875f1a940e11736df8a5cd9f7be0342d19c28dbb26bc0f9f8b7fc611dcd8567"
)


class HmacMaskGoldenTests(unittest.TestCase):
    """Hard-coded digests produced by an independent direct hmac call.

    They lock the exact message layout (4-byte BE round label + fixed-length
    BE right-half block), the key and the truncation/mask rule.
    """

    def test_demo_golden_round0_right0(self):
        message = round_message(0, 0, block_len=1)
        self.assertEqual(message, b"\x00\x00\x00\x00\x00")
        digest = hmac.new(DEMO_KEY, message, hashlib.sha256).hexdigest()
        self.assertEqual(digest, DEMO_KEY_HEX_DIGEST_R0_R0)

        domain = LicenseDomain(100, 109, reserved=(100, 104, 108))  # h=2, B=1
        self.assertEqual(round_mask(DEMO_KEY, 0, 0, domain), 0x4F & 0x03)
        self.assertEqual(round_mask(DEMO_KEY, 0, 0, domain), 3)

    def test_demo_golden_round3_right3(self):
        message = round_message(3, 3, block_len=1)
        self.assertEqual(message.hex(), "0000000303")
        digest = hmac.new(DEMO_KEY, message, hashlib.sha256).hexdigest()
        self.assertEqual(digest, DEMO_KEY_HEX_DIGEST_R3_R3)
        domain = LicenseDomain(100, 109, reserved=(100, 104, 108))
        self.assertEqual(round_mask(DEMO_KEY, 3, 3, domain), int(DEMO_KEY_HEX_DIGEST_R3_R3[:2], 16) & 0x03)

    def test_wide_half_two_byte_big_endian_block(self):
        # h=9 -> B=2; right=0x01FF serializes as 01 ff (big-endian).
        message = round_message(1, 0x01FF, block_len=2)
        self.assertEqual(message.hex(), "0000000101ff")
        digest = hmac.new(b"k", message, hashlib.sha256).hexdigest()
        self.assertEqual(digest, WIDE_H9_DIGEST)
        domain = LicenseDomain(0, 69999)  # M=70000 -> W=18, h=9, B=2
        self.assertEqual((domain.width, domain.half, domain.block_len), (18, 9, 2))
        mask = round_mask(b"k", 1, 0x01FF, domain)
        self.assertEqual(mask, int.from_bytes(bytes.fromhex(WIDE_H9_DIGEST[:4]), "big") & 0x1FF)
        self.assertEqual(mask, 117)

    def test_round_message_rejects_bad_round(self):
        with self.assertRaises(ValueError):
            round_message(4, 0, 1)
        with self.assertRaises(OverflowError):
            round_message(0, 256, 1)  # does not fit one byte


class RoundMaskCrossCheckTests(unittest.TestCase):
    def test_masks_match_independent_reference(self):
        rng = random.Random(20261207)
        for lo, hi, reserved, key in (
            (100, 109, (100, 104, 108), DEMO_KEY),
            (0, 9, tuple(range(0, 10, 2)), b"other-synthetic-key"),
            (0, 69999, (), b"wide-block-key"),
        ):
            domain = LicenseDomain(lo, hi, reserved)
            for _ in range(40):
                i = rng.randrange(4)
                right = rng.randrange(1 << domain.half)
                got = round_mask(key, i, right, domain)
                expected = ref.ref_mask(key, i, right, domain.half, domain.block_len)
                self.assertEqual(got, expected, (domain.width, i, right))
                self.assertLess(got, 1 << domain.half)


class FeistelBijectionTests(unittest.TestCase):
    def _exhaustive_roundtrip(self, domain: LicenseDomain, key: bytes):
        space = 1 << domain.width
        for word in range(space):
            with self.subTest(width=domain.width, word=word):
                encrypted = feistel_forward(word, domain, key)
                self.assertLess(encrypted, space)
                self.assertEqual(feistel_inverse(encrypted, domain, key), word)
                self.assertEqual(feistel_forward(feistel_inverse(word, domain, key), domain, key), word)

    def test_exhaustive_w2(self):
        self._exhaustive_roundtrip(LicenseDomain(5, 5), b"w2-key")  # M=1 -> W=2

    def test_exhaustive_w4(self):
        self._exhaustive_roundtrip(LicenseDomain(0, 15), b"w4-key")  # M=16 -> W=4

    def test_exhaustive_w6(self):
        self._exhaustive_roundtrip(LicenseDomain(0, 63), b"w6-key")  # M=64 -> W=6

    def test_wide_w18_random_and_edge_words(self):
        domain = LicenseDomain(0, 69999)  # W=18, h=9, B=2
        key = b"wide-feistel-synthetic-key"
        edge_words = [0, 1, (1 << 18) - 1, 1 << 9, (1 << 18) - 2, 0x12345]
        rng = random.Random(424242)
        words = edge_words + [rng.randrange(1 << 18) for _ in range(300)]
        for word in words:
            enc = feistel_forward(word, domain, key)
            self.assertEqual(feistel_inverse(enc, domain, key), word)
            # Cross-check against the independent reference implementation.
            self.assertEqual(
                enc, ref.ref_feistel_forward(word, domain.width, key)
            )
            self.assertEqual(
                feistel_inverse(word, domain, key),
                ref.ref_feistel_inverse(word, domain.width, key),
            )

    def test_demo_feistel_matches_reference_path_values(self):
        domain = LicenseDomain(DEMO_LO, DEMO_HI, DEMO_RESERVED)
        for rank in range(domain.m):
            got = feistel_forward(rank, domain, DEMO_KEY)
            expected = ref.ref_feistel_forward(rank, domain.width, DEMO_KEY)
            self.assertEqual(got, expected)

    def test_key_changes_permutation(self):
        domain = LicenseDomain(0, 15)
        a = feistel_forward(7, domain, b"key-a")
        b = feistel_forward(7, domain, b"key-b")
        self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
