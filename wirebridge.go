// Package wirebridge converts an ordered, numbered field list between two
// protocol schema versions and back.
//
// The wire model is a list of records, each with a numeric field id and an
// opaque value. Records are ordered; the same number may occur more than once
// and repeated values keep their original order.
//
// A Schema declares only the fields that change between versions:
//
//   - Renumber moves an old field number to a new one, one value for one value.
//   - Split decomposes one old composite field into several new fields, cut at
//     a separator.
//
// Every field the schema does not mention is treated as unknown and is carried
// through byte-for-byte. An unknown old field keeps its *old* number, so it can
// collide with a *new* number produced by a mapping (for example, part 10 of a
// split composite). The bridge therefore tags every new record with its source
// (mapped vs. carried) and keeps the two sources separate; see NewMessage and
// NewMessage.Flat for the representation that cannot express both at once.
package wirebridge

import (
	"bytes"
	"errors"
	"fmt"
	"sort"
)

// Num is a protocol field number.
type Num uint16

// Source records where a record in a NewMessage came from.
type Source uint8

const (
	// SourceMapped means the record was produced by a declared Renumber or
	// Split rule of the schema.
	SourceMapped Source = 1
	// SourceCarried means the record is an old field the schema does not
	// know about; it is preserved verbatim under its original old number.
	SourceCarried Source = 2
)

// ErrSchemaConflict reports a schema whose rules overlap or are malformed.
var ErrSchemaConflict = errors.New("wirebridge: schema conflict")

// ErrMalformedComposite reports an old composite value that does not split
// into exactly the declared number of components.
var ErrMalformedComposite = errors.New("wirebridge: malformed composite value")

// ErrUnpairedParts reports a split whose components cannot be paired into
// complete old fields (typically a component was added or removed).
var ErrUnpairedParts = errors.New("wirebridge: cannot pair split components")

// ErrAmbiguousJoin reports a split component that contains the separator, so
// joining it would not be reversible.
var ErrAmbiguousJoin = errors.New("wirebridge: split component contains separator")

// ErrUnknownNewNumber reports a mapped record whose new number no rule claims.
var ErrUnknownNewNumber = errors.New("wirebridge: new number has no schema mapping")

// ErrSourceCollision reports a flattened view in which an unknown old field
// and a mapped new field share one number, so the two sources can no longer be
// told apart.
var ErrSourceCollision = errors.New("wirebridge: mapped and carried sources share a field number")

// ErrInvalidSource reports a NewRecord with an unset or unknown Source.
var ErrInvalidSource = errors.New("wirebridge: invalid record source")

// Record is one field of an old-schema message.
type Record struct {
	Num   Num
	Value []byte
}

// Message is an ordered old-schema message.
type Message struct {
	Records []Record
}

// NewRecord is one field of a new-schema message together with its origin.
type NewRecord struct {
	Num   Num
	Value []byte
	Src   Source
}

// NewMessage is an ordered new-schema message.
type NewMessage struct {
	Records []NewRecord
}

// Renumber maps old field From to new field To.
type Renumber struct {
	From Num
	To   Num
}

// Split decomposes old field From into the new fields Into, cutting the old
// value at Sep. The declared field therefore has exactly len(Into) components.
type Split struct {
	From Num
	Into []Num
	Sep  []byte
}

// Schema is the set of field-number transformations between the two versions.
type Schema struct {
	Renumbers []Renumber
	Splits    []Split
}

// Validate checks that no two rules claim the same old source or the same new
// number, and that splits are well formed.
func (s *Schema) Validate() error {
	if s == nil {
		return fmt.Errorf("%w: nil schema", ErrSchemaConflict)
	}
	oldSource := map[Num]string{}
	newTarget := map[Num]string{}

	claimOld := func(n Num, by string) error {
		if prev, ok := oldSource[n]; ok {
			return fmt.Errorf("%w: old field %d is claimed by both %s and %s", ErrSchemaConflict, n, prev, by)
		}
		oldSource[n] = by
		return nil
	}
	claimNew := func(n Num, by string) error {
		if prev, ok := newTarget[n]; ok {
			return fmt.Errorf("%w: new field %d is claimed by both %s and %s", ErrSchemaConflict, n, prev, by)
		}
		newTarget[n] = by
		return nil
	}

	for i, r := range s.Renumbers {
		by := fmt.Sprintf("renumber rule %d", i)
		if err := claimOld(r.From, by); err != nil {
			return err
		}
		if err := claimNew(r.To, by); err != nil {
			return err
		}
	}
	for i, sp := range s.Splits {
		by := fmt.Sprintf("split rule %d", i)
		if len(sp.Into) < 2 {
			return fmt.Errorf("%w: %s must declare at least two components", ErrSchemaConflict, by)
		}
		if len(sp.Sep) == 0 {
			return fmt.Errorf("%w: %s has an empty separator", ErrSchemaConflict, by)
		}
		if err := claimOld(sp.From, by); err != nil {
			return err
		}
		for j, part := range sp.Into {
			if err := claimNew(part, fmt.Sprintf("%s component %d", by, j)); err != nil {
				return err
			}
		}
	}
	return nil
}

func (s *Schema) renumberFrom(n Num) (Renumber, bool) {
	for _, r := range s.Renumbers {
		if r.From == n {
			return r, true
		}
	}
	return Renumber{}, false
}

func (s *Schema) renumberTo(n Num) (Renumber, bool) {
	for _, r := range s.Renumbers {
		if r.To == n {
			return r, true
		}
	}
	return Renumber{}, false
}

func (s *Schema) splitFrom(n Num) (Split, bool) {
	for _, sp := range s.Splits {
		if sp.From == n {
			return sp, true
		}
	}
	return Split{}, false
}

func (s *Schema) splitPart(n Num) (ruleIndex, part int, ok bool) {
	for i, sp := range s.Splits {
		for j, p := range sp.Into {
			if p == n {
				return i, j, true
			}
		}
	}
	return 0, 0, false
}

// OldToNew converts an old-schema message into the new schema.
//
// Renumbered fields become one mapped record each; composite fields become
// len(Into) mapped records emitted consecutively in component order; every
// other field becomes a carried record holding its original number and bytes.
// Record order follows the old message, and repeated numbers keep their order.
func (s *Schema) OldToNew(msg Message) (NewMessage, error) {
	if err := s.Validate(); err != nil {
		return NewMessage{}, err
	}
	out := make([]NewRecord, 0, len(msg.Records))
	for i, r := range msg.Records {
		if rule, ok := s.renumberFrom(r.Num); ok {
			out = append(out, NewRecord{Num: rule.To, Value: cloneBytes(r.Value), Src: SourceMapped})
			continue
		}
		if rule, ok := s.splitFrom(r.Num); ok {
			parts, err := splitValue(r.Value, rule.Sep, len(rule.Into))
			if err != nil {
				return NewMessage{}, fmt.Errorf("old record %d (field %d): %w", i, r.Num, err)
			}
			for j, p := range parts {
				out = append(out, NewRecord{Num: rule.Into[j], Value: cloneBytes(p), Src: SourceMapped})
			}
			continue
		}
		out = append(out, NewRecord{Num: r.Num, Value: cloneBytes(r.Value), Src: SourceCarried})
	}
	return NewMessage{Records: out}, nil
}

// NewToOld converts a new-schema message back to the old schema.
//
// Mapped records are folded back: renumbered records return to their old
// number, and split components of one occurrence are rejoined into one old
// composite value at the position where the first component appeared. Carried
// records are restored verbatim under their carried number. A rewrite of one
// split component therefore changes only that component's slot in the old
// composite; the other components and other records are untouched.
func (s *Schema) NewToOld(msg NewMessage) (Message, error) {
	if err := s.Validate(); err != nil {
		return Message{}, err
	}
	type compKey struct {
		rule int
		occ  int
	}
	type compState struct {
		anchor int
		parts  [][]byte
		have   int
	}

	partCounts := map[[2]int]int{}
	comps := map[compKey]*compState{}
	type unit struct {
		anchor int
		rec    Record
	}
	var units []unit

	for i, r := range msg.Records {
		switch r.Src {
		case SourceCarried:
			units = append(units, unit{anchor: i, rec: Record{Num: r.Num, Value: cloneBytes(r.Value)}})
		case SourceMapped:
			if rule, ok := s.renumberTo(r.Num); ok {
				units = append(units, unit{anchor: i, rec: Record{Num: rule.From, Value: cloneBytes(r.Value)}})
				continue
			}
			if ruleIdx, part, ok := s.splitPart(r.Num); ok {
				rule := s.Splits[ruleIdx]
				key := [2]int{ruleIdx, part}
				occ := partCounts[key]
				partCounts[key] = occ + 1
				ck := compKey{rule: ruleIdx, occ: occ}
				st := comps[ck]
				if st == nil {
					st = &compState{anchor: i, parts: make([][]byte, len(rule.Into))}
					comps[ck] = st
				}
				st.parts[part] = cloneBytes(r.Value)
				st.have++
				continue
			}
			return Message{}, fmt.Errorf("%w: record %d has new field %d with mapped source", ErrUnknownNewNumber, i, r.Num)
		default:
			return Message{}, fmt.Errorf("%w: record %d has source %d", ErrInvalidSource, i, r.Src)
		}
	}

	// Every component of a split must appear the same number of times so that
	// each occurrence can be paired into exactly one old composite.
	for ruleIdx, rule := range s.Splits {
		want := 0
		first := true
		for j := range rule.Into {
			c := partCounts[[2]int{ruleIdx, j}]
			if first || c > want {
				want = c
				first = false
			}
		}
		for j, part := range rule.Into {
			if got := partCounts[[2]int{ruleIdx, j}]; got != want {
				return Message{}, fmt.Errorf("%w: split of old field %d: component %d has %d values but %d are required", ErrUnpairedParts, rule.From, part, got, want)
			}
		}
	}

	for ck, st := range comps {
		rule := s.Splits[ck.rule]
		if st.have != len(rule.Into) {
			return Message{}, fmt.Errorf("%w: split of old field %d: incomplete occurrence", ErrUnpairedParts, rule.From)
		}
		joined := make([]byte, 0, 32)
		for j, part := range st.parts {
			if j > 0 {
				joined = append(joined, rule.Sep...)
			}
			if bytes.Contains(part, rule.Sep) {
				return Message{}, fmt.Errorf("%w: split of old field %d: component %d (%q) contains separator %q", ErrAmbiguousJoin, rule.From, j, part, rule.Sep)
			}
			joined = append(joined, part...)
		}
		units = append(units, unit{anchor: st.anchor, rec: Record{Num: rule.From, Value: joined}})
	}

	sort.Slice(units, func(i, j int) bool { return units[i].anchor < units[j].anchor })
	out := make([]Record, 0, len(units))
	for _, u := range units {
		out = append(out, u.rec)
	}
	return Message{Records: out}, nil
}

// Flat returns the new message as plain numbered records with no source tag.
//
// This is the view a new-version peer sees. If a carried unknown old field and
// a mapped new field share a number, the flat view cannot represent the two
// sources separately, so Flat rejects with ErrSourceCollision instead of
// silently merging them.
func (m NewMessage) Flat() ([]Record, error) {
	sources := map[Num]Source{}
	out := make([]Record, 0, len(m.Records))
	for i, r := range m.Records {
		if r.Src != SourceMapped && r.Src != SourceCarried {
			return nil, fmt.Errorf("%w: record %d has source %d", ErrInvalidSource, i, r.Src)
		}
		if prev, ok := sources[r.Num]; ok && prev != r.Src {
			return nil, fmt.Errorf("%w: number %d holds both %s and %s values (record %d)", ErrSourceCollision, r.Num, sourceName(prev), sourceName(r.Src), i)
		}
		sources[r.Num] = r.Src
		out = append(out, Record{Num: r.Num, Value: cloneBytes(r.Value)})
	}
	return out, nil
}

// Clone returns a deep copy of the new message.
func (m NewMessage) Clone() NewMessage {
	out := make([]NewRecord, len(m.Records))
	for i, r := range m.Records {
		out[i] = NewRecord{Num: r.Num, Value: cloneBytes(r.Value), Src: r.Src}
	}
	return NewMessage{Records: out}
}

// WithValueAt returns a deep copy of the message with record index i's value
// replaced. The record's number and source are preserved, so this models a new
// version rewriting the value of one (possibly split) field.
func (m NewMessage) WithValueAt(i int, value []byte) (NewMessage, error) {
	if i < 0 || i >= len(m.Records) {
		return NewMessage{}, fmt.Errorf("wirebridge: record index %d out of range [0,%d)", i, len(m.Records))
	}
	out := m.Clone()
	out.Records[i].Value = cloneBytes(value)
	return out, nil
}

func sourceName(s Source) string {
	switch s {
	case SourceMapped:
		return "mapped"
	case SourceCarried:
		return "carried"
	default:
		return fmt.Sprintf("source(%d)", uint8(s))
	}
}

func splitValue(v, sep []byte, want int) ([][]byte, error) {
	if len(sep) == 0 {
		return nil, fmt.Errorf("%w: empty separator", ErrMalformedComposite)
	}
	parts := bytes.Split(v, sep)
	if len(parts) != want {
		return nil, fmt.Errorf("%w: value %q splits into %d components, schema declares %d", ErrMalformedComposite, v, len(parts), want)
	}
	return parts, nil
}

func cloneBytes(b []byte) []byte {
	if b == nil {
		return nil
	}
	return append([]byte(nil), b...)
}
