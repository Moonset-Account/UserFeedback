package framecodec

import "strconv"

// LegacyView returns the frame as an older decoding side would see it.
//
// Every unrecognised value is dropped. For a field the older declaration marks
// as singular (LegacyRepeated == false), only the last recognised value is
// visible and it decides the older endpoint's view; that value stays at its
// original logical position. For a field the older declaration also marks
// repeated, every recognised value remains in wire order, with packed and
// unpacked elements treated identically.
func (f *Frame) LegacyView() []Item {
	type pos struct{ occ, elem int }
	lastSingular := make(map[int]pos)
	for i, o := range f.occ {
		sp := f.sch.mustField(o.number)
		if sp.LegacyRepeated {
			continue
		}
		if o.packed {
			for j, v := range o.vals {
				if sp.recognizes(v) {
					lastSingular[o.number] = pos{i, j}
				}
			}
		} else if sp.recognizes(o.val) {
			lastSingular[o.number] = pos{i, -1}
		}
	}

	var out []Item
	for i, o := range f.occ {
		sp := f.sch.mustField(o.number)
		keep := func(j int, v Value) bool {
			if !sp.recognizes(v) {
				return false
			}
			if sp.LegacyRepeated {
				return true
			}
			return lastSingular[o.number] == (pos{i, j})
		}
		if o.packed {
			for j, v := range o.vals {
				if keep(j, v) {
					out = append(out, Item{Number: o.number, Kind: o.kind, Value: v.clone(), Packed: true, Recognized: true})
				}
			}
			continue
		}
		if keep(-1, o.val) {
			out = append(out, Item{Number: o.number, Kind: o.kind, Value: o.val.clone(), Recognized: true})
		}
	}
	return out
}

// LegacyValue returns the value an older decoding side would report for a
// singular field, and whether one is visible.
func (f *Frame) LegacyValue(number int) (Value, bool) {
	for _, it := range f.LegacyView() {
		if it.Number == number {
			return it.Value, true
		}
	}
	return Value{}, false
}

// LegacyBytes serialises the legacy view: only recognised values survive and
// singular fields are reduced to their last recognised value. Decoding the
// result with the same schema yields exactly the legacy view.
func (f *Frame) LegacyBytes() []byte {
	var out []byte
	visible := f.LegacyView()
	for i := 0; i < len(visible); {
		it := visible[i]
		if it.Packed {
			var vals []Value
			j := i
			for ; j < len(visible) && visible[j].Number == it.Number && visible[j].Packed; j++ {
				vals = append(vals, visible[j].Value.clone())
			}
			out = appendEncoded(out, &occurrence{number: it.Number, kind: it.Kind, packed: true, vals: vals, edited: true})
			i = j
			continue
		}
		out = appendEncoded(out, &occurrence{number: it.Number, kind: it.Kind, val: it.Value.clone(), edited: true})
		i++
	}
	return out
}

// VisibleItems returns every recognised element of the frame in wire order,
// keeping singular fields at all of their occurrences: the newer-endpoint
// element sequence with unknown values removed.
func (f *Frame) VisibleItems() []Item {
	var out []Item
	for _, it := range f.Items() {
		if it.Recognized {
			out = append(out, it)
		}
	}
	return out
}

// RawFieldBytes returns the exact original bytes of every occurrence of a
// field, concatenated in wire order. It is empty for an absent field. Bytes
// of occurrences edited since parsing reflect the original input; use Encode
// for the current serialisation.
func (f *Frame) RawFieldBytes(number int) []byte {
	var out []byte
	for _, o := range f.occ {
		if o.number == number && o.raw != nil {
			out = append(out, o.raw...)
		}
	}
	return out
}

// RawBytes returns the exact original bytes of the frame as parsed.
func (f *Frame) RawBytes() []byte {
	var out []byte
	for _, o := range f.occ {
		if o.raw != nil {
			out = append(out, o.raw...)
		}
	}
	return out
}

// Format renders the logical frame compactly, one element per line, in wire
// order with field names where declared. Unrecognised values are suffixed
// with "?".
func (f *Frame) Format() string {
	var b []byte
	for _, it := range f.Items() {
		sp := f.sch.mustField(it.Number)
		b = append(b, sp.displayName()...)
		b = append(b, '=')
		b = append(b, formatValue(it.Value)...)
		if !it.Recognized {
			b = append(b, '?')
		}
		b = append(b, '\n')
	}
	return string(b)
}

func formatValue(v Value) string {
	switch v.kind {
	case KindVarint:
		x, _ := v.Varint()
		return strconv.FormatUint(x, 10)
	case KindEnum:
		x, _ := v.Enum()
		return strconv.FormatInt(x, 10)
	case KindFixed32:
		x, _ := v.Fixed32()
		return strconv.FormatUint(uint64(x), 10)
	case KindFixed64:
		x, _ := v.Fixed64()
		return strconv.FormatUint(x, 10)
	case KindBytes:
		return strconv.Quote(string(v.data))
	default:
		return "?"
	}
}
