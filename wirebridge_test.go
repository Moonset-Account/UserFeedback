package wirebridge

import (
	"bytes"
	"errors"
	"strconv"
	"strings"
	"testing"
)

// demoSchema is used by the whole suite: field 5 is a composite split into
// new fields 10/11/12, field 7 is renumbered to 9, and every other field is
// unknown. Old field 10 also exists in the message, so a carried unknown 10
// collides with mapped split component 10.
func demoSchema() *Schema {
	return &Schema{
		Renumbers: []Renumber{{From: 7, To: 9}},
		Splits: []Split{
			{From: 5, Into: []Num{10, 11, 12}, Sep: []byte("/")},
		},
	}
}

func assertRecords(t *testing.T, got []Record, want []Record) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("record count: got %d want %d\ngot:  %s\nwant: %s",
			len(got), len(want), showRecords(got), showRecords(want))
	}
	for i := range want {
		if got[i].Num != want[i].Num {
			t.Fatalf("record %d number: got %d want %d", i, got[i].Num, want[i].Num)
		}
		if !bytes.Equal(got[i].Value, want[i].Value) {
			t.Fatalf("record %d (field %d) value: got %q want %q", i, got[i].Num, got[i].Value, want[i].Value)
		}
	}
}

func showRecords(rs []Record) string {
	var b strings.Builder
	b.WriteByte('[')
	for i, r := range rs {
		if i > 0 {
			b.WriteString(", ")
		}
		b.WriteString(strconv.Itoa(int(r.Num)) + ":" + string(r.Value))
	}
	b.WriteByte(']')
	return b.String()
}

func showNew(rs []NewRecord) string {
	var b strings.Builder
	b.WriteByte('[')
	for i, r := range rs {
		if i > 0 {
			b.WriteString(", ")
		}
		src := "M"
		if r.Src == SourceCarried {
			src = "C"
		}
		b.WriteString(strconv.Itoa(int(r.Num)) + ":" + string(r.Value) + "/" + src)
	}
	b.WriteByte(']')
	return b.String()
}

func TestValidate(t *testing.T) {
	cases := []struct {
		name string
		s    Schema
	}{
		{"old source twice", Schema{Renumbers: []Renumber{{From: 1, To: 2}, {From: 1, To: 3}}}},
		{"new target twice", Schema{Renumbers: []Renumber{{From: 1, To: 2}, {From: 3, To: 2}}}},
		{"split and renumber share old", Schema{
			Renumbers: []Renumber{{From: 5, To: 6}},
			Splits:    []Split{{From: 5, Into: []Num{7, 8}, Sep: []byte("/")}},
		}},
		{"split and renumber share new", Schema{
			Renumbers: []Renumber{{From: 1, To: 7}},
			Splits:    []Split{{From: 5, Into: []Num{7, 8}, Sep: []byte("/")}},
		}},
		{"split single component", Schema{Splits: []Split{{From: 5, Into: []Num{6}, Sep: []byte("/")}}}},
		{"split empty separator", Schema{Splits: []Split{{From: 5, Into: []Num{6, 7}, Sep: nil}}}},
		{"split duplicate component", Schema{Splits: []Split{{From: 5, Into: []Num{6, 6}, Sep: []byte("/")}}}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if err := tc.s.Validate(); !errors.Is(err, ErrSchemaConflict) {
				t.Fatalf("want ErrSchemaConflict, got %v", err)
			}
		})
	}
	if err := demoSchema().Validate(); err != nil {
		t.Fatalf("demo schema should validate: %v", err)
	}
	var nilSchema *Schema
	if err := nilSchema.Validate(); !errors.Is(err, ErrSchemaConflict) {
		t.Fatalf("nil schema: want ErrSchemaConflict, got %v", err)
	}
}

func TestOldToNewMapsSplitRenumberAndCarriesUnknown(t *testing.T) {
	s := demoSchema()
	old := Message{Records: []Record{
		{Num: 1, Value: []byte("alpha")},
		{Num: 5, Value: []byte("a/b/c")},
		{Num: 10, Value: []byte("unknown-ten")},
		{Num: 7, Value: []byte("42")},
		{Num: 99, Value: []byte{0x00, 0xff}},
	}}
	got, err := s.OldToNew(old)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	want := []NewRecord{
		{Num: 1, Value: []byte("alpha"), Src: SourceCarried},
		{Num: 10, Value: []byte("a"), Src: SourceMapped},
		{Num: 11, Value: []byte("b"), Src: SourceMapped},
		{Num: 12, Value: []byte("c"), Src: SourceMapped},
		{Num: 10, Value: []byte("unknown-ten"), Src: SourceCarried},
		{Num: 9, Value: []byte("42"), Src: SourceMapped},
		{Num: 99, Value: []byte{0x00, 0xff}, Src: SourceCarried},
	}
	if len(got.Records) != len(want) {
		t.Fatalf("count: got %d want %d\ngot %s", len(got.Records), len(want), showNew(got.Records))
	}
	for i := range want {
		if got.Records[i].Num != want[i].Num || got.Records[i].Src != want[i].Src ||
			!bytes.Equal(got.Records[i].Value, want[i].Value) {
			t.Fatalf("record %d: got %d:%q/%d want %d:%q/%d (all: %s)",
				i, got.Records[i].Num, got.Records[i].Value, got.Records[i].Src,
				want[i].Num, want[i].Value, want[i].Src, showNew(got.Records))
		}
	}
}

func TestRoundTripIsByteExact(t *testing.T) {
	s := demoSchema()
	old := Message{Records: []Record{
		{Num: 1, Value: []byte("alpha")},
		{Num: 5, Value: []byte("a/b/c")},
		{Num: 10, Value: []byte("unknown-ten")},
		{Num: 7, Value: []byte("42")},
		{Num: 5, Value: []byte("x//z")}, // empty middle component and repeat of 5
		{Num: 3, Value: nil},
		{Num: 2, Value: []byte{}},
	}}
	mid, err := s.OldToNew(old)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	back, err := s.NewToOld(mid)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	assertRecords(t, back.Records, old.Records)
}

func TestRepeatedValuesKeepOrder(t *testing.T) {
	s := demoSchema()
	old := Message{Records: []Record{
		{Num: 7, Value: []byte("7a")},
		{Num: 7, Value: []byte("7b")},
		{Num: 7, Value: []byte("7c")},
		{Num: 5, Value: []byte("one/two/three")},
		{Num: 5, Value: []byte("four/five/six")},
		{Num: 10, Value: []byte("carried-a")},
		{Num: 10, Value: []byte("carried-b")},
	}}
	mid, err := s.OldToNew(old)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	// Three new-field-9 values in order, then two split occurrences in order.
	if got := string(mid.Records[0].Value) + "," + string(mid.Records[1].Value) + "," + string(mid.Records[2].Value); got != "7a,7b,7c" {
		t.Fatalf("renumbered order lost: %s", got)
	}
	back, err := s.NewToOld(mid)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	assertRecords(t, back.Records, old.Records)
}

func TestRewriteOneSplitComponentChangesOnlyItsSlot(t *testing.T) {
	s := demoSchema()
	old := Message{Records: []Record{
		{Num: 1, Value: []byte("alpha")},
		{Num: 5, Value: []byte("a/b/c")},
		{Num: 10, Value: []byte("unknown-ten")},
		{Num: 7, Value: []byte("42")},
	}}
	mid, err := s.OldToNew(old)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	// Record index 2 is new field 11, the middle component of old field 5.
	rewritten, err := mid.WithValueAt(2, []byte("B"))
	if err != nil {
		t.Fatalf("WithValueAt: %v", err)
	}
	back, err := s.NewToOld(rewritten)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	assertRecords(t, back.Records, []Record{
		{Num: 1, Value: []byte("alpha")},
		{Num: 5, Value: []byte("a/B/c")}, // only the middle slot changed
		{Num: 10, Value: []byte("unknown-ten")},
		{Num: 7, Value: []byte("42")},
	})
}

func TestRewriteRenumberedAndCarriedRecords(t *testing.T) {
	s := demoSchema()
	mid, err := s.OldToNew(Message{Records: []Record{
		{Num: 7, Value: []byte("42")},
		{Num: 1, Value: []byte("alpha")},
	}})
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	// index 0 -> new field 9 (from old 7); index 1 -> carried old 1.
	mid, err = mid.WithValueAt(0, []byte("43"))
	if err != nil {
		t.Fatalf("WithValueAt 0: %v", err)
	}
	mid, err = mid.WithValueAt(1, []byte("ALPHA"))
	if err != nil {
		t.Fatalf("WithValueAt 1: %v", err)
	}
	back, err := s.NewToOld(mid)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	assertRecords(t, back.Records, []Record{
		{Num: 7, Value: []byte("43")},
		{Num: 1, Value: []byte("ALPHA")},
	})
}

func TestRewriteParkedSplitOccurrenceAfterWholeRoundTrip(t *testing.T) {
	// Rewrite a component of the *second* occurrence of old field 5 and confirm
	// pairing is by occurrence index, not by first-come matching.
	s := demoSchema()
	old := Message{Records: []Record{
		{Num: 5, Value: []byte("one/two/three")},
		{Num: 7, Value: []byte("x")},
		{Num: 5, Value: []byte("four/five/six")},
	}}
	mid, err := s.OldToNew(old)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	// Records: 10:one, 11:two, 12:three, 9:x, 10:four, 11:five, 12:six.
	// Change the second occurrence's middle component (index 5).
	mid, err = mid.WithValueAt(5, []byte("FIVE"))
	if err != nil {
		t.Fatalf("WithValueAt: %v", err)
	}
	back, err := s.NewToOld(mid)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	assertRecords(t, back.Records, []Record{
		{Num: 5, Value: []byte("one/two/three")},
		{Num: 7, Value: []byte("x")},
		{Num: 5, Value: []byte("four/FIVE/six")},
	})
}

func TestFlatRejectsUnknownFieldOccupyingMappedNumber(t *testing.T) {
	s := demoSchema()
	mid, err := s.OldToNew(Message{Records: []Record{
		{Num: 5, Value: []byte("a/b/c")},
		{Num: 10, Value: []byte("unknown-ten")},
	}})
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	if _, err := mid.Flat(); !errors.Is(err, ErrSourceCollision) {
		t.Fatalf("want ErrSourceCollision, got %v", err)
	}
	if _, err := mid.Flat(); err == nil {
		t.Fatal("flat view must not silently merge mapped and carried field 10")
	}
}

func TestFlatWithoutCollision(t *testing.T) {
	s := demoSchema()
	mid, err := s.OldToNew(Message{Records: []Record{
		{Num: 5, Value: []byte("a/b/c")},
		{Num: 7, Value: []byte("42")},
		{Num: 2, Value: []byte("free")},
	}})
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	flat, err := mid.Flat()
	if err != nil {
		t.Fatalf("Flat: %v", err)
	}
	assertRecords(t, flat, []Record{
		{Num: 10, Value: []byte("a")},
		{Num: 11, Value: []byte("b")},
		{Num: 12, Value: []byte("c")},
		{Num: 9, Value: []byte("42")},
		{Num: 2, Value: []byte("free")},
	})

	// Renumbered target colliding with a carried unknown field is also caught.
	mid2, err := s.OldToNew(Message{Records: []Record{
		{Num: 7, Value: []byte("42")},
		{Num: 9, Value: []byte("unknown-nine")},
	}})
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	if _, err := mid2.Flat(); !errors.Is(err, ErrSourceCollision) {
		t.Fatalf("want ErrSourceCollision for renumber target collision, got %v", err)
	}
}

func TestNewToOldRejectsUnpairedComponents(t *testing.T) {
	s := demoSchema()
	// Missing the 12 component.
	mid := NewMessage{Records: []NewRecord{
		{Num: 10, Value: []byte("a"), Src: SourceMapped},
		{Num: 11, Value: []byte("b"), Src: SourceMapped},
	}}
	if _, err := s.NewToOld(mid); !errors.Is(err, ErrUnpairedParts) {
		t.Fatalf("missing component: want ErrUnpairedParts, got %v", err)
	}

	// Second occurrence lacks its 12 component.
	mid = NewMessage{Records: []NewRecord{
		{Num: 10, Value: []byte("a"), Src: SourceMapped},
		{Num: 11, Value: []byte("b"), Src: SourceMapped},
		{Num: 12, Value: []byte("c"), Src: SourceMapped},
		{Num: 10, Value: []byte("d"), Src: SourceMapped},
		{Num: 11, Value: []byte("e"), Src: SourceMapped},
	}}
	if _, err := s.NewToOld(mid); !errors.Is(err, ErrUnpairedParts) {
		t.Fatalf("ragged occurrences: want ErrUnpairedParts, got %v", err)
	}

	// Extra ragged component beyond the first complete group.
	mid = NewMessage{Records: []NewRecord{
		{Num: 10, Value: []byte("a"), Src: SourceMapped},
		{Num: 11, Value: []byte("b"), Src: SourceMapped},
		{Num: 12, Value: []byte("c"), Src: SourceMapped},
		{Num: 12, Value: []byte("extra"), Src: SourceMapped},
	}}
	if _, err := s.NewToOld(mid); !errors.Is(err, ErrUnpairedParts) {
		t.Fatalf("extra component: want ErrUnpairedParts, got %v", err)
	}
}

func TestOldToNewRejectsMalformedComposite(t *testing.T) {
	s := demoSchema()
	_, err := s.OldToNew(Message{Records: []Record{{Num: 5, Value: []byte("a/b")}}})
	if !errors.Is(err, ErrMalformedComposite) {
		t.Fatalf("want ErrMalformedComposite, got %v", err)
	}
	_, err = s.OldToNew(Message{Records: []Record{{Num: 5, Value: []byte("a/b/c/d")}}})
	if !errors.Is(err, ErrMalformedComposite) {
		t.Fatalf("too many components: want ErrMalformedComposite, got %v", err)
	}
}

func TestNewToOldRejectsAmbiguousJoin(t *testing.T) {
	s := demoSchema()
	mid := NewMessage{Records: []NewRecord{
		{Num: 10, Value: []byte("a/b"), Src: SourceMapped},
		{Num: 11, Value: []byte("c"), Src: SourceMapped},
		{Num: 12, Value: []byte("d"), Src: SourceMapped},
	}}
	if _, err := s.NewToOld(mid); !errors.Is(err, ErrAmbiguousJoin) {
		t.Fatalf("want ErrAmbiguousJoin, got %v", err)
	}
}

func TestNewToOldRejectsUnknownMappedNumberAndBadSource(t *testing.T) {
	s := demoSchema()
	_, err := s.NewToOld(NewMessage{Records: []NewRecord{{Num: 4, Value: []byte("x"), Src: SourceMapped}}})
	if !errors.Is(err, ErrUnknownNewNumber) {
		t.Fatalf("unknown mapped number: want ErrUnknownNewNumber, got %v", err)
	}
	_, err = s.NewToOld(NewMessage{Records: []NewRecord{{Num: 1, Value: []byte("x"), Src: 0}}})
	if !errors.Is(err, ErrInvalidSource) {
		t.Fatalf("zero source: want ErrInvalidSource, got %v", err)
	}
	_, err = NewMessage{Records: []NewRecord{{Num: 1, Value: []byte("x"), Src: 0}}}.Flat()
	if !errors.Is(err, ErrInvalidSource) {
		t.Fatalf("flat zero source: want ErrInvalidSource, got %v", err)
	}
	if _, err := s.NewToOld(NewMessage{}); err != nil {
		t.Fatalf("empty message should be valid: %v", err)
	}
}

func TestCarriedFieldsAreNotMistakenForMappedOnReturn(t *testing.T) {
	// A carried old field whose number equals a renumber target must not be
	// folded back into the renumbered source when it returns, because the
	// carried bytes belong to a different field. Flat rejects this; the
	// tagged representation keeps them distinguishable.
	s := demoSchema()
	mid, err := s.OldToNew(Message{Records: []Record{
		{Num: 9, Value: []byte("unknown-nine")},
		{Num: 7, Value: []byte("42")},
	}})
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	back, err := s.NewToOld(mid)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	assertRecords(t, back.Records, []Record{
		{Num: 9, Value: []byte("unknown-nine")},
		{Num: 7, Value: []byte("42")},
	})
}

func TestWithValueAtBoundsAndImmutability(t *testing.T) {
	s := demoSchema()
	mid, err := s.OldToNew(Message{Records: []Record{{Num: 5, Value: []byte("a/b/c")}}})
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	if _, err := mid.WithValueAt(-1, nil); err == nil {
		t.Fatal("negative index must fail")
	}
	if _, err := mid.WithValueAt(3, nil); err == nil {
		t.Fatal("out-of-range index must fail")
	}
	rewritten, err := mid.WithValueAt(0, []byte("A"))
	if err != nil {
		t.Fatalf("WithValueAt: %v", err)
	}
	if string(rewritten.Records[0].Value) != "A" {
		t.Fatalf("rewritten value not applied: %q", rewritten.Records[0].Value)
	}
	if string(mid.Records[0].Value) != "a" {
		t.Fatalf("original mutated by WithValueAt: %q", mid.Records[0].Value)
	}
	// OldToNew must not alias caller slices.
	input := Message{Records: []Record{{Num: 2, Value: []byte("keep")}}}
	out, err := s.OldToNew(input)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	input.Records[0].Value[0] = 'X'
	if string(out.Records[0].Value) != "keep" {
		t.Fatalf("OldToNew aliased input bytes: %q", out.Records[0].Value)
	}
}

func TestMultiByteSeparator(t *testing.T) {
	s := &Schema{Splits: []Split{{From: 5, Into: []Num{6, 7}, Sep: []byte("::")}}}
	old := Message{Records: []Record{{Num: 5, Value: []byte("left::right")}}}
	mid, err := s.OldToNew(old)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	if string(mid.Records[0].Value) != "left" || string(mid.Records[1].Value) != "right" {
		t.Fatalf("multi-byte split wrong: %s", showNew(mid.Records))
	}
	back, err := s.NewToOld(mid)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	assertRecords(t, back.Records, old.Records)
}

// TestDemoThroughBothVersions walks one message through old -> new -> rewrite
// -> old and reports every field, so the per-field outcome is visible with
// `go test -run TestDemoThroughBothVersions -v`.
func TestDemoThroughBothVersions(t *testing.T) {
	s := demoSchema()
	old := Message{Records: []Record{
		{Num: 1, Value: []byte("alpha")},
		{Num: 5, Value: []byte("addr/line/city")},
		{Num: 10, Value: []byte("unknown-old-10")},
		{Num: 7, Value: []byte("42")},
		{Num: 5, Value: []byte("box//zone")},
	}}
	mid, err := s.OldToNew(old)
	if err != nil {
		t.Fatalf("OldToNew: %v", err)
	}
	t.Logf("old  -> %s", showRecords(old.Records))
	t.Logf("new  -> %s   (M=mapped, C=carried)", showNew(mid.Records))

	if _, err := mid.Flat(); err != nil {
		t.Logf("flat -> rejected: %v", err)
	}

	// New side rewrites the middle component of the first composite occurrence
	// (old field 5, new field 11; record index 2) and the renumbered field
	// (new field 9; record index 5).
	mid, err = mid.WithValueAt(2, []byte("LINE"))
	if err != nil {
		t.Fatalf("WithValueAt: %v", err)
	}
	mid, err = mid.WithValueAt(5, []byte("43"))
	if err != nil {
		t.Fatalf("WithValueAt: %v", err)
	}
	back, err := s.NewToOld(mid)
	if err != nil {
		t.Fatalf("NewToOld: %v", err)
	}
	t.Logf("back -> %s", showRecords(back.Records))

	assertRecords(t, back.Records, []Record{
		{Num: 1, Value: []byte("alpha")},
		{Num: 5, Value: []byte("addr/LINE/city")}, // only component 11 changed
		{Num: 10, Value: []byte("unknown-old-10")},
		{Num: 7, Value: []byte("43")},
		{Num: 5, Value: []byte("box//zone")},
	})
}
