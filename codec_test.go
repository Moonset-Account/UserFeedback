package framecodec_test

import (
	"bytes"
	"testing"

	fc "framecodec"
)

// Encoder helpers below are written independently of the package so tests do
// not tautologically reuse the code under test.

func vint(v uint64) []byte {
	var b []byte
	for v >= 0x80 {
		b = append(b, byte(v)|0x80)
		v >>= 7
	}
	return append(b, byte(v))
}

func sint(v int64) []byte { return vint(uint64(v)) }

func tag(n, wt int) []byte { return vint(uint64(n)<<3 | uint64(wt)) }

// occ builds one occurrence for a varint/fixed wire type.
func occ(n, wt int, payload ...byte) []byte {
	b := tag(n, wt)
	return append(b, payload...)
}

func ld(n int, payload []byte) []byte {
	b := tag(n, 2)
	b = append(b, vint(uint64(len(payload)))...)
	return append(b, payload...)
}

func fixed32Bytes(v uint32) []byte {
	return []byte{byte(v), byte(v >> 8), byte(v >> 16), byte(v >> 24)}
}

func fixed64Bytes(v uint64) []byte {
	return []byte{byte(v), byte(v >> 8), byte(v >> 16), byte(v >> 24),
		byte(v >> 32), byte(v >> 40), byte(v >> 48), byte(v >> 56)}
}

func cat(parts ...[]byte) []byte {
	var b []byte
	for _, p := range parts {
		b = append(b, p...)
	}
	return b
}

func mustSchema(t *testing.T, specs ...fc.FieldSpec) *fc.Schema {
	t.Helper()
	s, err := fc.NewSchema(specs...)
	if err != nil {
		t.Fatalf("NewSchema: %v", err)
	}
	return s
}

func mustParse(t *testing.T, s *fc.Schema, data []byte) *fc.Frame {
	t.Helper()
	f, err := s.Parse(data)
	if err != nil {
		t.Fatalf("Parse: %v", err)
	}
	return f
}

func testSchema(t *testing.T) *fc.Schema {
	return mustSchema(t,
		fc.FieldSpec{Number: 1, Name: "tags", Kind: fc.KindEnum, Repeated: true, LegacyRepeated: true, Enum: []int64{1, 2, 3, 5}},
		fc.FieldSpec{Number: 2, Name: "mode", Kind: fc.KindEnum, Enum: []int64{1, 2, 3, 5}},
		fc.FieldSpec{Number: 3, Name: "count", Kind: fc.KindVarint, Repeated: true, LegacyRepeated: true},
		fc.FieldSpec{Number: 4, Name: "blob", Kind: fc.KindBytes},
		fc.FieldSpec{Number: 5, Name: "u32", Kind: fc.KindFixed32},
		fc.FieldSpec{Number: 6, Name: "u64", Kind: fc.KindFixed64},
		fc.FieldSpec{Number: 7, Name: "samples", Kind: fc.KindFixed32, Repeated: true, LegacyRepeated: true},
	)
}

func valueList(items []fc.Item) []fc.Value {
	out := make([]fc.Value, len(items))
	for i, it := range items {
		out[i] = it.Value
	}
	return out
}

func equalValues(a, b []fc.Value) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if !a[i].Equal(b[i]) {
			return false
		}
	}
	return true
}

func TestEmptyFrame(t *testing.T) {
	s := testSchema(t)
	f := mustParse(t, s, nil)
	if len(f.Items()) != 0 {
		t.Fatalf("Items on empty frame = %v", f.Items())
	}
	if got := f.Encode(); len(got) != 0 {
		t.Fatalf("Encode on empty frame = %x", got)
	}
	if got := f.LegacyView(); len(got) != 0 {
		t.Fatalf("LegacyView on empty frame = %v", got)
	}
	if got := f.Format(); got != "" {
		t.Fatalf("Format on empty frame = %q", got)
	}
}

func TestRoundTripPreservesBytesAndOrder(t *testing.T) {
	s := testSchema(t)
	data := cat(
		ld(1, cat(vint(1), vint(99), vint(2))),
		occ(2, 0, vint(1)...),
		occ(3, 0, vint(7)...),
		occ(2, 0, vint(100)...),
		occ(1, 0, vint(99)...),
		ld(4, []byte("hello")),
		occ(2, 0, vint(3)...),
		occ(1, 0, vint(2)...),
		occ(5, 5, fixed32Bytes(0xdeadbeef)...),
		occ(6, 1, fixed64Bytes(0x0123456789abcdef)...),
	)
	f := mustParse(t, s, data)

	if got := f.Encode(); !bytes.Equal(got, data) {
		t.Fatalf("round trip changed bytes:\n got %x\nwant %x", got, data)
	}
	if got := f.RawBytes(); !bytes.Equal(got, data) {
		t.Fatalf("RawBytes changed:\n got %x\nwant %x", got, data)
	}

	// New-side per-item sequence, including unknown values in place.
	want := []fc.Item{
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(1), Packed: true, Recognized: true},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(99), Packed: true, Recognized: false},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(2), Packed: true, Recognized: true},
		{Number: 2, Kind: fc.KindEnum, Value: fc.EnumValue(1), Recognized: true},
		{Number: 3, Kind: fc.KindVarint, Value: fc.VarintValue(7), Recognized: true},
		{Number: 2, Kind: fc.KindEnum, Value: fc.EnumValue(100), Recognized: false},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(99), Recognized: false},
		{Number: 4, Kind: fc.KindBytes, Value: fc.BytesValue([]byte("hello")), Recognized: true},
		{Number: 2, Kind: fc.KindEnum, Value: fc.EnumValue(3), Recognized: true},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(2), Recognized: true},
		{Number: 5, Kind: fc.KindFixed32, Value: fc.Fixed32Value(0xdeadbeef), Recognized: true},
		{Number: 6, Kind: fc.KindFixed64, Value: fc.Fixed64Value(0x0123456789abcdef), Recognized: true},
	}
	got := f.Items()
	if len(got) != len(want) {
		t.Fatalf("Items length = %d, want %d\n%v", len(got), len(want), got)
	}
	for i := range want {
		if got[i].Number != want[i].Number || got[i].Kind != want[i].Kind ||
			got[i].Packed != want[i].Packed || got[i].Recognized != want[i].Recognized ||
			!got[i].Value.Equal(want[i].Value) {
			t.Fatalf("Items[%d] = %+v, want %+v", i, got[i], want[i])
		}
	}
}

func TestRoundTripThroughReparse(t *testing.T) {
	s := testSchema(t)
	data := cat(
		occ(1, 0, vint(3)...),
		ld(4, []byte{1, 2, 3}),
		ld(1, cat(vint(1), vint(99))),
		occ(3, 0, vint(0)...),
		occ(2, 0, vint(5)...),
	)
	f := mustParse(t, s, data)
	once := f.Encode()
	if !bytes.Equal(once, data) {
		t.Fatalf("Encode changed bytes: %x vs %x", once, data)
	}
	again := mustParse(t, s, once)
	if got := again.Encode(); !bytes.Equal(got, once) {
		t.Fatalf("second round trip changed bytes: %x vs %x", got, once)
	}
	if !equalValues(valueList(again.Items()), valueList(f.Items())) {
		t.Fatalf("item sequence changed across reparse")
	}
}

func TestNonMinimalVarintRawPreserved(t *testing.T) {
	s := testSchema(t)
	// 0 encoded over two bytes: 0x80 0x00.
	data := cat(occ(3, 0, 0x80, 0x00), occ(2, 0, 0x81, 0x00))
	f := mustParse(t, s, data)
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("non-minimal vars were re-encoded: %x vs %x", f.Encode(), data)
	}
	if got, ok := f.Items()[0].Value.Varint(); !ok || got != 0 {
		t.Fatalf("decoded varint = %d, %v", got, ok)
	}
	if v, ok := f.LegacyValue(2); !ok {
		t.Fatalf("no legacy mode value")
	} else if n, _ := v.Enum(); n != 1 {
		t.Fatalf("legacy mode = %d, want 1", n)
	}
}

func TestPackedFixedWidthRoundTrip(t *testing.T) {
	s := testSchema(t)
	data := ld(7, cat(fixed32Bytes(1), fixed32Bytes(0x80000000), fixed32Bytes(0xffffffff)))
	f := mustParse(t, s, data)
	items := f.ItemsFor(7)
	if len(items) != 3 || !items[0].Packed {
		t.Fatalf("packed fixed32 items = %v", items)
	}
	if v, _ := items[1].Value.Fixed32(); v != 0x80000000 {
		t.Fatalf("second fixed32 = %x", v)
	}
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("packed fixed32 changed: %x", f.Encode())
	}
}

func TestNilEnumSetRecognisesEverything(t *testing.T) {
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Name: "raw", Kind: fc.KindEnum, Repeated: true, LegacyRepeated: true},
	)
	data := cat(occ(1, 0, vint(77)...), occ(1, 0, vint(0)...))
	f := mustParse(t, s, data)
	for _, it := range f.Items() {
		if !it.Recognized {
			t.Fatalf("value %v unexpectedly unrecognised with nil enum set", it.Value)
		}
	}
	if got := f.LegacyView(); len(got) != 2 {
		t.Fatalf("legacy view = %v", got)
	}
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("bytes changed: %x", f.Encode())
	}
}

func TestNegativeEnumRoundTrip(t *testing.T) {
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Name: "e", Kind: fc.KindEnum, Repeated: true, Enum: []int64{-2, -1, 0}},
	)
	neg1 := ^uint64(0) // two's complement of -1
	neg2 := ^uint64(1) // two's complement of -2
	data := ld(1, cat(vint(neg1), vint(neg2)))
	f := mustParse(t, s, data)
	items := f.ItemsFor(1)
	if v, ok := items[0].Value.Enum(); !ok || v != -1 {
		t.Fatalf("packed enum[0] = %v, %v", v, ok)
	}
	if v, ok := items[1].Value.Enum(); !ok || v != -2 {
		t.Fatalf("packed enum[1] = %v, %v", v, ok)
	}
	if err := f.ReplaceLast(1, fc.EnumValue(-2)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	again, err := s.Parse(f.Encode())
	if err != nil {
		t.Fatalf("reparse edited frame: %v", err)
	}
	got := again.ItemsFor(1)
	if v, _ := got[0].Value.Enum(); v != -1 {
		t.Fatalf("edited packed enum[0] = %d", v)
	}
	if v, _ := got[1].Value.Enum(); v != -2 {
		t.Fatalf("edited packed enum[1] = %d", v)
	}
}

func TestMixedSingleAndPackedOrder(t *testing.T) {
	s := testSchema(t)
	data := cat(
		occ(3, 0, vint(9)...),
		ld(3, cat(vint(1), vint(2))),
		ld(1, cat(vint(5), vint(1))),
		occ(1, 0, vint(2)...),
		ld(1, cat(vint(99), vint(3))),
		occ(3, 0, vint(4)...),
	)
	f := mustParse(t, s, data)
	var nums []fc.Value
	for _, it := range f.ItemsFor(3) {
		nums = append(nums, it.Value)
	}
	want := []fc.Value{fc.VarintValue(9), fc.VarintValue(1), fc.VarintValue(2), fc.VarintValue(4)}
	if !equalValues(nums, want) {
		t.Fatalf("field 3 order = %v, want %v", nums, want)
	}
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("mixed forms changed bytes: %x", f.Encode())
	}
}
