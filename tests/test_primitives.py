import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from receiver.primitives import (
    canonical_aad,
    chain_step,
    derive_commitment,
    mac_key,
    mac_tag,
    tag_matches,
    verify_chain_key,
)


class PrimitivesTest(unittest.TestCase):
    def test_chain_commitment_and_verification(self):
        n = 8
        head = os.urandom(32)
        keys = {n - 1: head}
        cur = head
        for s in range(n - 1, 0, -1):
            cur = chain_step(cur)
            keys[s - 1] = cur
        commitment = derive_commitment(head, n)  # C = K_0
        self.assertEqual(commitment, keys[0])
        for slot, key in keys.items():
            self.assertTrue(verify_chain_key(key, slot, commitment))

    def test_wrong_key_fails_chain(self):
        n = 5
        head = os.urandom(32)
        commitment = derive_commitment(head, n)
        self.assertFalse(verify_chain_key(os.urandom(32), 3, commitment))
        self.assertFalse(verify_chain_key(head, -1, commitment))

    def test_aad_is_canonical_and_unambiguous(self):
        a = canonical_aad((1, 2, b"ab"))
        b = canonical_aad((1, 2, b"ab"))
        self.assertEqual(a, b)
        # 不同字段切分不会产生相同字节串（长度前缀防歧义）。
        self.assertNotEqual(
            canonical_aad((1, b"2")), canonical_aad((12, b""))
        )

    def test_mac_tag_roundtrip_and_tamper(self):
        key = mac_key(os.urandom(32))
        aad = canonical_aad((0, 3, b"hello"))
        tag = mac_tag(key, aad)
        self.assertTrue(tag_matches(tag, key, aad))
        self.assertFalse(tag_matches(tag, key, aad + b"z"))
        self.assertFalse(tag_matches("not-a-tag", key, aad))


if __name__ == "__main__":
    unittest.main()
