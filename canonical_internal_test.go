package identityclaim

import (
	"bytes"
	"math/big"
	"testing"
)

// TestSignedLEB128Vectors pins the shortest signed integer encoding used by
// the canonical form.
func TestSignedLEB128Vectors(t *testing.T) {
	cases := []struct {
		value int64
		want  []byte
	}{
		{0, []byte{0x00}},
		{1, []byte{0x01}},
		{42, []byte{0x2A}},
		{63, []byte{0x3F}},
		{64, []byte{0xC0, 0x00}},
		{127, []byte{0xFF, 0x00}},
		{128, []byte{0x80, 0x01}},
		{-1, []byte{0x7F}},
		{-64, []byte{0x40}}, // single-byte signed range is -64..63
		{-128, []byte{0x80, 0x7F}},
		{-129, []byte{0xFF, 0x7E}},
		{8191, []byte{0xFF, 0x3F}},  // max positive in two groups
		{-8192, []byte{0x80, 0x40}}, // min negative in two groups
		{16383, []byte{0xFF, 0xFF, 0x00}},
		{16384, []byte{0x80, 0x80, 0x01}},
	}
	for _, tc := range cases {
		var buf bytes.Buffer
		appendSignedLEB128(&buf, big.NewInt(tc.value))
		if !bytes.Equal(buf.Bytes(), tc.want) {
			t.Errorf("signedLEB(%d) = % x, want % x", tc.value, buf.Bytes(), tc.want)
		}
		got, n, ok := decodeSignedLEB128(buf.Bytes())
		if !ok || n != len(tc.want) || got.Int64() != tc.value {
			t.Errorf("round-trip signedLEB(%d): got %v n=%d ok=%v", tc.value, got, n, ok)
		}
	}
}

// TestSignedLEB128LargeUnsigned checks values above int64 (uint64 max range).
func TestSignedLEB128LargeUnsigned(t *testing.T) {
	x := new(big.Int).SetUint64(^uint64(0)) // 2^64-1
	var buf bytes.Buffer
	appendSignedLEB128(&buf, x)
	got, n, ok := decodeSignedLEB128(buf.Bytes())
	if !ok || n != buf.Len() || got.Cmp(x) != 0 {
		t.Fatalf("large round-trip failed: bytes=% x got=%v n=%d ok=%v", buf.Bytes(), got, n, ok)
	}
}

// TestUvarintPrefix covers the incremental length/count decoder including
// truncation and non-minimal rejection.
func TestUvarintPrefix(t *testing.T) {
	good := []struct {
		b []byte
		v uint64
		n int
	}{
		{[]byte{0x00}, 0, 1},
		{[]byte{0x01}, 1, 1},
		{[]byte{0x7f}, 127, 1},
		{[]byte{0x80, 0x01}, 128, 2},
		{[]byte{0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x01}, ^uint64(0), 10},
	}
	for _, tc := range good {
		v, n, needMore, err := readUvarintPrefix(tc.b, ^uint64(0))
		if err != nil || needMore || v != tc.v || n != tc.n {
			t.Errorf("readUvarint(% x) = %d,%d,more=%v,err=%v", tc.b, v, n, needMore, err)
		}
	}

	if _, _, needMore, err := readUvarintPrefix([]byte{0x80}, 100); err != nil || !needMore {
		t.Errorf("truncated uvarint: needMore=%v err=%v", needMore, err)
	}
	if _, _, _, err := readUvarintPrefix([]byte{0x80, 0x00}, 100); err == nil {
		t.Error("non-minimal uvarint should be rejected")
	}
	if _, _, _, err := readUvarintPrefix([]byte{0x80, 0x01}, 1); err == nil {
		t.Error("uvarint exceeding max should be rejected")
	}
	if _, _, needMore, err := readUvarintPrefix([]byte{0x80, 0x80, 0x80}, 1); err != nil || !needMore {
		t.Errorf("continuation-only prefix should wait for more: needMore=%v err=%v", needMore, err)
	}
}

// TestFixedIntRoundTrip checks the wire fixed-width codec used by the encoder
// and the decoder's sign extension agree across all kinds.
func TestFixedIntRoundTrip(t *testing.T) {
	cases := []struct {
		kind IntKind
		val  int64
	}{
		{Int8, -1}, {Int8, 127}, {Int8, -128},
		{Int16, -12345}, {Int16, 32767},
		{Int32, -123456789}, {Int32, 2147483647},
		{Int64, -9223372036854775808}, {Int64, 9223372036854775807},
	}
	for _, tc := range cases {
		x := big.NewInt(tc.val)
		payload, err := fixedIntBytes(x, tc.kind.Width(), true)
		if err != nil {
			t.Fatalf("%s encode %d: %v", tc.kind, tc.val, err)
		}
		got := decodeFixedInt(payload, tc.kind)
		if got.Cmp(x) != 0 {
			t.Fatalf("%s round-trip %d -> % x -> %v", tc.kind, tc.val, payload, got)
		}
	}
}
