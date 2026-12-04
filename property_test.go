package framecodec_test

import (
	"bytes"
	"fmt"
	"math/rand"
	"testing"

	fc "framecodec"
)

// buildFrame synthesises a random wire frame for schema s using only the
// schema's declared fields and both repeated representations.
func buildFrame(t *testing.T, r *rand.Rand, s *fc.Schema) []byte {
	t.Helper()
	var out []byte
	fields := s.Fields()
	n := r.Intn(12)
	for k := 0; k < n; k++ {
		sp := fields[r.Intn(len(fields))]
		wrap := func(payload []byte) []byte {
			switch sp.Kind {
			case fc.KindBytes:
				return ld(sp.Number, payload)
			default:
				return append(tag(sp.Number, wireTypeForKind(sp.Kind)), payload...)
			}
		}
		switch sp.Kind {
		case fc.KindVarint, fc.KindEnum:
			val := uint64(r.Intn(12))
			if sp.Kind == fc.KindEnum && r.Intn(3) == 0 {
				val = uint64(r.Intn(200)) // often unknown
			}
			if sp.Repeated && r.Intn(3) == 0 {
				m := r.Intn(4)
				var payload []byte
				for j := 0; j < m; j++ {
					payload = append(payload, vint(uint64(r.Intn(12)))...)
				}
				out = append(out, ld(sp.Number, payload)...)
			} else {
				out = append(out, wrap(vint(val))...)
			}
		case fc.KindFixed32:
			out = append(out, wrap(fixed32Bytes(r.Uint32()))...)
		case fc.KindFixed64:
			out = append(out, wrap(fixed64Bytes(r.Uint64()))...)
		case fc.KindBytes:
			b := make([]byte, r.Intn(5))
			r.Read(b)
			out = append(out, ld(sp.Number, b)...)
		}
	}
	return out
}

func wireTypeForKind(k fc.Kind) int {
	switch k {
	case fc.KindVarint, fc.KindEnum:
		return 0
	case fc.KindFixed32:
		return 5
	case fc.KindFixed64:
		return 1
	default:
		return 2
	}
}

func TestPropertyRoundTripAndProjection(t *testing.T) {
	s := testSchema(t)
	r := rand.New(rand.NewSource(20261205))
	for iter := 0; iter < 500; iter++ {
		data := buildFrame(t, r, s)
		f, err := s.Parse(data)
		if err != nil {
			t.Fatalf("iter %d: Parse(%x): %v", iter, data, err)
		}
		if got := f.Encode(); !bytes.Equal(got, data) {
			t.Fatalf("iter %d: encode changed bytes\n got %x\nwant %x", iter, got, data)
		}
		g, err := s.Parse(f.Encode())
		if err != nil {
			t.Fatalf("iter %d: reparse: %v", iter, err)
		}
		// New-side per-item sequence is stable across a round trip.
		assertItems(t, g.Items(), f.Items())

		// Legacy projection equals recognised values, with singular fields
		// reduced to their final visible value.
		wantLegacy := buildLegacy(t, s, f.Items())
		assertItems(t, f.LegacyView(), wantLegacy)

		// Legacy bytes re-project to the same view.
		l, err := s.Parse(f.LegacyBytes())
		if err != nil {
			t.Fatalf("iter %d: parse legacy bytes: %v", iter, err)
		}
		assertItems(t, l.LegacyView(), wantLegacy)
		if !bytes.Equal(l.LegacyBytes(), f.LegacyBytes()) {
			t.Fatalf("iter %d: legacy bytes not idempotent", iter)
		}

		// Every unedited field's raw bytes are preserved in the encoded frame.
		for _, sp := range s.Fields() {
			if f.Edited(sp.Number) {
				continue
			}
			if !bytes.Equal(g.RawFieldBytes(sp.Number), f.RawFieldBytes(sp.Number)) {
				t.Fatalf("iter %d: field %d raw bytes changed", iter, sp.Number)
			}
		}
	}
}

// buildLegacy independently computes the expected legacy projection from the
// raw item sequence.
func buildLegacy(t *testing.T, s *fc.Schema, items []fc.Item) []fc.Item {
	t.Helper()
	last := make(map[int]int)
	for i, it := range items {
		if !it.Recognized {
			continue
		}
		sp, _ := s.Field(it.Number)
		if sp.LegacyRepeated {
			continue
		}
		last[it.Number] = i
	}
	var out []fc.Item
	for i, it := range items {
		if !it.Recognized {
			continue
		}
		sp, _ := s.Field(it.Number)
		if sp.LegacyRepeated || last[it.Number] == i {
			out = append(out, it)
		}
	}
	return out
}

func TestPropertyEditInvariants(t *testing.T) {
	s := editSchema(t)
	r := rand.New(rand.NewSource(777))
	for iter := 0; iter < 200; iter++ {
		data := buildFrame(t, r, s)
		f, err := s.Parse(data)
		if err != nil {
			t.Fatalf("iter %d: parse: %v", iter, err)
		}
		before := f.Items()
		unknownBefore := len(before) - len(f.VisibleItems())

		sp := s.Fields()[r.Intn(len(s.Fields()))]
		var op error
		switch r.Intn(2) {
		case 0:
			switch sp.Kind {
			case fc.KindEnum:
				op = f.ReplaceLast(sp.Number, fc.EnumValue(int64(1+r.Intn(5))))
			case fc.KindVarint:
				op = f.ReplaceLast(sp.Number, fc.VarintValue(uint64(r.Intn(10))))
			case fc.KindBytes:
				op = f.ReplaceLast(sp.Number, fc.BytesValue([]byte("r")))
			case fc.KindFixed32:
				op = f.ReplaceLast(sp.Number, fc.Fixed32Value(r.Uint32()))
			}
		case 1:
			_, op = f.DeleteKnown(sp.Number)
		}
		if op == nil {
			continue // no visible value to edit
		}

		after := f.Items()
		unknownAfter := len(after) - len(f.VisibleItems())
		if unknownAfter != unknownBefore {
			t.Fatalf("iter %d: unknown values %d -> %d after edit", iter, unknownBefore, unknownAfter)
		}
		// Unknown values keep their relative order and exact values.
		assertUnknownSame(t, iter, before, after)

		g, err := s.Parse(f.Encode())
		if err != nil {
			t.Fatalf("iter %d: reparse edited: %v", iter, err)
		}
		assertItems(t, g.Items(), after)

		// Unrelated fields keep byte identity.
		editedSet := map[int]bool{sp.Number: true}
		for _, o := range s.Fields() {
			if editedSet[o.Number] {
				continue
			}
			if !bytes.Equal(g.RawFieldBytes(o.Number), f.RawFieldBytes(o.Number)) {
				t.Fatalf("iter %d: unrelated field %d bytes changed", iter, o.Number)
			}
		}
	}
}

func assertUnknownSame(t *testing.T, iter int, before, after []fc.Item) {
	t.Helper()
	var bu, au []fc.Item
	for _, it := range before {
		if !it.Recognized {
			bu = append(bu, it)
		}
	}
	for _, it := range after {
		if !it.Recognized {
			au = append(au, it)
		}
	}
	if len(bu) != len(au) {
		t.Fatalf("iter %d: unknown counts differ", iter)
	}
	for i := range bu {
		if bu[i].Number != au[i].Number || !bu[i].Value.Equal(au[i].Value) {
			t.Fatalf("iter %d: unknown[%d] changed from %v to %v", iter, i, bu[i], au[i])
		}
	}
}

func TestPackedSequenceAcrossForms(t *testing.T) {
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Kind: fc.KindVarint, Repeated: true, LegacyRepeated: true},
		fc.FieldSpec{Number: 2, Kind: fc.KindBytes},
	)
	data := cat(
		occ(1, 0, vint(1)...),
		ld(2, []byte("a")),
		ld(1, cat(vint(2), vint(3))),
		occ(1, 0, vint(4)...),
		ld(1, nil),
		ld(2, []byte("b")),
	)
	f, err := s.Parse(data)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if got := f.Encode(); !bytes.Equal(got, data) {
		t.Fatalf("form changes lost: %x", got)
	}
	if _, err := f.DeleteKnown(2); err != nil {
		t.Fatalf("DeleteKnown: %v", err)
	}
	// DeleteKnown on a non-enum field removes every element. The empty packed
	// block carried no elements, so it is not an element to delete and its
	// bytes survive untouched.
	removed, err := f.DeleteKnown(1)
	if err != nil {
		t.Fatalf("DeleteKnown field 1: %v", err)
	}
	if removed != 4 {
		t.Fatalf("removed %d, want 4", removed)
	}
	if got := f.Encode(); !bytes.Equal(got, ld(1, nil)) {
		t.Fatalf("empty packed block not preserved: %x", got)
	}
	if fmt.Sprint(f.Items()) != "[]" {
		t.Fatalf("delete left items: %v", f.Items())
	}
	if _, err := f.DeleteKnown(1); err != nil {
		t.Fatalf("second DeleteKnown: %v", err)
	}
	if got := f.Encode(); !bytes.Equal(got, ld(1, nil)) {
		t.Fatalf("second delete changed empty block: %x", got)
	}
}
