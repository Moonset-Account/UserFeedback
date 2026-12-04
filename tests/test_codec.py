import unittest

import _bootstrap  # noqa: F401  (ensure repo root on sys.path)

import revlayer as rl
from revlayer.codec import (
    build_cache_buffer,
    pack_remainders,
    radix_width,
    unpack_remainders,
)
from revlayer.errors import TruncatedCacheError


class TestRadixWidth(unittest.TestCase):
    def test_widths(self):
        self.assertEqual(radix_width(1), 0)
        self.assertEqual(radix_width(2), 1)
        self.assertEqual(radix_width(3), 2)
        self.assertEqual(radix_width(4), 2)
        self.assertEqual(radix_width(5), 3)
        self.assertEqual(radix_width(256), 8)
        self.assertEqual(radix_width(257), 9)

    def test_bad_radix(self):
        for bad in (0, -1, 1.5, "3", True):
            with self.assertRaises((ValueError, TypeError)):
                radix_width(bad)  # type: ignore[arg-type]


class TestPackRoundTrip(unittest.TestCase):
    def test_known_bit_vectors(self):
        # radix 2, width 1: digits [1,1] -> bits 0 and 1 set -> 0x03
        self.assertEqual(pack_remainders([1, 1], 2), b"\x03")
        # radix 3, width 2: digits [0,1] -> digit0 occupies bits 0-1 (=0);
        # digit1's field value 1 has its low bit at overall bit 2 -> 0x04.
        self.assertEqual(pack_remainders([0, 1], 3), b"\x04")
        # radix 256 is plain bytes
        self.assertEqual(pack_remainders([1, 2, 3, 255], 256), bytes([1, 2, 3, 255]))

    def test_tight_length_is_exact(self):
        cases = [
            ([], 2, 0),
            ([0], 1, 0),
            ([0, 0, 0], 2, 1),   # 3 bits -> 1 byte
            ([1, 0, 1, 0, 1, 0, 1, 0], 2, 1),  # 8 bits -> 1 byte
            ([1, 1, 1], 3, 1),   # 6 bits -> 1 byte
            ([1, 2, 3], 7, 2),   # width 3 * 3 = 9 bits -> 2 bytes
            ([1] * 10, 256, 10),
        ]
        for digits, radix, expected_len in cases:
            blob = pack_remainders(digits, radix)
            self.assertEqual(len(blob), expected_len, (digits, radix, blob))
            decoded = unpack_remainders(blob, len(digits), radix)
            self.assertTrue(decoded.complete)
            self.assertEqual(decoded.digits, tuple(digits))

    def test_roundtrip_many_radices_and_counts(self):
        for radix in (1, 2, 3, 4, 5, 7, 8, 13, 64, 255, 256, 257, 1000):
            for count in range(0, 12):
                digits = [(k * 37 + count) % radix for k in range(count)]
                blob = pack_remainders(digits, radix)
                out = unpack_remainders(blob, count, radix)
                self.assertEqual(out.digits, tuple(digits), (radix, count))
                self.assertEqual(out.recovered, count)
                self.assertFalse(out.truncated)

    def test_mixed_radices(self):
        radices = [3, 5, 7, 2]
        digits = [0, 4, 6, 1]
        blob = pack_remainders(digits, radices)
        self.assertEqual(len(blob), (2 + 3 + 3 + 1 + 7) // 8)  # 9 bits -> 2
        out = unpack_remainders(blob, 4, radices)
        self.assertEqual(out.digits, tuple(digits))
        self.assertTrue(out.complete)

    def test_reject_out_of_range_digit(self):
        with self.assertRaises(ValueError):
            pack_remainders([3], 3)   # remainder must be < divisor
        with self.assertRaises(ValueError):
            pack_remainders([-1], 3)
        with self.assertRaises(ValueError):
            pack_remainders([0, 1], [3])  # radix sequence length mismatch

    def test_large_radix_arbitrary_precision(self):
        d = 10 ** 120 + 7
        r = d - 1
        blob = pack_remainders([r, 0, r], [d, d, d])
        out = unpack_remainders(blob, 3, [d, d, d])
        self.assertEqual(out.digits, (r, 0, r))
        self.assertEqual(len(blob), 3 * radix_width(d) // 8 + (
            1 if (3 * radix_width(d)) % 8 else 0))


class TestTruncation(unittest.TestCase):
    def test_truncated_prefix_every_byte_cut(self):
        radix = 10
        count = 4  # width 4 -> 16 bits -> 2 bytes
        true_digits = (1, 2, 3, 4)
        blob = pack_remainders(true_digits, radix)
        self.assertEqual(len(blob), 2)
        for cut in range(0, len(blob) + 1):
            short = blob[:cut]
            result = unpack_remainders(short, count, radix)
            self.assertLessEqual(result.recovered, count)
            self.assertEqual(result.digits, true_digits[: result.recovered])
            self.assertEqual(result.truncated, result.recovered < count)
            if cut == len(blob):
                self.assertTrue(result.complete)
            else:
                self.assertTrue(result.truncated)

    def test_strict_raises_with_provenance(self):
        blob = pack_remainders([1, 2, 3, 4], 10)
        with self.assertRaises(TruncatedCacheError) as ctx:
            unpack_remainders(blob[:1], 4, 10, strict=True)
        err = ctx.exception
        self.assertEqual(err.expected, 4)
        self.assertEqual(err.recovered, 2)  # 8 bits // 4
        self.assertEqual(err.radices, (10, 10, 10, 10))

    def test_radix_one_needs_no_bytes(self):
        # Divisor 1: every remainder is 0; even an empty blob is complete.
        out = unpack_remainders(b"", 5, 1)
        self.assertTrue(out.complete)
        self.assertEqual(out.digits, (0, 0, 0, 0, 0))
        self.assertEqual(pack_remainders([0, 0], 1), b"")

    def test_partial_field_bits_are_discarded(self):
        # radix 3 width 2, three digits need 6 bits (1 byte). Cut to 0 bytes:
        # no complete digit. Cut to the full byte: all three.
        blob = pack_remainders([1, 2, 0], 3)
        self.assertEqual(len(blob), 1)
        self.assertEqual(unpack_remainders(b"", 3, 3).recovered, 0)
        out = unpack_remainders(blob, 3, 3)
        self.assertEqual(out.digits, (1, 2, 0))


class TestCacheBufferIsolation(unittest.TestCase):
    def _two_sample_buffer(self):
        # radix 10, count 4 => 2 bytes per record
        x_blob = pack_remainders([1, 2, 3, 4], 10)
        y_blob = pack_remainders([9, 9, 9, 9], 10)
        buf = build_cache_buffer(
            layer_index=0,
            items=[("sample-X", x_blob), ("sample-Y", y_blob)],
            count=4,
            radix=10,
        )
        return buf, x_blob, y_blob

    def test_index_and_full_decode(self):
        buf, xb, yb = self._two_sample_buffer()
        self.assertEqual(len(buf.data), 4)
        self.assertEqual(buf.entry_for("sample-X").offset, 0)
        self.assertEqual(buf.entry_for("sample-X").length, 2)
        self.assertEqual(buf.entry_for("sample-Y").offset, 2)
        dx = buf.decode("sample-X")
        dy = buf.decode("sample-Y")
        self.assertEqual(dx.digits, (1, 2, 3, 4))
        self.assertEqual(dy.digits, (9, 9, 9, 9))
        self.assertEqual(buf.record_bytes("sample-X"), xb)
        self.assertEqual(buf.record_bytes("sample-Y"), yb)

    def test_truncated_batch_never_fills_neighbour(self):
        buf, _, _ = self._two_sample_buffer()
        # Keep only the first byte of the whole 4-byte batch buffer: this is
        # the first half of sample-X's record; sample-Y has zero surviving
        # bytes.
        truncated = buf.data[:1]
        dx = buf.decode("sample-X", data=truncated)
        self.assertEqual(dx.recovered, 2)
        self.assertEqual(dx.digits, (1, 2))  # exactly X prefix, no Y digits
        dy = buf.decode("sample-Y", data=truncated)
        self.assertEqual(dy.recovered, 0)
        self.assertEqual(dy.digits, ())
        self.assertTrue(dy.truncated)

        # Cut inside X's record at every position; the decoded prefix must
        # always equal X's true prefix and never contain Y's 9s.
        for cut in range(0, 4):
            short = buf.data[:cut]
            for sid, true in (
                ("sample-X", (1, 2, 3, 4)),
                ("sample-Y", (9, 9, 9, 9)),
            ):
                res = buf.decode(sid, data=short)
                self.assertEqual(res.digits, true[: res.recovered], (cut, sid, res))
                self.assertNotIn(9 if sid == "sample-X" else 1, res.digits)

    def test_strict_decode_on_truncated_buffer_raises(self):
        buf, _, _ = self._two_sample_buffer()
        with self.assertRaises(TruncatedCacheError):
            buf.decode("sample-X", data=buf.data[:1], strict=True)

    def test_duplicate_sample_rejected(self):
        blob = pack_remainders([0], 2)
        with self.assertRaises(Exception):
            build_cache_buffer(0, [("a", blob), ("a", blob)], 1, 2)

    def test_manifest(self):
        buf, _, _ = self._two_sample_buffer()
        manifest = buf.manifest()
        self.assertEqual([m["sample_id"] for m in manifest], ["sample-X", "sample-Y"])
        self.assertEqual(manifest[0]["radices"], [10, 10, 10, 10])


if __name__ == "__main__":
    unittest.main(verbosity=2)
