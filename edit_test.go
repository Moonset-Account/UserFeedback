package framecodec_test

import (
	"bytes"
	"testing"

	fc "framecodec"
)

// editSchema is a relay-side schema: the relay understands enum numbers 1..5
// for field 1 (repeated) and field 2 (singular by legacy declaration), while
// the sender may emit 6..9 as well.
func editSchema(t *testing.T) *fc.Schema {
	return mustSchema(t,
		fc.FieldSpec{Number: 1, Name: "seq", Kind: fc.KindEnum, Repeated: true, LegacyRepeated: true, Enum: []int64{1, 2, 3, 4, 5}},
		fc.FieldSpec{Number: 2, Name: "mode", Kind: fc.KindEnum, Enum: []int64{1, 2, 3, 4, 5}},
		fc.FieldSpec{Number: 3, Name: "count", Kind: fc.KindVarint, Repeated: true},
		fc.FieldSpec{Number: 4, Name: "blob", Kind: fc.KindBytes},
	)
}

func TestReplaceLastSingularKeepsUnknownAtPosition(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(1, 0, vint(1)...),
		occ(2, 0, vint(9)...), // unknown first
		ld(4, []byte("x")),
		occ(2, 0, vint(2)...), // last visible: 2
		occ(2, 0, vint(8)...), // trailing unknown
		occ(1, 0, vint(3)...),
	)
	f := mustParse(t, s, data)

	if err := f.ReplaceLast(2, fc.EnumValue(4)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	if !bytes.Equal(f.RawFieldBytes(1), cat(occ(1, 0, vint(1)...), occ(1, 0, vint(3)...))) {
		t.Fatalf("unrelated field bytes changed: %x", f.RawFieldBytes(1))
	}
	if !bytes.Equal(f.RawFieldBytes(4), ld(4, []byte("x"))) {
		t.Fatalf("bytes field changed: %x", f.RawFieldBytes(4))
	}

	items := f.Items()
	want := []fc.Item{
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(1), Recognized: true},
		{Number: 2, Kind: fc.KindEnum, Value: fc.EnumValue(9), Recognized: false},
		{Number: 4, Kind: fc.KindBytes, Value: fc.BytesValue([]byte("x")), Recognized: true},
		{Number: 2, Kind: fc.KindEnum, Value: fc.EnumValue(4), Recognized: true},
		{Number: 2, Kind: fc.KindEnum, Value: fc.EnumValue(8), Recognized: false},
		{Number: 1, Kind: fc.KindEnum, Value: fc.EnumValue(3), Recognized: true},
	}
	assertItems(t, items, want)

	// Unknown values stay in their logical slots, so the new-side sequence is
	// preserved around them.
	if v, ok := f.LegacyValue(2); !ok {
		t.Fatalf("no legacy mode value")
	} else if n, _ := v.Enum(); n != 4 {
		t.Fatalf("legacy mode = %d, want 4", n)
	}

	// Reparse the encoded frame: unknown values must still be present.
	out := f.Encode()
	g, err := s.Parse(out)
	if err != nil {
		t.Fatalf("reparse: %v", err)
	}
	assertItems(t, g.Items(), want)

	// Untouched occurrences keep their raw span byte for byte.
	if !bytes.Equal(g.RawFieldBytes(1), f.RawFieldBytes(1)) {
		t.Fatalf("field 1 bytes changed on reparse")
	}
	if !bytes.Equal(g.RawFieldBytes(4), f.RawFieldBytes(4)) {
		t.Fatalf("field 4 bytes changed on reparse")
	}
}

func TestReplaceLastPackedElementInPlace(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(2, 0, vint(1)...),
		ld(1, cat(vint(1), vint(9), vint(2), vint(8))),
		occ(1, 0, vint(3)...),
		occ(2, 0, vint(5)...),
	)
	f := mustParse(t, s, data)
	if err := f.ReplaceLast(1, fc.EnumValue(4)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	items := f.ItemsFor(1)
	want := []fc.Value{fc.EnumValue(1), fc.EnumValue(9), fc.EnumValue(2), fc.EnumValue(8), fc.EnumValue(4)}
	if !equalValues(valueList(items), want) {
		t.Fatalf("field 1 = %v, want %v", items, want)
	}
	// The last visible was the unpacked 3 after the packed block.
	if err := f.ReplaceLast(1, fc.EnumValue(5)); err != nil {
		t.Fatalf("second ReplaceLast: %v", err)
	}
	got := f.ItemsFor(1)
	if v, _ := got[4].Value.Enum(); v != 5 {
		t.Fatalf("last element = %d, want 5", v)
	}
	g, err := s.Parse(f.Encode())
	if err != nil {
		t.Fatalf("reparse: %v", err)
	}
	assertItems(t, g.Items(), f.Items())

	// Legacy projection: repeated keeps all visible in order.
	var legacy []fc.Value
	for _, it := range f.LegacyView() {
		if it.Number == 1 {
			legacy = append(legacy, it.Value)
		}
	}
	wantLegacy := []fc.Value{fc.EnumValue(1), fc.EnumValue(2), fc.EnumValue(5)}
	if !equalValues(legacy, wantLegacy) {
		t.Fatalf("legacy field 1 = %v, want %v", legacy, wantLegacy)
	}
}

func TestReplaceLastInsidePackedOnly(t *testing.T) {
	s := editSchema(t)
	data := ld(1, cat(vint(1), vint(2), vint(9), vint(3)))
	f := mustParse(t, s, data)
	if err := f.ReplaceLast(1, fc.EnumValue(4)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	items := f.ItemsFor(1)
	want := []fc.Value{fc.EnumValue(1), fc.EnumValue(2), fc.EnumValue(9), fc.EnumValue(4)}
	if !equalValues(valueList(items), want) {
		t.Fatalf("field 1 = %v, want %v", items, want)
	}
	if !items[3].Packed {
		t.Fatalf("replaced element left packed representation")
	}
	// Packed form is preserved in the encoding.
	g, err := s.Parse(f.Encode())
	if err != nil {
		t.Fatalf("reparse: %v", err)
	}
	if g.ItemsFor(1)[3].Number != 1 || !g.ItemsFor(1)[3].Packed {
		t.Fatalf("packed form not retained after edit")
	}
}

func TestReplaceLastNoVisibleValue(t *testing.T) {
	s := editSchema(t)
	data := cat(occ(1, 0, vint(9)...), occ(1, 0, vint(8)...))
	f := mustParse(t, s, data)
	if err := f.ReplaceLast(1, fc.EnumValue(1)); err == nil {
		t.Fatalf("ReplaceLast succeeded with only unknown values")
	}
	if err := f.ReplaceLast(99, fc.EnumValue(1)); err == nil {
		t.Fatalf("ReplaceLast succeeded for undeclared field")
	}
	if err := f.ReplaceLast(1, fc.VarintValue(1)); err == nil {
		t.Fatalf("ReplaceLast accepted wrong kind")
	}
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("failed edits mutated bytes: %x", f.Encode())
	}
}

func TestDeleteKnownSingularAndPacked(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(2, 0, vint(1)...),
		occ(2, 0, vint(9)...),
		occ(2, 0, vint(2)...),
		occ(2, 0, vint(7)...),
		ld(4, []byte("keep")),
		ld(1, cat(vint(1), vint(9), vint(2), vint(8), vint(3))),
		occ(1, 0, vint(4)...),
		occ(3, 0, vint(11)...),
	)
	f := mustParse(t, s, data)
	removed, err := f.DeleteKnown(2)
	if err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	if removed != 2 {
		t.Fatalf("removed field 2 = %d, want 2", removed)
	}
	var kept []fc.Value
	for _, it := range f.ItemsFor(2) {
		kept = append(kept, it.Value)
	}
	if !equalValues(kept, []fc.Value{fc.EnumValue(9), fc.EnumValue(7)}) {
		t.Fatalf("surviving field 2 values = %v", kept)
	}
	if _, ok := f.LegacyValue(2); ok {
		t.Fatalf("legacy field 2 still visible")
	}
	if !bytes.Equal(f.RawFieldBytes(4), ld(4, []byte("keep"))) {
		t.Fatalf("field 4 bytes changed by field 2 deletion")
	}
	if !bytes.Equal(f.RawFieldBytes(3), occ(3, 0, vint(11)...)) {
		t.Fatalf("field 3 bytes changed")
	}

	removed, err = f.DeleteKnown(1)
	if err != nil {
		t.Fatalf("DeleteKnown field 1: %v", err)
	}
	if removed != 4 {
		t.Fatalf("removed field 1 = %d, want 4", removed)
	}
	var left1 []fc.Value
	for _, it := range f.ItemsFor(1) {
		left1 = append(left1, it.Value)
	}
	if !equalValues(left1, []fc.Value{fc.EnumValue(9), fc.EnumValue(8)}) {
		t.Fatalf("surviving field 1 = %v", left1)
	}
	// The packed occurrence shrank but stayed packed.
	last := f.Items()
	var sawPacked bool
	for _, it := range last {
		if it.Number == 1 && it.Packed {
			sawPacked = true
		}
	}
	if !sawPacked {
		t.Fatalf("known-deleted packed occurrence lost packed form")
	}
	if !bytes.Equal(f.RawFieldBytes(3), occ(3, 0, vint(11)...)) {
		t.Fatalf("field 3 bytes changed by field 1 deletion")
	}

	g, err := s.Parse(f.Encode())
	if err != nil {
		t.Fatalf("reparse: %v", err)
	}
	assertItems(t, g.Items(), f.Items())
	if !bytes.Equal(g.RawFieldBytes(3), f.RawFieldBytes(3)) ||
		!bytes.Equal(g.RawFieldBytes(4), f.RawFieldBytes(4)) {
		t.Fatalf("unedited field bytes not preserved after delete round trip")
	}
}

func TestDeleteKnownRemovesWholeOccurrences(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(1, 0, vint(1)...),
		occ(2, 0, vint(3)...),
		occ(1, 0, vint(2)...),
		occ(2, 0, vint(5)...),
		occ(2, 0, vint(9)...),
	)
	f := mustParse(t, s, data)
	n, err := f.DeleteKnown(1)
	if err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	if n != 2 {
		t.Fatalf("deleted %d, want 2", n)
	}
	if len(f.ItemsFor(1)) != 0 {
		t.Fatalf("field 1 not fully deleted: %v", f.ItemsFor(1))
	}
	if len(f.ItemsFor(2)) != 3 {
		t.Fatalf("field 2 changed: %v", f.ItemsFor(2))
	}
	n, err = f.DeleteKnown(2)
	if err != nil {
		t.Fatalf("DeleteKnown field 2: %v", err)
	}
	if n != 2 {
		t.Fatalf("field 2 deleted %d, want 2", n)
	}
	got := f.Items()
	if len(got) != 1 || got[0].Number != 2 {
		t.Fatalf("remaining items = %v", got)
	}
	if v, _ := got[0].Value.Enum(); v != 9 {
		t.Fatalf("remaining unknown = %d, want 9", v)
	}
	if _, ok := f.LegacyValue(2); ok {
		t.Fatalf("legacy view still shows field 2")
	}
}

func TestDeleteKnownValuesMulti(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(1, 0, vint(1)...),
		occ(2, 0, vint(2)...),
		occ(3, 0, vint(5)...),
		ld(4, []byte("keep")),
	)
	f := mustParse(t, s, data)
	n, err := f.DeleteKnownValues(1, 3)
	if err != nil {
		t.Fatalf("DeleteKnownValues: %v", err)
	}
	if n != 2 {
		t.Fatalf("removed %d, want 2", n)
	}
	if len(f.ItemsFor(2)) != 1 || len(f.ItemsFor(4)) != 1 {
		t.Fatalf("untargeted fields changed: %v", f.Items())
	}
	if len(f.ItemsFor(1)) != 0 || len(f.ItemsFor(3)) != 0 {
		t.Fatalf("targeted fields remain: %v", f.Items())
	}

	// Batch validation happens before any mutation.
	removed, err := f.DeleteKnownValues(42, 2)
	if err == nil {
		t.Fatalf("undeclared field accepted in batch")
	}
	if removed != 0 || len(f.ItemsFor(2)) != 1 {
		t.Fatalf("failed batch mutated frame: %v", f.Items())
	}
}

func TestSingleValueOverridesAllUnknownsInLegacy(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(2, 0, vint(1)...),
		occ(2, 0, vint(9)...),
		occ(2, 0, vint(2)...),
		occ(2, 0, vint(8)...),
		occ(2, 0, vint(3)...),
		occ(2, 0, vint(7)...),
	)
	f := mustParse(t, s, data)
	v, ok := f.LegacyValue(2)
	if !ok {
		t.Fatalf("no legacy value")
	}
	if n, _ := v.Enum(); n != 3 {
		t.Fatalf("legacy value = %d, want last visible 3", n)
	}
	legacy := f.LegacyView()
	if len(legacy) != 1 || legacy[0].Number != 2 {
		t.Fatalf("legacy view = %v", legacy)
	}
	// Legacy bytes re-decode to the same single value.
	g, err := s.Parse(f.LegacyBytes())
	if err != nil {
		t.Fatalf("parse LegacyBytes: %v", err)
	}
	if len(g.Items()) != 1 {
		t.Fatalf("legacy bytes decoded to %v", g.Items())
	}
	if n, _ := g.Items()[0].Value.Enum(); n != 3 {
		t.Fatalf("legacy bytes value = %d", n)
	}
}

func TestReplaceLastOlderViewMoves(t *testing.T) {
	s := editSchema(t)
	data := cat(
		occ(2, 0, vint(1)...),
		occ(2, 0, vint(9)...),
		occ(2, 0, vint(2)...),
	)
	f := mustParse(t, s, data)
	if v, ok := f.LegacyValue(2); !ok {
		t.Fatalf("pre-edit legacy value missing")
	} else if n, _ := v.Enum(); n != 2 {
		t.Fatalf("pre-edit legacy value = %d, want 2", n)
	}
	if err := f.ReplaceLast(2, fc.EnumValue(5)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	if v, ok := f.LegacyValue(2); !ok {
		t.Fatalf("post-edit legacy value missing")
	} else if n, _ := v.Enum(); n != 5 {
		t.Fatalf("post-edit legacy value = %d, want 5", n)
	}
	if !bytes.Equal(f.RawFieldBytes(3), nil) {
		t.Fatalf("unexpected field 3 bytes")
	}
}

func TestAppendAndProgrammaticBuild(t *testing.T) {
	s := editSchema(t)
	f := fc.NewFrame(s)
	if err := f.Append(4, fc.BytesValue([]byte("z"))); err != nil {
		t.Fatalf("Append: %v", err)
	}
	if err := f.Append(1, fc.EnumValue(2)); err != nil {
		t.Fatalf("Append: %v", err)
	}
	if err := f.Append(1, fc.EnumValue(9)); err != nil {
		t.Fatalf("Append: %v", err)
	}
	if err := f.Append(2, fc.EnumValue(3)); err != nil {
		t.Fatalf("Append: %v", err)
	}
	if err := f.Append(2, fc.EnumValue(4)); err == nil {
		t.Fatalf("Append accepted second singular value")
	}
	out := f.Encode()
	g, err := s.Parse(out)
	if err != nil {
		t.Fatalf("parse built frame: %v", err)
	}
	assertItems(t, g.Items(), f.Items())
	if !bytes.Equal(f.Encode(), g.Encode()) {
		t.Fatalf("built frame not stable")
	}
}

func TestEditedReport(t *testing.T) {
	s := editSchema(t)
	data := cat(occ(1, 0, vint(1)...), occ(2, 0, vint(2)...))
	f := mustParse(t, s, data)
	if f.Edited(1) || f.Edited(2) {
		t.Fatalf("fresh frame reports edits")
	}
	if !f.HasField(1) || !f.HasField(2) || f.HasField(4) {
		t.Fatalf("HasField = %v %v %v", f.HasField(1), f.HasField(2), f.HasField(4))
	}
	if err := f.ReplaceLast(1, fc.EnumValue(2)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	if !f.Edited(1) || f.Edited(2) {
		t.Fatalf("Edited flags = %v, %v", f.Edited(1), f.Edited(2))
	}
	if _, err := f.DeleteKnown(2); err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	if !f.Edited(2) {
		t.Fatalf("Edited(2) false after delete")
	}
	if f.HasField(2) {
		t.Fatalf("HasField(2) true after delete")
	}
}

func TestCloneIsolation(t *testing.T) {
	s := editSchema(t)
	data := cat(occ(1, 0, vint(1)...), ld(4, []byte("abc")))
	f := mustParse(t, s, data)
	c := f.Clone()
	if err := c.ReplaceLast(1, fc.EnumValue(5)); err != nil {
		t.Fatalf("ReplaceLast on clone: %v", err)
	}
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("edit on clone leaked into original: %x", f.Encode())
	}
	before := c.Encode()
	items := c.ItemsFor(4)
	items[0].Value = fc.BytesValue([]byte("mutated"))
	if !bytes.Equal(c.Encode(), before) {
		t.Fatalf("mutating item copy affected frame encoding")
	}
}

func assertItems(t *testing.T, got, want []fc.Item) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("item count = %d, want %d\n got %v\nwant %v", len(got), len(want), got, want)
	}
	for i := range want {
		if got[i].Number != want[i].Number || got[i].Kind != want[i].Kind ||
			got[i].Packed != want[i].Packed || got[i].Recognized != want[i].Recognized ||
			!got[i].Value.Equal(want[i].Value) {
			t.Fatalf("item[%d] = %+v, want %+v", i, got[i], want[i])
		}
	}
}
