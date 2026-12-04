package pagecodec

import (
	"math"
	"testing"
)

func TestUvarintLenBoundaries(t *testing.T) {
	cases := []struct {
		x    uint64
		want int
	}{
		{0, 1},
		{1, 1},
		{127, 1},
		{128, 2},
		{16383, 2},
		{16384, 3},
		{2097151, 3},
		{2097152, 4},
		{268435455, 4},
		{268435456, 5},
		{uint64(1) << 62, 9}, // bit 62 lives in the 9th byte (payload bits 56..62)
		{1<<63 - 1, 9},       // largest value fitting in 9 LEB128 bytes
		{uint64(1) << 63, 10},
		{math.MaxUint64, 10},
	}
	for _, c := range cases {
		if got := uvarintLen(c.x); got != c.want {
			t.Errorf("uvarintLen(%d) = %d, want %d", c.x, got, c.want)
		}
		var buf []byte
		buf = appendUvarint(buf, c.x)
		if len(buf) != c.want {
			t.Errorf("encoded length for %d = %d, want %d", c.x, len(buf), c.want)
		}
		got, n, err := readUvarint(buf)
		if err != nil || n != c.want || got != c.x {
			t.Errorf("round-trip %d: got=%d n=%d err=%v", c.x, got, n, err)
		}
	}
}

func TestUvarintSequentialRoundTrip(t *testing.T) {
	values := []uint64{0, 1, 2, 63, 64, 126, 127, 128, 129, 255, 256,
		16383, 16384, 16385, 65535, 65536, 1 << 20, 1<<21 - 1, 1 << 32,
		1 << 40, 1 << 56, 1 << 62, math.MaxUint64 - 1, math.MaxUint64}
	var buf []byte
	for _, v := range values {
		buf = appendUvarint(buf, v)
	}
	pos := 0
	for _, want := range values {
		got, n, err := readUvarint(buf[pos:])
		if err != nil {
			t.Fatalf("read at pos %d (want %d): %v", pos, want, err)
		}
		if got != want {
			t.Fatalf("value at pos %d = %d, want %d", pos, got, want)
		}
		pos += n
	}
	if pos != len(buf) {
		t.Fatalf("consumed %d of %d bytes", pos, len(buf))
	}
}

func TestZigzagBoundaries(t *testing.T) {
	values := []int64{0, 1, -1, 2, -2, 63, -63, 64, -64, 127, -128,
		128, -129, 16383, -16384, 16384, -16385,
		math.MaxInt64 - 1, math.MaxInt64, math.MinInt64 + 1, math.MinInt64}
	for _, v := range values {
		z := zigzagEncode(v)
		if back := zigzagDecode(z); back != v {
			t.Errorf("zigzag round-trip %d -> %d -> %d", v, z, back)
		}
		var buf []byte
		buf = appendSvarint(buf, v)
		got, n, err := readSvarint(buf)
		if err != nil || n != svarintLen(v) || got != v {
			t.Errorf("svarint round-trip %d: got=%d n=%d len=%d err=%v",
				v, got, n, svarintLen(v), err)
		}
	}
	// Length boundary checks for signed magnitudes.
	if svarintLen(63) != 1 || svarintLen(-64) != 1 {
		t.Errorf("signed values mapping to zigzag <=127 must be 1 byte")
	}
	if svarintLen(64) != 2 || svarintLen(-65) != 2 {
		t.Errorf("signed values mapping to zigzag >=128 must be 2 bytes")
	}
}

func TestReadVarintTruncatedAndOverflow(t *testing.T) {
	if _, _, err := readUvarint([]byte{0x80}); err == nil {
		t.Error("truncated varint should error")
	}
	// 10th byte with payload bits beyond uint64.
	bad := make([]byte, 10)
	for i := 0; i < 9; i++ {
		bad[i] = 0x80
	}
	bad[9] = 0x02 // payload 2 at shift 63 overflows
	if _, _, err := readUvarint(bad); err == nil {
		t.Error("overflowing varint should error")
	}
}
