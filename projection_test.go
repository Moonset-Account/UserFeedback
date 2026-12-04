package framecodec_test

import (
	"bytes"
	"strings"
	"testing"

	fc "framecodec"
)

// TestExactEncodedBytesAfterEdit checks the strong byte contract: only the
// occurrence that carried the edited value is re-encoded; everything else in
// the output is the original byte span at its original position.
func TestExactEncodedBytesAfterEdit(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(2, 0, vint(9)...), // unknown
		occ(1, 0, vint(1)...),
		ld(4, []byte("payload")),
		ld(1, cat(vint(2), vint(8))),
		occ(2, 0, vint(1)...), // last visible, will be edited
		occ(3, 0, vint(42)...),
	)
	f := mustParse(t, s, data)
	if err := f.ReplaceLast(2, fc.EnumValue(5)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	want := cat(
		occ(2, 0, vint(9)...),
		occ(1, 0, vint(1)...),
		ld(4, []byte("payload")),
		ld(1, cat(vint(2), vint(8))),
		occ(2, 0, vint(5)...),
		occ(3, 0, vint(42)...),
	)
	if got := f.Encode(); !bytes.Equal(got, want) {
		t.Fatalf("encoded bytes:\n got %x\nwant %x", got, want)
	}

	// Deleting a known packed element re-encodes only that occurrence.
	if _, err := f.DeleteKnown(1); err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	want = cat(
		occ(2, 0, vint(9)...),
		ld(4, []byte("payload")),
		ld(1, vint(8)),
		occ(2, 0, vint(5)...),
		occ(3, 0, vint(42)...),
	)
	// Field 1's first unpacked visible value and the packed visible 2 are
	// gone, leaving the unknown 8 in a still-packed occurrence at its slot.
	if got := f.Encode(); !bytes.Equal(got, want) {
		t.Fatalf("encoded bytes after delete:\n got %x\nwant %x", got, want)
	}
}

// TestUnknownPositionsSurviveDelete checks that unknown values keep their
// logical slot relative to neighbours when all known values are removed.
func TestUnknownPositionsSurviveDelete(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(1, 0, vint(6)...), // unknown at head
		occ(1, 0, vint(1)...),
		ld(4, []byte("m")),
		occ(1, 0, vint(7)...), // unknown at tail
		occ(1, 0, vint(2)...),
		occ(1, 0, vint(8)...), // unknown at tail after known
	)
	f := mustParse(t, s, data)
	removed, err := f.DeleteKnown(1)
	if err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	if removed != 2 {
		t.Fatalf("removed = %d, want 2", removed)
	}
	items := f.Items()
	want := []fc.Item{
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(6), Recognized: false},
		{Number: 4, Kind: fc.KindBytes, Value: fc.BytesValue([]byte("m")), Recognized: true},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(7), Recognized: false},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(8), Recognized: false},
	}
	assertItems(t, items, want)
	if _, ok := f.LegacyValue(1); ok {
		t.Fatalf("legacy view still shows deleted field 1")
	}
	g, err := s.Parse(f.Encode())
	if err != nil {
		t.Fatalf("reparse: %v", err)
	}
	assertItems(t, g.Items(), want)
}

// TestPackedUnknownEdgesKeepPacked checks that an occurrence stays packed and
// keeps its unknown elements at both edges when known elements are removed.
func TestPackedUnknownEdgesKeepPacked(t *testing.T) {
	s := editSchema(t)
	data := cat(occ(1, 0, vint(1)...), ld(1, cat(vint(9), vint(2), vint(3), vint(8))))
	f := mustParse(t, s, data)
	if _, err := f.DeleteKnown(1); err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	items := f.ItemsFor(1)
	if len(items) != 2 {
		t.Fatalf("items = %v", items)
	}
	for i := range items {
		if !items[i].Packed || items[i].Recognized {
			t.Fatalf("item %d = %+v, want packed and unrecognised", i, items[i])
		}
	}
	if v, _ := items[0].Value.Enum(); v != 9 {
		t.Fatalf("first unknown = %d", v)
	}
	if v, _ := items[1].Value.Enum(); v != 8 {
		t.Fatalf("second unknown = %d", v)
	}
}

func TestVisibleItems(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(1, 0, vint(1)...),
		occ(1, 0, vint(9)...),
		occ(2, 0, vint(7)...),
		ld(1, cat(vint(2), vint(8), vint(3))),
	)
	f := mustParse(t, s, data)
	vis := f.VisibleItems()
	var nums []int
	for _, it := range vis {
		nums = append(nums, it.Number)
	}
	wantNums := []int{1, 1, 1}
	if len(nums) != len(wantNums) {
		t.Fatalf("VisibleItems numbers = %v", nums)
	}
	var vals []fc.Value
	for _, it := range vis {
		if it.Number == 1 {
			vals = append(vals, it.Value)
		}
	}
	if !equalValues(vals, []fc.Value{fc.EnumValue(1), fc.EnumValue(2), fc.EnumValue(3)}) {
		t.Fatalf("visible field 1 values = %v", vals)
	}
}

func TestLegacyProjectionIdempotent(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(2, 0, vint(6)...),
		occ(2, 0, vint(2)...),
		occ(2, 0, vint(7)...),
		ld(1, cat(vint(1), vint(9), vint(2))),
		occ(1, 0, vint(8)...),
	)
	f := mustParse(t, s, data)
	legacy := f.LegacyBytes()
	g, err := s.Parse(legacy)
	if err != nil {
		t.Fatalf("parse legacy bytes: %v", err)
	}
	if !bytes.Equal(g.LegacyBytes(), legacy) {
		t.Fatalf("legacy projection not idempotent")
	}
	// Legacy view of the legacy bytes equals legacy view of the original.
	assertItems(t, g.LegacyView(), f.LegacyView())
	// Singular projection keeps the one visible value at its original slot
	// relative to repeated field values.
	if v, ok := f.LegacyValue(2); !ok {
		t.Fatalf("legacy singular value missing")
	} else if n, _ := v.Enum(); n != 2 {
		t.Fatalf("legacy singular value = %d, want 2", n)
	}
	if v, _ := g.LegacyValue(2); v.Equal(fc.EnumValue(2)) == false {
		t.Fatalf("legacy singular value changed across projection")
	}
}

func TestRepeatEditKeepsOtherEdits(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(1, 0, vint(1)...),
		occ(1, 0, vint(2)...),
		occ(2, 0, vint(3)...),
	)
	f := mustParse(t, s, data)
	if err := f.ReplaceLast(1, fc.EnumValue(5)); err != nil {
		t.Fatalf("edit field 1: %v", err)
	}
	if err := f.ReplaceLast(2, fc.EnumValue(4)); err != nil {
		t.Fatalf("edit field 2: %v", err)
	}
	g, err := s.Parse(f.Encode())
	if err != nil {
		t.Fatalf("reparse: %v", err)
	}
	assertItems(t, g.Items(), []fc.Item{
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(1), Recognized: true},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(5), Recognized: true},
		{Number: 2, Kind: fc.KindEnum, Value: fc.EnumValue(4), Recognized: true},
	})
}

func TestSchemaFieldsEnumCopy(t *testing.T) {
	s := mustSchema(t, fc.FieldSpec{Number: 1, Kind: fc.KindEnum, Enum: []int64{1, 2}})
	fields := s.Fields()
	fields[0].Enum[0] = 99
	f := mustParse(t, s, cat(occ(1, 0, vint(1)...)))
	if !f.Items()[0].Recognized {
		t.Fatalf("schema enum mutated through Fields() copy")
	}
	sp, _ := s.Field(1)
	sp.Enum[0] = 99
	f2 := mustParse(t, s, cat(occ(1, 0, vint(1)...)))
	if !f2.Items()[0].Recognized {
		t.Fatalf("schema enum mutated through Field() copy")
	}

	// An explicit empty set recognises nothing; a nil set recognises
	// everything. Copying must not collapse one into the other.
	empty := mustSchema(t, fc.FieldSpec{Number: 1, Kind: fc.KindEnum, Enum: []int64{}})
	if sp, _ := empty.Field(1); sp.Enum == nil {
		t.Fatalf("explicit empty enum set became nil through Field()")
	}
	f3 := mustParse(t, empty, cat(occ(1, 0, vint(4)...)))
	if f3.Items()[0].Recognized {
		t.Fatalf("explicit empty enum set recognised a value")
	}
	fields3 := empty.Fields()
	if fields3[0].Enum == nil {
		t.Fatalf("explicit empty enum set became nil through Fields()")
	}
}

func TestEnumSetDoesNotAffectNonEnumFields(t *testing.T) {
	// Declaring enum numbers on a non-enum field is rejected at schema
	// construction rather than silently ignored.
	if _, err := fc.NewSchema(
		fc.FieldSpec{Number: 1, Kind: fc.KindVarint, Enum: []int64{1}},
	); err == nil {
		t.Fatalf("NewSchema accepted enum set on a varint field")
	}
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Kind: fc.KindVarint},
		fc.FieldSpec{Number: 2, Kind: fc.KindBytes},
	)
	f := mustParse(t, s, cat(occ(1, 0, vint(5)...), ld(2, []byte("x"))))
	for _, it := range f.Items() {
		if !it.Recognized {
			t.Fatalf("non-enum value %v marked unrecognised", it.Value)
		}
	}
	if err := f.ReplaceLast(1, fc.VarintValue(7)); err != nil {
		t.Fatalf("ReplaceLast on varint: %v", err)
	}
}

func TestFormatUsesWireOrder(t *testing.T) {
	s := testSchema(t)
	data := cat(
		occ(2, 0, vint(1)...),
		occ(1, 0, vint(3)...),
		occ(2, 0, vint(9)...),
	)
	f := mustParse(t, s, data)
	lines := strings.Split(strings.TrimSuffix(f.Format(), "\n"), "\n")
	want := []string{"mode=1", "tags=3", "mode=9?"}
	if len(lines) != len(want) {
		t.Fatalf("Format = %q", f.Format())
	}
	for i := range want {
		if lines[i] != want[i] {
			t.Fatalf("line %d = %q, want %q", i, lines[i], want[i])
		}
	}
}
