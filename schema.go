package framecodec

import (
	"errors"
	"fmt"
)

// FieldSpec declares one field of a frame schema.
type FieldSpec struct {
	// Number is the field number. It must be in 1..MaxFieldNumber.
	Number int
	// Name is an optional human-readable label used in error messages.
	Name string
	// Kind is the logical type of the field.
	Kind Kind
	// Repeated is the newer declaration: the field may appear more than once
	// and, for numeric kinds, may appear packed.
	Repeated bool
	// LegacyRepeated is the older declaration's cardinality. Its default,
	// false, means the older side declares the field singular, so only the
	// last visible value determines the older endpoint's view. Set it to true
	// when the older declaration also marked the field repeated. It may only
	// be true when Repeated is true.
	LegacyRepeated bool
	// Enum is the set of enum numbers the decoding side recognises for a
	// KindEnum field. A nil set means "recognise everything"; an explicitly
	// empty set recognises nothing. It may only be set for KindEnum fields.
	Enum []int64
}

// MaxFieldNumber is the largest allowed field number.
const MaxFieldNumber = 536870911

// Schema is an ordered declaration of fields. It is immutable after
// construction and safe for concurrent use.
type Schema struct {
	fields []FieldSpec
	byNum  map[int]*FieldSpec
}

// NewSchema validates specs and returns a schema. Declaration order is
// preserved and used by Format.
func NewSchema(specs ...FieldSpec) (*Schema, error) {
	s := &Schema{fields: make([]FieldSpec, len(specs))}
	for i := range specs {
		if err := validateSpec(specs[i]); err != nil {
			return nil, err
		}
		sp := specs[i]
		sp.Enum = cloneEnumSet(specs[i].Enum)
		s.fields[i] = sp
	}
	s.byNum = make(map[int]*FieldSpec, len(s.fields))
	for i := range s.fields {
		n := s.fields[i].Number
		if _, dup := s.byNum[n]; dup {
			return nil, fmt.Errorf("schema: duplicate field number %d", n)
		}
		s.byNum[n] = &s.fields[i]
	}
	return s, nil
}

// cloneEnumSet preserves the difference between a nil set (recognise
// everything) and an explicitly empty set (recognise nothing).
func cloneEnumSet(set []int64) []int64 {
	if set == nil {
		return nil
	}
	out := make([]int64, len(set))
	copy(out, set)
	return out
}

func validateSpec(sp FieldSpec) error {
	if sp.Number < 1 || sp.Number > MaxFieldNumber {
		return fmt.Errorf("schema: field number %d out of range 1..%d", sp.Number, MaxFieldNumber)
	}
	switch sp.Kind {
	case KindVarint, KindEnum, KindBytes, KindFixed32, KindFixed64:
	default:
		return fmt.Errorf("schema: field %d has unknown kind %d", sp.Number, sp.Kind)
	}
	if sp.Enum != nil && sp.Kind != KindEnum {
		return fmt.Errorf("schema: field %d declares an enum set but kind is %s", sp.Number, sp.Kind)
	}
	if sp.LegacyRepeated && !sp.Repeated {
		return fmt.Errorf("schema: field %d declares legacy repeated but is not repeated in the newer schema", sp.Number)
	}
	return nil
}

// Fields returns a copy of the declared fields in declaration order.
func (s *Schema) Fields() []FieldSpec {
	out := make([]FieldSpec, len(s.fields))
	for i := range s.fields {
		out[i] = s.fields[i]
		out[i].Enum = cloneEnumSet(s.fields[i].Enum)
	}
	return out
}

// Field looks up a field declaration by number.
func (s *Schema) Field(number int) (FieldSpec, bool) {
	sp, ok := s.byNum[number]
	if !ok {
		return FieldSpec{}, false
	}
	out := *sp
	out.Enum = cloneEnumSet(sp.Enum)
	return out, true
}

func (s *Schema) mustField(number int) FieldSpec {
	sp, ok := s.byNum[number]
	if !ok {
		panic(fmt.Sprintf("framecodec: field %d not in schema", number))
	}
	return *sp
}

// recognizes reports whether a value is visible to this field's decoder.
func (sp *FieldSpec) recognizes(v Value) bool {
	if sp.Kind != KindEnum || sp.Enum == nil {
		return true
	}
	if v.kind != KindEnum {
		return false
	}
	n := int64(v.num)
	for _, e := range sp.Enum {
		if e == n {
			return true
		}
	}
	return false
}

func (sp *FieldSpec) displayName() string {
	if sp.Name != "" {
		return sp.Name
	}
	return fmt.Sprintf("field %d", sp.Number)
}

// ErrUnknownField is returned when a field number is not declared in the
// schema.
var ErrUnknownField = errors.New("framecodec: field not declared in schema")
