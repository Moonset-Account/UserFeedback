package framecodec_test

import (
	"bytes"
	"testing"

	fc "framecodec"
)

// TestNewRepeatedOldSingular captures the central asymmetry: the newer side
// declares a field repeated and packed-capable, while the older side declares
// the same number singular. The newer side must see every element in order;
// the older side must see exactly the last visible one, at its original slot.
func TestNewRepeatedOldSingular(t *testing.T) {
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Name: "evt", Kind: fc.KindEnum, Repeated: true, Enum: []int64{1, 2, 3}},
		fc.FieldSpec{Number: 2, Name: "blob", Kind: fc.KindBytes},
	)
	data := cat(
		ld(1, cat(vint(1), vint(9), vint(2))),
		ld(2, []byte("between")),
		occ(1, 0, vint(7)...),
		occ(1, 0, vint(3)...),
	)
	f := mustParse(t, s, data)

	// Newer per-item sequence: all four visible plus two unknown, in order.
	newSeq := []fc.Value{fc.EnumValue(1), fc.EnumValue(9), fc.EnumValue(2), fc.EnumValue(7), fc.EnumValue(3)}
	if !equalValues(valueList(f.ItemsFor(1)), newSeq) {
		t.Fatalf("newer sequence = %v, want %v", f.ItemsFor(1), newSeq)
	}
	if len(f.VisibleItems()) != 4 {
		t.Fatalf("visible items = %d, want 4 (3 field 1 values + blob)", len(f.VisibleItems()))
	}

	// Older view: only the last visible value, in its slot after the blob.
	legacy := f.LegacyView()
	idx := -1
	for i, it := range legacy {
		if it.Number == 1 {
			idx = i
		}
	}
	if idx < 0 {
		t.Fatalf("legacy view = %v", legacy)
	}
	if len(legacy) != 2 {
		t.Fatalf("legacy view length = %d, want 2 (one field 1 + blob): %v", len(legacy), legacy)
	}
	if v, _ := legacy[idx].Value.Enum(); v != 3 {
		t.Fatalf("legacy field 1 = %d, want 3", v)
	}
	// Slot: the surviving value must come after the blob.
	if legacy[0].Number != 2 || legacy[1].Number != 1 {
		t.Fatalf("legacy order = %v, want blob then event", legacy)
	}

	// Replacement targets the last visible value (3) and writes it back in
	// place, leaving the unknown values around it untouched.
	if err := f.ReplaceLast(1, fc.EnumValue(2)); err != nil {
		t.Fatalf("ReplaceLast: %v", err)
	}
	g, err := s.Parse(f.Encode())
	if err != nil {
		t.Fatalf("reparse: %v", err)
	}
	var seq []fc.Value
	for _, it := range g.ItemsFor(1) {
		seq = append(seq, it.Value)
	}
	if !equalValues(seq, []fc.Value{fc.EnumValue(1), fc.EnumValue(9), fc.EnumValue(2), fc.EnumValue(7), fc.EnumValue(2)}) {
		t.Fatalf("edited sequence = %v", seq)
	}
	if v, ok := g.LegacyValue(1); !ok {
		t.Fatalf("older view lost the edited field")
	} else if n, _ := v.Enum(); n != 2 {
		t.Fatalf("older view = %d, want 2", n)
	}

	// Deleting the known values leaves only unknown ones, so the older side
	// sees no value at all, while the newer side still sees them.
	if _, err := f.DeleteKnown(1); err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	if _, ok := f.LegacyValue(1); ok {
		t.Fatalf("older view still shows field 1 after deletion")
	}
	left := f.ItemsFor(1)
	if len(left) != 2 {
		t.Fatalf("newer view = %v", left)
	}
	if v, _ := left[0].Value.Enum(); v != 9 {
		t.Fatalf("first survivor = %d, want 9", v)
	}
	if v, _ := left[1].Value.Enum(); v != 7 {
		t.Fatalf("second survivor = %d, want 7", v)
	}
}

// TestLegacyRepeatedNewerPackedKeepsAll checks the mirror declaration: the
// older side also declared the field repeated, so it sees all visible values.
func TestLegacyRepeatedNewerPackedKeepsAll(t *testing.T) {
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Kind: fc.KindEnum, Repeated: true, LegacyRepeated: true, Enum: []int64{1, 2, 3}},
	)
	data := cat(
		occ(1, 0, vint(2)...),
		ld(1, cat(vint(9), vint(1), vint(8), vint(3))),
	)
	f := mustParse(t, s, data)
	legacy := f.LegacyView()
	var vals []fc.Value
	for _, it := range legacy {
		vals = append(vals, it.Value)
	}
	if !equalValues(vals, []fc.Value{fc.EnumValue(2), fc.EnumValue(1), fc.EnumValue(3)}) {
		t.Fatalf("legacy repeated = %v", vals)
	}
	// The old side's serialised view must decode to the same thing.
	g, err := s.Parse(f.LegacyBytes())
	if err != nil {
		t.Fatalf("parse legacy bytes: %v", err)
	}
	if !equalValues(valueList(g.ItemsFor(1)), []fc.Value{fc.EnumValue(2), fc.EnumValue(1), fc.EnumValue(3)}) {
		t.Fatalf("legacy bytes changed the repeated sequence: %v", g.ItemsFor(1))
	}
	// Only the unknown values were dropped from the legacy projection.
	if !bytes.Equal(g.Encode(), f.LegacyBytes()) {
		t.Fatalf("legacy bytes not stable")
	}
}

func TestLegacyCardinalityValidation(t *testing.T) {
	if _, err := fc.NewSchema(fc.FieldSpec{
		Number: 1, Kind: fc.KindEnum, Repeated: false, LegacyRepeated: true,
	}); err == nil {
		t.Fatalf("schema accepted legacy-repeated field that is singular in the newer schema")
	}
}

// TestSingularFieldLastValueAcrossForms checks the "last value decides the
// older view" rule across packed and unpacked occurrences mixed with unknown
// values.
func TestSingularFieldLastValueAcrossForms(t *testing.T) {
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Kind: fc.KindEnum, Repeated: true, Enum: []int64{1, 2, 3}},
	)
	data := cat(
		occ(1, 0, vint(3)...),
		ld(1, cat(vint(9), vint(8))),
		occ(1, 0, vint(2)...),
		ld(1, cat(vint(7), vint(1))),
		occ(1, 0, vint(9)...),
	)
	f := mustParse(t, s, data)
	v, ok := f.LegacyValue(1)
	if !ok {
		t.Fatalf("no legacy value")
	}
	if n, _ := v.Enum(); n != 1 {
		t.Fatalf("legacy value = %d, want 1 (last visible)", n)
	}
	// It remains at the packed position, between the two trailing unknowns.
	legacy := f.LegacyView()
	if len(legacy) != 1 {
		t.Fatalf("legacy view = %v", legacy)
	}
	if !legacy[0].Packed {
		t.Fatalf("legacy value lost its packed origin")
	}
}
