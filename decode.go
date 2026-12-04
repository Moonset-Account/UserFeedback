package framecodec

import (
	"errors"
	"fmt"
)

const (
	wireVarint     = 0
	wireFixed64    = 1
	wireBytes      = 2
	wireStartGroup = 3
	wireEndGroup   = 4
	wireFixed32    = 5
)

// occurrence is one field occurrence as it appeared on the wire.
//
// The raw bytes of an occurrence are preserved verbatim. A packed occurrence
// holds its decoded elements in vals and its raw bytes span the whole
// occurrence.
type occurrence struct {
	number int
	kind   Kind // logical kind of the field

	// packed marks a repeated numeric occurrence that arrived packed. When
	// packed is false the occurrence holds exactly one value in val.
	packed bool
	raw    []byte // exact original bytes of the occurrence

	val  Value
	vals []Value // elements of a packed occurrence

	// edited is set on an occurrence produced by an edit. The encoder
	// re-encodes edited occurrences rather than copying raw bytes.
	edited bool
}

func (o *occurrence) clone() *occurrence {
	c := *o
	c.raw = append([]byte(nil), o.raw...)
	if len(o.vals) > 0 {
		c.vals = make([]Value, len(o.vals))
		for i, v := range o.vals {
			c.vals[i] = v.clone()
		}
	}
	c.val = o.val.clone()
	return &c
}

func (v Value) clone() Value {
	if v.kind == KindBytes && v.data != nil {
		d := make([]byte, len(v.data))
		copy(d, v.data)
		return Value{kind: v.kind, num: v.num, data: d}
	}
	return v
}

// Frame is a decoded, mutable ordered frame.
type Frame struct {
	sch        *Schema
	occ        []*occurrence // logical order, including unrecognised values
	editedNums map[int]bool
}

// Parse decodes data using the schema. Unknown field numbers, wire-type
// mismatches, truncated input, and unsupported groups are errors.
func (s *Schema) Parse(data []byte) (*Frame, error) { return s.decode(data) }

// decode parses data into a Frame. An empty byte slice is a valid empty frame.
func (s *Schema) decode(data []byte) (*Frame, error) {
	f := &Frame{sch: s, editedNums: make(map[int]bool)}
	i := 0
	for i < len(data) {
		start := i
		tag, n := decodeVarint(data[i:])
		if n == 0 {
			return nil, fmt.Errorf("framecodec: truncated tag at offset %d", start)
		}
		i += n
		number := int(tag >> 3)
		wt := int(tag & 7)
		if number == 0 || number > MaxFieldNumber {
			return nil, fmt.Errorf("framecodec: invalid field number %d at offset %d", number, start)
		}
		sp, ok := s.byNum[number]
		if !ok {
			return nil, fmt.Errorf("%w: %d at offset %d", ErrUnknownField, number, start)
		}
		occ := &occurrence{number: number, kind: sp.Kind}
		switch wt {
		case wireVarint:
			if sp.Kind != KindVarint && sp.Kind != KindEnum {
				return nil, fmt.Errorf("framecodec: field %d is %s but appeared as a varint", number, sp.Kind)
			}
			v, n := decodeVarint(data[i:])
			if n <= 0 {
				return nil, fmt.Errorf("framecodec: truncated varint for field %d at offset %d", number, i)
			}
			i += n
			occ.val = Value{kind: sp.Kind, num: v}
		case wireFixed32:
			if sp.Kind != KindFixed32 {
				return nil, fmt.Errorf("framecodec: field %d is %s but appeared as fixed32", number, sp.Kind)
			}
			if i+4 > len(data) {
				return nil, fmt.Errorf("framecodec: truncated fixed32 for field %d at offset %d", number, i)
			}
			occ.val = Value{kind: KindFixed32, num: uint64(readLE32(data[i:]))}
			i += 4
		case wireFixed64:
			if sp.Kind != KindFixed64 {
				return nil, fmt.Errorf("framecodec: field %d is %s but appeared as fixed64", number, sp.Kind)
			}
			if i+8 > len(data) {
				return nil, fmt.Errorf("framecodec: truncated fixed64 for field %d at offset %d", number, i)
			}
			occ.val = Value{kind: KindFixed64, num: readLE64(data[i:])}
			i += 8
		case wireBytes:
			if sp.Kind != KindBytes && !(sp.Repeated && sp.Kind.packable()) {
				return nil, fmt.Errorf("framecodec: field %d is %s but appeared length-delimited", number, sp.Kind)
			}
			ln, n := decodeVarint(data[i:])
			if n <= 0 {
				return nil, fmt.Errorf("framecodec: truncated length for field %d at offset %d", number, i)
			}
			i += n
			if ln > uint64(len(data)-i) {
				return nil, fmt.Errorf("framecodec: length %d for field %d overruns frame at offset %d", ln, number, i)
			}
			payload := data[i : i+int(ln)]
			i += int(ln)
			if sp.Kind == KindBytes {
				occ.val = Value{kind: KindBytes, data: append([]byte(nil), payload...)}
				break
			}
			vals, err := decodePacked(sp, payload)
			if err != nil {
				return nil, fmt.Errorf("framecodec: packed field %d: %w", number, err)
			}
			occ.packed = true
			occ.vals = vals
		case wireStartGroup, wireEndGroup:
			return nil, fmt.Errorf("framecodec: groups are not supported (field %d, offset %d)", number, start)
		default:
			return nil, fmt.Errorf("framecodec: unknown wire type %d for field %d at offset %d", wt, number, start)
		}
		occ.raw = append([]byte(nil), data[start:i]...)
		f.occ = append(f.occ, occ)
	}
	return f, nil
}

func decodePacked(sp *FieldSpec, payload []byte) ([]Value, error) {
	var vals []Value
	i := 0
	for i < len(payload) {
		switch sp.Kind {
		case KindVarint, KindEnum:
			v, n := decodeVarint(payload[i:])
			if n <= 0 {
				return nil, errors.New("truncated packed varint")
			}
			i += n
			vals = append(vals, Value{kind: sp.Kind, num: v})
		case KindFixed32:
			if i+4 > len(payload) {
				return nil, errors.New("truncated packed fixed32")
			}
			vals = append(vals, Value{kind: KindFixed32, num: uint64(readLE32(payload[i:]))})
			i += 4
		case KindFixed64:
			if i+8 > len(payload) {
				return nil, errors.New("truncated packed fixed64")
			}
			vals = append(vals, Value{kind: KindFixed64, num: readLE64(payload[i:])})
			i += 8
		default:
			return nil, errors.New("field kind is not packable")
		}
	}
	return vals, nil
}

// Item is one logical element of a decoded frame as seen by a schema.
type Item struct {
	Number int
	Kind   Kind
	Value  Value
	// Packed reports that the element arrived inside a packed occurrence. It
	// is informational; logical order does not depend on it.
	Packed bool
	// Recognized reports whether the value is visible to the decoding side. It
	// is always true for non-enum fields and for enum fields with no declared
	// enum set.
	Recognized bool
}

// Items returns every logical element of the frame in wire order. Elements of
// a packed occurrence appear in their packed order at that position.
func (f *Frame) Items() []Item {
	var out []Item
	for _, o := range f.occ {
		sp := f.sch.mustField(o.number)
		if o.packed {
			for _, v := range o.vals {
				out = append(out, Item{Number: o.number, Kind: o.kind, Value: v.clone(), Packed: true, Recognized: sp.recognizes(v)})
			}
			continue
		}
		out = append(out, Item{Number: o.number, Kind: o.kind, Value: o.val.clone(), Recognized: sp.recognizes(o.val)})
	}
	return out
}

// ItemsFor returns the logical elements of a single field in wire order.
func (f *Frame) ItemsFor(number int) []Item {
	var out []Item
	for _, it := range f.Items() {
		if it.Number == number {
			out = append(out, it)
		}
	}
	return out
}

// Numbers returns the field numbers present in the frame, ordered by first
// appearance.
func (f *Frame) Numbers() []int {
	var out []int
	seen := make(map[int]bool, len(f.occ))
	for _, o := range f.occ {
		if !seen[o.number] {
			seen[o.number] = true
			out = append(out, o.number)
		}
	}
	return out
}

// Clone returns a deep copy of the frame.
func (f *Frame) Clone() *Frame {
	c := &Frame{sch: f.sch, editedNums: make(map[int]bool, len(f.editedNums))}
	for k := range f.editedNums {
		c.editedNums[k] = true
	}
	c.occ = make([]*occurrence, len(f.occ))
	for i, o := range f.occ {
		c.occ[i] = o.clone()
	}
	return c
}

// Encode serialises the frame. Unedited occurrences reproduce their original
// bytes exactly; edited occurrences are re-encoded.
func (f *Frame) Encode() []byte {
	var out []byte
	for _, o := range f.occ {
		if !o.edited && o.raw != nil {
			out = append(out, o.raw...)
			continue
		}
		out = appendEncoded(out, o)
	}
	return out
}

func appendEncoded(out []byte, o *occurrence) []byte {
	if o.packed {
		var payload []byte
		for _, v := range o.vals {
			payload = appendScalar(payload, v)
		}
		out = appendVarint(out, uint64(o.number)<<3|uint64(wireBytes))
		out = appendVarint(out, uint64(len(payload)))
		return append(out, payload...)
	}
	out = appendVarint(out, uint64(o.number)<<3|uint64(wireTypeOf(o.kind)))
	return appendScalar(out, o.val)
}

// appendScalar writes one element in its scalar representation. Bytes values
// are written with their length prefix.
func appendScalar(out []byte, v Value) []byte {
	switch v.kind {
	case KindVarint, KindEnum:
		return appendVarint(out, v.num)
	case KindFixed32:
		return append(out, byte(v.num), byte(v.num>>8), byte(v.num>>16), byte(v.num>>24))
	case KindFixed64:
		return append(out, byte(v.num), byte(v.num>>8), byte(v.num>>16), byte(v.num>>24),
			byte(v.num>>32), byte(v.num>>40), byte(v.num>>48), byte(v.num>>56))
	case KindBytes:
		out = appendVarint(out, uint64(len(v.data)))
		return append(out, v.data...)
	}
	return out
}

func wireTypeOf(k Kind) int {
	switch k {
	case KindVarint, KindEnum:
		return wireVarint
	case KindFixed32:
		return wireFixed32
	case KindFixed64:
		return wireFixed64
	default:
		return wireBytes
	}
}

func appendVarint(b []byte, v uint64) []byte {
	for v >= 0x80 {
		b = append(b, byte(v)|0x80)
		v >>= 7
	}
	return append(b, byte(v))
}

// decodeVarint returns the value and the number of bytes consumed. n == 0
// means the input was incomplete or encoded more than 64 bits.
func decodeVarint(b []byte) (uint64, int) {
	var v uint64
	for i := 0; i < len(b) && i < 10; i++ {
		c := b[i]
		if c < 0x80 {
			if i == 9 && c > 1 {
				return 0, 0
			}
			return v | uint64(c)<<(7*uint(i)), i + 1
		}
		v |= uint64(c&0x7f) << (7 * uint(i))
	}
	return 0, 0
}

func readLE32(b []byte) uint32 {
	return uint32(b[0]) | uint32(b[1])<<8 | uint32(b[2])<<16 | uint32(b[3])<<24
}

func readLE64(b []byte) uint64 {
	return uint64(readLE32(b)) | uint64(readLE32(b[4:]))<<32
}
