# framecodec — editable ordered frame codec

`framecodec` is a small, dependency-free Go library for a relay that understands
only part of a protocol's enum vocabulary. It parses ordered frames, lets the
caller locally replace or delete the enum values it recognises, and re-emits the
frame so that:

* a **newer receiver** sees every element in its original logical order, with
  unrecognised values still present at their original positions;
* an **older receiver**, whose declaration may mark a field singular, still
  derives the right view (for a singular field, the last *recognised* value
  decides that view);
* **every field the caller did not edit keeps its original bytes**, byte for
  byte, in the output.

Wire format: a self-contained subset of the protobuf binary encoding (varint,
fixed32, fixed64, and length-delimited fields). Repeated numeric fields may
appear either as one occurrence per element or as a single packed occurrence;
both forms can be mixed in one frame.

## Public API (package `framecodec`, module `framecodec`)

### Schema

```go
type Kind uint8            // KindVarint, KindEnum, KindBytes, KindFixed32, KindFixed64
type FieldSpec struct {
    Number         int     // 1..MaxFieldNumber (536870911)
    Name           string  // optional, used in errors and Format
    Kind           Kind
    Repeated       bool    // newer declaration: multiple values, packable if numeric
    LegacyRepeated bool    // older declaration: false => singular to the old side
    Enum           []int64 // recognised values; nil = recognise all, empty = none
}
func NewSchema(specs ...FieldSpec) (*Schema, error)
func (s *Schema) Fields() []FieldSpec
func (s *Schema) Field(number int) (FieldSpec, bool)
```

`Enum` may only be set on `KindEnum` fields. `LegacyRepeated` may only be true
when `Repeated` is true. `NewSchema` rejects duplicate numbers, out-of-range
numbers, unknown kinds, and those two invalid combinations. `Schema` is
immutable and safe for concurrent use; `Fields`/`Field` return copies including
copies of the enum set.

### Values

```go
func VarintValue(v uint64) Value
func EnumValue(v int64) Value        // two's-complement, negatives round-trip
func Fixed32Value(v uint32) Value
func Fixed64Value(v uint64) Value
func BytesValue(b []byte) Value      // copies input
func (v Value) Kind() Kind
func (v Value) Varint()  (uint64, bool)
func (v Value) Enum()    (int64, bool)
func (v Value) Fixed32() (uint32, bool)
func (v Value) Fixed64() (uint64, bool)
func (v Value) Bytes() []byte        // returns a copy
func (v Value) Equal(w Value) bool
```

### Parsing, inspection, encoding

```go
func (s *Schema) Parse(data []byte) (*Frame, error)

type Item struct {
    Number     int
    Kind       Kind
    Value      Value
    Packed     bool // element arrived inside a packed occurrence
    Recognized bool // visible to the decoder's enum set
}

func (f *Frame) Items() []Item        // every element, wire order, unknowns included
func (f *Frame) ItemsFor(number int) []Item
func (f *Frame) VisibleItems() []Item // recognised elements only, wire order
func (f *Frame) Numbers() []int       // field numbers, first-appearance order

func (f *Frame) Encode() []byte       // unedited occurrences are byte-identical
func (f *Frame) RawBytes() []byte     // bytes as parsed
func (f *Frame) RawFieldBytes(number int) []byte
func (f *Frame) Format() string       // "name=value" lines, "?" marks unknown

func (f *Frame) Clone() *Frame
```

### Legacy projection

```go
func (f *Frame) LegacyView() []Item                 // what the older decoder sees
func (f *Frame) LegacyValue(number int) (Value, bool) // singular field's value
func (f *Frame) LegacyBytes() []byte                // serialised legacy view
```

Rules for `LegacyView`: unrecognised values are dropped. A field with
`LegacyRepeated == false` keeps only its last recognised value, at that value's
original logical position; a `LegacyRepeated == true` field keeps every recognised
element in wire order. `LegacyBytes` re-serialises that view and re-decodes to
the same view (idempotent).

### Editing

```go
func (f *Frame) ReplaceLast(number int, v Value) error
func (f *Frame) DeleteKnown(number int) (int, error)
func (f *Frame) DeleteKnownValues(numbers ...int) (int, error)
func (f *Frame) Append(number int, v Value) error
func (f *Frame) Edited(number int) bool
func (f *Frame) HasField(number int) bool
func NewFrame(s *Schema) *Frame
```

* **ReplaceLast** replaces the last *visible* value of the field, in place.
  Unrecognised values are never replaced, so the newer-side sequence and all
  surrounding unknown positions are preserved. For a singular field this
  moves the older endpoint's view. A packed occurrence stays packed.
* **DeleteKnown** removes every visible value of the field and returns how
  many were removed. Unrecognised values stay at their original logical
  positions; only occurrences emptied by the deletion are dropped (an
  originally empty packed block is retained). Records no removal count for
  absent fields.
* **DeleteKnownValues** validates every field number before mutating anything,
  then applies `DeleteKnown` to each and returns the total.
* **Append** builds frames programmatically, appending one element; it refuses
  a second value on a singular field.

Errors: `ErrUnknownField` (wrapped, testable via `errors.Is`) for undeclared
field numbers; a plain error for wrong-kind replacement values, for a field
with no visible value, and for invalid input during `Parse` (truncated input,
wire-type mismatch, length overrun, field number 0/out of range, groups).

## Byte-preservation contract

`Encode` copies each unedited occurrence's raw span verbatim, including
non-minimal varints, original packed/single form, and original field ordering.
Only occurrences touched by an edit are re-encoded. Tests assert this
directly against synthesised wire bytes.

## Running

```sh
go test ./...          # whole suite
go test -race ./...    # race detector
go test -cover ./...   # statement coverage
```

Go 1.20 (`go.mod` declares `go 1.20`); no third-party dependencies, no network
access.

## Verification scope (what the tests exercise)

All data is synthesised locally in the tests; nothing is fetched or read from
disk.

* **Round trip** (`codec_test.go`, `property_test.go`): byte-identical
  re-encoding; item sequence stable across reparse; non-minimal varints; packed
  fixed32/fixed64; nil vs empty enum sets; negative enums; mixed single/packed
  ordering. A seeded randomised property test (500 frames) checks round-trip
  bytes, item-sequence stability, legacy projection against an independently
  computed oracle, legacy idempotence, and per-field raw-byte preservation for
  every unedited field.
* **Editing** (`edit_test.go`, `property_test.go`): plural `ReplaceLast`
  (singular occurrence, inside a packed block only, unpacked after packed);
  `DeleteKnown` for singular/repeated/packed fields; batch deletion with
  pre-mutation validation; unknown values keep their exact logical slots;
  packed form retained after partial deletion; unrelated fields byte-identical.
  A second seeded property test (200 frames) edits random fields and checks
  that unknown-value count/order/exact values are unchanged and edited frames
  reparse to the same item sequence.
* **Legacy projection** (`projection_test.go`, `cardinality_test.go`):
  last-recognised-value wins for singular fields across mixed forms; repeated
  legacy fields keep all visible values; the newer-repeated/older-singular
  asymmetry; `LegacyBytes` idempotence and equivalence after re-decoding.
* **Errors** (`error_test.go`): every parse failure class, schema validation,
  unknown-field errors on parse/edit, empty packed blocks, `Format` output,
  value copy isolation, `Fields`/`Field` deep copies.
* **Exact byte assertions** (`projection_test.go`): the full output byte string
  is compared before and after edits.

Concurrently-run `go test -race ./...` and `go test ./...` both pass; statement
coverage is ≈91%.

## Limits

* Group wire types (3 and 4) are rejected rather than decoded.
* Only a single schema is used; there is no registry of per-version schemas,
  so "older/newer" is expressed by `Repeated` vs `LegacyRepeated` plus the
  recognised enum set.
* Struct fields with the same number may not repeat their declaration.
