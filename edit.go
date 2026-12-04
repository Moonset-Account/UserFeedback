package framecodec

import "fmt"

// ReplaceLast replaces the last value of a field that is visible to the
// decoding side, leaving every other element at its original logical
// position. Values the schema does not recognise are never replaced.
//
// It returns an error if the field is not declared, the new value does not
// match the field's kind, or the frame has no visible value for that field.
//
// For a singular field the last visible value is the one the older endpoint's
// view derives from, so replacement moves that view. For a repeated field the
// last visible element of the last occurrence is replaced in place; a packed
// occurrence stays packed.
func (f *Frame) ReplaceLast(number int, v Value) error {
	sp, err := f.fieldSpec(number)
	if err != nil {
		return err
	}
	if err := checkValueKind(sp, v); err != nil {
		return err
	}
	// The last visible element, scanning the whole frame forwards, so that a
	// later visible occurrence wins even when unknown occurrences are
	// interleaved.
	lastOcc, lastElem := -1, -1
	for i, o := range f.occ {
		if o.number != number {
			continue
		}
		if o.packed {
			for j := 0; j < len(o.vals); j++ {
				if sp.recognizes(o.vals[j]) {
					lastOcc, lastElem = i, j
				}
			}
			continue
		}
		if sp.recognizes(o.val) {
			lastOcc, lastElem = i, -1
		}
	}
	if lastOcc < 0 {
		return fmt.Errorf("framecodec: %s has no visible value to replace", sp.displayName())
	}
	f.markEdited(number)
	o := f.occ[lastOcc]
	if lastElem >= 0 {
		o.vals[lastElem] = v
	} else {
		o.val = v
	}
	o.edited = true
	return nil
}

// DeleteKnown removes every value of a field that is visible to the decoding
// side and returns the number of removed values. Unrecognised values are
// retained at their original logical positions. Occurrences left empty by the
// deletion are removed.
//
// It returns an error if the field is not declared.
func (f *Frame) DeleteKnown(number int) (int, error) {
	sp, err := f.fieldSpec(number)
	if err != nil {
		return 0, err
	}
	removed := 0
	kept := f.occ[:0]
	for _, o := range f.occ {
		if o.number != number {
			kept = append(kept, o)
			continue
		}
		if !o.packed {
			if sp.recognizes(o.val) {
				removed++
				continue
			}
			kept = append(kept, o)
			continue
		}
		var vals []Value
		for _, v := range o.vals {
			if sp.recognizes(v) {
				removed++
				continue
			}
			vals = append(vals, v)
		}
		if len(vals) == 0 {
			// An occurrence that carried no elements at all survives
			// untouched; one emptied by deletion is dropped.
			if len(o.vals) > 0 {
				continue
			}
			kept = append(kept, o)
			continue
		}
		o.vals = vals
		o.edited = true
		kept = append(kept, o)
	}
	f.occ = kept
	if removed > 0 {
		f.markEdited(number)
	}
	return removed, nil
}

// DeleteKnownValues removes every visible value of the listed fields. It
// returns the total number of removed values. Fields are validated before any
// mutation.
func (f *Frame) DeleteKnownValues(numbers ...int) (int, error) {
	for _, n := range numbers {
		if _, err := f.fieldSpec(n); err != nil {
			return 0, err
		}
	}
	removed := 0
	for _, n := range numbers {
		c, err := f.DeleteKnown(n)
		if err != nil {
			return removed, err
		}
		removed += c
	}
	return removed, nil
}

// Edited reports whether the field has been touched by ReplaceLast,
// DeleteKnown, or Append.
func (f *Frame) Edited(number int) bool { return f.editedNums[number] }

// HasField reports whether an occurrence of a field number is present in the
// current frame.
func (f *Frame) HasField(number int) bool {
	for _, o := range f.occ {
		if o.number == number {
			return true
		}
	}
	return false
}

func (f *Frame) fieldSpec(number int) (FieldSpec, error) {
	if f.sch == nil {
		return FieldSpec{}, fmt.Errorf("framecodec: frame has no schema")
	}
	sp, ok := f.sch.Field(number)
	if !ok {
		return FieldSpec{}, fmt.Errorf("%w: %d", ErrUnknownField, number)
	}
	return sp, nil
}

func (f *Frame) markEdited(number int) {
	if f.editedNums == nil {
		f.editedNums = make(map[int]bool)
	}
	f.editedNums[number] = true
}

// Append adds one element for a field at the end of the frame. It is the way
// to build frames without starting from wire bytes. Existing occurrences keep
// their original bytes.
func (f *Frame) Append(number int, v Value) error {
	sp, err := f.fieldSpec(number)
	if err != nil {
		return err
	}
	if err := checkValueKind(sp, v); err != nil {
		return err
	}
	if !sp.Repeated && len(f.ItemsFor(number)) > 0 {
		return fmt.Errorf("framecodec: %s is singular and already has a value", sp.displayName())
	}
	o := &occurrence{number: number, kind: sp.Kind, val: v.clone(), edited: true}
	f.occ = append(f.occ, o)
	f.markEdited(number)
	return nil
}

// NewFrame returns an empty frame bound to a schema, for programmatic
// construction.
func NewFrame(s *Schema) *Frame {
	if s == nil {
		panic("framecodec: NewFrame with nil schema")
	}
	return &Frame{sch: s, editedNums: make(map[int]bool)}
}

func checkValueKind(sp FieldSpec, v Value) error {
	if v.kind != sp.Kind {
		return fmt.Errorf("framecodec: %s expects %s but got %s", sp.displayName(), sp.Kind, v.kind)
	}
	return nil
}
