import unittest

from external_plan.codec import (
    VarintRLECodec,
    decode_rle,
    encode_key,
    encode_rle,
    read_uvarint,
    rle_encoded_size,
    uvarint,
    zigzag_decode,
    zigzag_encode,
)


class TestVarint(unittest.TestCase):
    def test_known_leb128_bytes(self):
        self.assertEqual(uvarint(0), b"\x00")
        self.assertEqual(uvarint(1), b"\x01")
        self.assertEqual(uvarint(127), b"\x7f")
        self.assertEqual(uvarint(128), b"\x80\x01")
        self.assertEqual(uvarint(300), b"\xac\x02")
        self.assertEqual(uvarint(16384), b"\x80\x80\x01")

    def test_roundtrip_values(self):
        for value in [0, 1, 2, 63, 64, 127, 128, 255, 256, 16383, 16384,
                      2**31, 2**63, 10**18]:
            data = uvarint(value)
            decoded, pos = read_uvarint(data, 0)
            self.assertEqual(decoded, value)
            self.assertEqual(pos, len(data))

    def test_negative_rejected(self):
        with self.assertRaises(ValueError):
            uvarint(-1)

    def test_zigzag(self):
        for n in range(-1000, 1000):
            self.assertEqual(zigzag_decode(zigzag_encode(n)), n)


class TestRLEEncoding(unittest.TestCase):
    def test_single_int_record_exact_bytes(self):
        # tag 0x00 + zigzag(1)=2 as one varint + count 1 as one varint
        self.assertEqual(encode_rle({1: 1}), bytes.fromhex("000201"))
        self.assertEqual(rle_encoded_size({1: 1}), 3)
        # key 0 -> zigzag 0
        self.assertEqual(encode_rle({0: 1}), bytes.fromhex("000001"))
        # key -1 -> zigzag -1 = 1
        self.assertEqual(encode_key(-1), bytes.fromhex("0001"))

    def test_string_key_record(self):
        # tag 0x01 + len 1 + 'a' + count 1
        self.assertEqual(encode_rle({"a": 1}), bytes.fromhex("01016101"))
        self.assertEqual(rle_encoded_size({"a": 1}), 4)

    def test_keys_emitted_sorted(self):
        data = encode_rle({3: 1, 1: 1, 2: 1})
        decoded = decode_rle(data)
        self.assertEqual(list(decoded), [1, 2, 3])
        # Two-byte key payload for key 64 (zigzag 128 -> 80 01).
        self.assertIn(bytes.fromhex("008001"), encode_rle({64: 1}))

    def test_roundtrip_mixed_counts(self):
        counts = {1: 1, 2: 127, 3: 128, 1000: 5, -7: 9, 2**40: 10**9}
        self.assertEqual(decode_rle(encode_rle(counts)), counts)

    def test_string_roundtrip_unicode(self):
        counts = {"": 1, "é": 2, "键": 3, "z": 4}
        self.assertEqual(decode_rle(encode_rle(counts)), counts)

    def test_empty_segment(self):
        self.assertEqual(encode_rle({}), b"")
        self.assertEqual(rle_encoded_size({}), 0)
        self.assertEqual(decode_rle(b""), {})

    def test_nonpositive_count_rejected(self):
        with self.assertRaises(ValueError):
            encode_rle({1: 0})
        with self.assertRaises(ValueError):
            encode_rle({1: -3})

    def test_unsupported_key_type(self):
        with self.assertRaises(TypeError):
            encode_rle({(1, 2): 1})

    def test_codec_protocol_wrapper(self):
        codec = VarintRLECodec()
        counts = {7: 3, 1: 2}
        self.assertEqual(codec.encoded_size(counts), len(codec.encode(counts)))
        self.assertEqual(codec.decode(codec.encode(counts)), counts)


if __name__ == "__main__":
    unittest.main()
