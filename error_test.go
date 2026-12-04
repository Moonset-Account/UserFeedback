package framecodec_test

import (
	"bytes"
	"errors"
	"strings"
	"testing"

	fc "framecodec"
)

func TestSchemaValidation(t *testing.T) {
	cases := []struct {
		name string
		spec fc.FieldSpec
	}{
		{"zero number", fc.FieldSpec{Number: 0, Kind: fc.KindVarint}},
		{"too large", fc.FieldSpec{Number: fc.MaxFieldNumber + 1, Kind: fc.KindVarint}},
		{"negative", fc.FieldSpec{Number: -1, Kind: fc.KindVarint}},
		{"bad kind", fc.FieldSpec{Number: 1, Kind: fc.Kind(200)}},
	}
	for _, c := range cases {
		if _, err := fc.NewSchema(c.spec); err == nil {
			t.Fatalf("%s: NewSchema accepted invalid spec", c.name)
		}
	}
	if _, err := fc.NewSchema(
		fc.FieldSpec{Number: 1, Kind: fc.KindVarint},
		fc.FieldSpec{Number: 1, Kind: fc.KindBytes},
	); err == nil || !strings.Contains(err.Error(), "duplicate") {
		t.Fatalf("duplicate field number not rejected: %v", err)
	}
	s, err := fc.NewSchema(fc.FieldSpec{Number: 1, Kind: fc.KindVarint})
	if err != nil {
		t.Fatalf("valid schema rejected: %v", err)
	}
	fields := s.Fields()
	fields[0].Number = 99
	if got, _ := s.Field(1); got.Number != 1 {
		t.Fatalf("mutating Fields() result altered schema")
	}
	if _, ok := s.Field(99); ok {
		t.Fatalf("schema mutated through Fields() copy")
	}
}

func TestParseErrors(t *testing.T) {
	s := mustSchema(t,
		fc.FieldSpec{Number: 1, Kind: fc.KindEnum, Enum: []int64{1}},
		fc.FieldSpec{Number: 2, Kind: fc.KindBytes},
		fc.FieldSpec{Number: 3, Kind: fc.KindFixed32},
		fc.FieldSpec{Number: 4, Kind: fc.KindFixed64},
		fc.FieldSpec{Number: 5, Kind: fc.KindVarint},
		fc.FieldSpec{Number: 6, Kind: fc.KindVarint, Repeated: true},
	)
	cases := []struct {
		name string
		data []byte
		want string
	}{
		{"truncated tag", []byte{0x80}, "truncated tag"},
		{"field zero", []byte{0x00, 0x01}, "invalid field number"},
		{"undeclared field", cat(tag(9, 0), vint(1)), "not declared"},
		{"truncated varint", cat(tag(1, 0)), "truncated varint"},
		{"wrong wire type varint", cat(tag(5, 2), vint(1)), "length-delimited"},
		{"wrong wire type bytes", cat(tag(2, 0), vint(0)), "varint"},
		{"truncated fixed32", cat(tag(3, 5), []byte{1, 2}), "truncated fixed32"},
		{"truncated fixed64", cat(tag(4, 1), []byte{1}), "truncated fixed64"},
		{"length overrun", cat(tag(2, 2), vint(5), []byte("ab")), "overruns"},
		{"group unsupported", cat(tag(1, 3)), "groups are not supported"},
		{"end group unsupported", cat(tag(1, 4)), "groups are not supported"},
		{"unknown wire type", cat(tag(1, 6)), "unknown wire type 6"},
		{"unknown wire type 7", cat(tag(2, 7)), "unknown wire type 7"},
		{"packed overrun", cat(tag(6, 2), vint(9), []byte{1, 2}), "overruns"},
		{"varint overflow", cat(tag(5, 0), bytes.Repeat([]byte{0xff}, 10)), "truncated varint"},
	}
	for _, c := range cases {
		_, err := s.Parse(c.data)
		if err == nil {
			t.Fatalf("%s: Parse accepted invalid input %x", c.name, c.data)
		}
		if !strings.Contains(err.Error(), c.want) {
			t.Fatalf("%s: error %q does not mention %q", c.name, err, c.want)
		}
	}
	if _, err := s.Parse(cat(tag(9, 0), vint(1))); !errors.Is(err, fc.ErrUnknownField) {
		t.Fatalf("unknown field error is not ErrUnknownField: %v", err)
	}
}

func TestPackedNotAllowedForSingular(t *testing.T) {
	s := mustSchema(t, fc.FieldSpec{Number: 1, Kind: fc.KindVarint})
	if _, err := s.Parse(ld(1, []byte{1, 2})); err == nil {
		t.Fatalf("singular varint accepted a packed occurrence")
	}
}

func TestEmptyPackedOccurrence(t *testing.T) {
	s := testSchema(t)
	data := ld(3, nil)
	f := mustParse(t, s, data)
	if len(f.ItemsFor(3)) != 0 {
		t.Fatalf("empty packed block produced items: %v", f.ItemsFor(3))
	}
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("empty packed block not preserved: %x", f.Encode())
	}
	if n, err := f.DeleteKnown(3); err != nil || n != 0 {
		t.Fatalf("DeleteKnown on empty packed = %d, %v", n, err)
	}
	if !bytes.Equal(f.Encode(), data) {
		t.Fatalf("DeleteKnown dropped an empty packed block: %x", f.Encode())
	}
}

func TestNumbersAndRawFieldBytes(t *testing.T) {
	s := testSchema(t)
	data := cat(
		occ(1, 0, vint(3)...),
		ld(4, []byte("a")),
		occ(3, 0, vint(1)...),
		occ(1, 0, vint(2)...),
	)
	f := mustParse(t, s, data)
	nums := f.Numbers()
	want := []int{1, 4, 3}
	if len(nums) != len(want) {
		t.Fatalf("Numbers = %v, want %v", nums, want)
	}
	for i := range want {
		if nums[i] != want[i] {
			t.Fatalf("Numbers = %v, want %v", nums, want)
		}
	}
	if got := f.RawFieldBytes(1); !bytes.Equal(got, cat(occ(1, 0, vint(3)...), occ(1, 0, vint(2)...))) {
		t.Fatalf("RawFieldBytes(1) = %x", got)
	}
	if got := f.RawFieldBytes(5); len(got) != 0 {
		t.Fatalf("RawFieldBytes(absent) = %x", got)
	}
}

func TestFormat(t *testing.T) {
	s := testSchema(t)
	data := cat(
		occ(1, 0, vint(1)...),
		occ(2, 0, vint(9)...),
		ld(4, []byte("a\x00b")),
		occ(5, 5, fixed32Bytes(7)...),
	)
	f := mustParse(t, s, data)
	got := f.Format()
	wantLines := []string{
		"tags=1",
		"mode=9?",
		`blob="a\x00b"`,
		"u32=7",
	}
	lines := strings.Split(strings.TrimSuffix(got, "\n"), "\n")
	if len(lines) != len(wantLines) {
		t.Fatalf("Format lines = %q", got)
	}
	for i := range wantLines {
		if lines[i] != wantLines[i] {
			t.Fatalf("Format line %d = %q, want %q", i, lines[i], wantLines[i])
		}
	}
}

func TestValueCopyIsolation(t *testing.T) {
	b := []byte("abc")
	v := fc.BytesValue(b)
	b[0] = 'z'
	if got := v.Bytes(); string(got) != "abc" {
		t.Fatalf("BytesValue aliased input: %q", got)
	}
	out := v.Bytes()
	out[0] = 'y'
	if got := v.Bytes(); string(got) != "abc" {
		t.Fatalf("Bytes() returned internal slice: %q", got)
	}
	if _, ok := v.Varint(); ok {
		t.Fatalf("Bytes value reported as varint")
	}
	if _, ok := fc.VarintValue(1).Enum(); ok {
		t.Fatalf("Varint value reported as enum")
	}
	if _, ok := fc.Fixed32Value(1).Fixed64(); ok {
		t.Fatalf("Fixed32 value reported as fixed64")
	}
}

func TestUnknownFieldErrorsOnEdit(t *testing.T) {
	s := editSchema(t)
	f := mustParse(t, s, cat(occ(2, 0, vint(1)...)))
	if err := f.ReplaceLast(77, fc.EnumValue(1)); !errors.Is(err, fc.ErrUnknownField) {
		t.Fatalf("ReplaceLast unknown field err = %v", err)
	}
	if _, err := f.DeleteKnown(77); !errors.Is(err, fc.ErrUnknownField) {
		t.Fatalf("DeleteKnown unknown field err = %v", err)
	}
	if err := f.Append(77, fc.EnumValue(1)); !errors.Is(err, fc.ErrUnknownField) {
		t.Fatalf("Append unknown field err = %v", err)
	}
}
