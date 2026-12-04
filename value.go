// Package framecodec implements an editable codec for ordered protocol frames.
//
// The wire format is a small, self-contained variant of the protobuf binary
// encoding: each field occurrence carries a field number and a wire type, and
// values are carried as varints, fixed-width integers, or length-delimited
// bytes. Repeated numeric fields may appear either as individual occurrences or
// as one packed occurrence.
//
// The package is intended for a relay that understands only a subset of the
// enum values of a protocol while a newer receiver understands the whole
// sequence. Editing keeps every unrecognised value at its original logical
// position, and re-encoding keeps the exact original bytes of every field the
// caller did not edit.
package framecodec

// Kind is the logical type of a field or value.
type Kind uint8

const (
	// KindVarint is an unsigned 64-bit varint.
	KindVarint Kind = iota
	// KindEnum is an enum value carried as a varint. Values are treated as
	// signed 64-bit integers so that negative enum numbers round-trip.
	KindEnum
	// KindBytes is a length-delimited byte sequence.
	KindBytes
	// KindFixed32 is a 32-bit fixed-width integer (wire type 5).
	KindFixed32
	// KindFixed64 is a 64-bit fixed-width integer (wire type 1).
	KindFixed64
)

func (k Kind) String() string {
	switch k {
	case KindVarint:
		return "varint"
	case KindEnum:
		return "enum"
	case KindBytes:
		return "bytes"
	case KindFixed32:
		return "fixed32"
	case KindFixed64:
		return "fixed64"
	default:
		return "kind?"
	}
}

func (k Kind) numeric() bool {
	return k == KindVarint || k == KindEnum || k == KindFixed32 || k == KindFixed64
}

// packable reports whether a repeated field of this kind may be packed.
func (k Kind) packable() bool { return k.numeric() }

// Value is one logical value carried by a field. The zero Value is a
// KindVarint value of zero. Use the constructors below to build values.
type Value struct {
	kind Kind
	num  uint64 // varint, enum (two's-complement), fixed32, and fixed64 bits
	data []byte // bytes payload
}

// VarintValue returns an unsigned varint value.
func VarintValue(v uint64) Value { return Value{kind: KindVarint, num: v} }

// EnumValue returns an enum value. Negative numbers are encoded with
// two's-complement semantics and round-trip unchanged.
func EnumValue(v int64) Value { return Value{kind: KindEnum, num: uint64(v)} }

// Fixed32Value returns a fixed-width 32-bit value.
func Fixed32Value(v uint32) Value { return Value{kind: KindFixed32, num: uint64(v)} }

// Fixed64Value returns a fixed-width 64-bit value.
func Fixed64Value(v uint64) Value { return Value{kind: KindFixed64, num: v} }

// BytesValue returns a length-delimited bytes value. The input slice is copied
// so later caller mutations cannot alter the value.
func BytesValue(b []byte) Value {
	d := make([]byte, len(b))
	copy(d, b)
	return Value{kind: KindBytes, data: d}
}

// Kind reports the logical kind of the value.
func (v Value) Kind() Kind { return v.kind }

// Varint returns the value of a KindVarint value.
func (v Value) Varint() (uint64, bool) {
	if v.kind != KindVarint {
		return 0, false
	}
	return v.num, true
}

// Enum returns the value of a KindEnum value.
func (v Value) Enum() (int64, bool) {
	if v.kind != KindEnum {
		return 0, false
	}
	return int64(v.num), true
}

// Fixed32 returns the value of a KindFixed32 value.
func (v Value) Fixed32() (uint32, bool) {
	if v.kind != KindFixed32 {
		return 0, false
	}
	return uint32(v.num), true
}

// Fixed64 returns the value of a KindFixed64 value.
func (v Value) Fixed64() (uint64, bool) {
	if v.kind != KindFixed64 {
		return 0, false
	}
	return v.num, true
}

// Bytes returns a copy of the payload of a KindBytes value.
func (v Value) Bytes() []byte {
	if v.kind != KindBytes {
		return nil
	}
	d := make([]byte, len(v.data))
	copy(d, v.data)
	return d
}

// Equal reports whether two values have the same kind and payload.
func (v Value) Equal(w Value) bool {
	if v.kind != w.kind {
		return false
	}
	if v.kind == KindBytes {
		if len(v.data) != len(w.data) {
			return false
		}
		for i := range v.data {
			if v.data[i] != w.data[i] {
				return false
			}
		}
		return true
	}
	return v.num == w.num
}
