package pagecodec

import (
	"bytes"
	"math"
	"testing"
)

// uniformTwoByteRecords builds n records where the first absolute record is
// 2 bytes and every normal delta is exactly 2 bytes (address step 1, value
// delta 0), so the byte offset of record k in a page starting at 0 is 2*k.
func uniformTwoByteRecords(n int) []Record {
	recs := make([]Record, n)
	for i := range recs {
		recs[i] = Record{Addr: uint64(i), Value: 0}
	}
	return recs
}

func TestEncodeDecodePageRoundTrip(t *testing.T) {
	recs := []Record{
		{Addr: 0, Value: 0},
		{Addr: 1, Value: 10},
		{Addr: 2, Value: -10},
		{Addr: 100, Value: math.MaxInt64},
		{Addr: 101, Value: math.MinInt64},
		{Addr: 102, Value: 1 << 40},
	}
	raw, offsets, err := EncodePage(recs, []int{0, 3})
	if err != nil {
		t.Fatalf("EncodePage: %v", err)
	}
	if len(offsets) != 2 || offsets[0] != 0 {
		t.Fatalf("unexpected offsets: %v", offsets)
	}
	p, err := DecodePage(raw)
	if err != nil {
		t.Fatalf("DecodePage: %v", err)
	}
	got, err := p.Records()
	if err != nil {
		t.Fatalf("Records: %v", err)
	}
	if len(got) != len(recs) {
		t.Fatalf("decoded %d records, want %d", len(got), len(recs))
	}
	for i := range recs {
		if got[i] != recs[i] {
			t.Errorf("record %d mismatch: got %+v want %+v", i, got[i], recs[i])
		}
	}
	// The restart at local index 3 must point at the absolute encoding of
	// recs[3], and a span decode from it must return recs[3..5].
	if offsets[1] != p.RestartOffsets()[1] {
		t.Fatalf("offset mismatch: encode=%d decode=%v", offsets[1], p.RestartOffsets())
	}
	target, err := decodeSpan(raw, offsets[1], 3)
	if err != nil {
		t.Fatalf("decodeSpan: %v", err)
	}
	if target != recs[5] {
		t.Errorf("span target = %+v, want %+v", target, recs[5])
	}
	one, err := decodeSpan(raw, offsets[1], 1)
	if err != nil || one != recs[3] {
		t.Errorf("single restart span = %+v err=%v, want %+v", one, err, recs[3])
	}
}

func TestDirectoryOffsetDigitBoundary(t *testing.T) {
	// With 2 bytes per record, restart at local index 64 sits at offset 128:
	// the offset entry widens from 1 to 2 varint bytes.
	recs := uniformTwoByteRecords(66)
	raw, offsets, err := EncodePage(recs, []int{0, 64})
	if err != nil {
		t.Fatalf("EncodePage: %v", err)
	}
	if offsets[1] != 128 {
		t.Fatalf("restart offset = %d, want 128", offsets[1])
	}
	// Directory region starts after the 132 data bytes. Its layout is:
	// uvarint(2)=0x02, uvarint(0)=0x00, uvarint(128)=0x80 0x01,
	// then uint32LE(dirLen=4).
	wantTail := []byte{0x02, 0x00, 0x80, 0x01, 0x04, 0x00, 0x00, 0x00}
	if !bytes.HasSuffix(raw, wantTail) {
		t.Fatalf("page tail = % x, want suffix % x", raw[len(raw)-len(wantTail):], wantTail)
	}
	if len(raw) != 132+4+4 {
		t.Fatalf("page len = %d, want 140", len(raw))
	}
	p, err := DecodePage(raw)
	if err != nil {
		t.Fatalf("DecodePage: %v", err)
	}
	if got := p.RestartOffsets(); len(got) != 2 || got[1] != 128 {
		t.Fatalf("decoded offsets = %v", got)
	}
	gotRecs, err := p.Records()
	if err != nil {
		t.Fatalf("Records: %v", err)
	}
	for i := range recs {
		if gotRecs[i] != recs[i] {
			t.Fatalf("record %d mismatch", i)
		}
	}

	// Same crossing at the 16384 boundary (3-byte offset entry).
	big := uniformTwoByteRecords(8193) // restart index 8192 -> offset 16384
	raw2, off2, err := EncodePage(big, []int{0, 8192})
	if err != nil {
		t.Fatalf("EncodePage big: %v", err)
	}
	if off2[1] != 16384 {
		t.Fatalf("offset = %d, want 16384", off2[1])
	}
	if uvarintLen(uint64(off2[1])) != 3 {
		t.Fatalf("offset 16384 should encode in 3 bytes")
	}
	p2, err := DecodePage(raw2)
	if err != nil {
		t.Fatalf("DecodePage big: %v", err)
	}
	if p2.RestartOffsets()[1] != 16384 {
		t.Fatalf("big offsets = %v", p2.RestartOffsets())
	}
	// Spot-check the last record via the restart span.
	last, err := decodeSpan(raw2, off2[1], 1)
	if err != nil || last != big[8192] {
		t.Fatalf("restart record read = %+v err=%v", last, err)
	}
}

func TestEncodePageValidation(t *testing.T) {
	recs := uniformTwoByteRecords(4)
	if _, _, err := EncodePage(nil, nil); err == nil {
		t.Error("empty records should fail")
	}
	if _, _, err := EncodePage(recs, []int{1}); err == nil {
		t.Error("restart list missing index 0 should fail")
	}
	if _, _, err := EncodePage(recs, []int{0, 0}); err == nil {
		t.Error("duplicate restart should fail")
	}
	if _, _, err := EncodePage(recs, []int{0, 9}); err == nil {
		t.Error("out-of-range restart should fail")
	}
	if _, _, err := EncodePage(recs, []int{-1}); err == nil {
		t.Error("negative restart should fail")
	}
}

func TestDecodePageMalformed(t *testing.T) {
	recs := uniformTwoByteRecords(3)
	raw, _, err := EncodePage(recs, []int{0})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := DecodePage(raw[:len(raw)-1]); err == nil {
		t.Error("truncated page should fail")
	}
	if _, err := DecodePage([]byte{1, 2, 3}); err == nil {
		t.Error("tiny page should fail")
	}
	bad := append([]byte(nil), raw...)
	bad[len(bad)-1] = 0xFF // corrupt trailer length low byte
	if _, err := DecodePage(bad); err == nil {
		t.Error("corrupt directory length should fail")
	}
}

func TestDeltaModularInt64RoundTrip(t *testing.T) {
	// Extreme signed swings must round-trip through modular delta encoding.
	recs := []Record{
		{Addr: 0, Value: math.MaxInt64},
		{Addr: 1, Value: math.MinInt64},
		{Addr: 2, Value: math.MaxInt64},
		{Addr: 3, Value: 0},
		{Addr: 4, Value: math.MinInt64},
	}
	raw, _, err := EncodePage(recs, []int{0})
	if err != nil {
		t.Fatal(err)
	}
	p, err := DecodePage(raw)
	if err != nil {
		t.Fatal(err)
	}
	got, err := p.Records()
	if err != nil {
		t.Fatal(err)
	}
	for i := range recs {
		if got[i] != recs[i] {
			t.Fatalf("extreme record %d: got %+v want %+v", i, got[i], recs[i])
		}
	}
}
