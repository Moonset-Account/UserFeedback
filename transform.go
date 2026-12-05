package cliphist

import (
	"fmt"
	"strings"
	"unicode/utf8"
)

// RangeMap states that output interval Out was produced from input
// interval In on entry Input. Both intervals are half-open rune offsets.
// The output characters inherit the union of sources carried by the input
// characters; a single mapping may therefore fan several sources out to
// one output interval, which is also how an imprecise mapping is expressed
// without claiming character-by-character accuracy.
type RangeMap struct {
	Input EntryID
	In    Interval
	Out   Interval
}

// TransformSpec describes one conversion/extraction/concatenation that
// creates a new history entry.
//
// Two precision modes are supported:
//
//   - Explicit mode (WholeBlock == false): RangeMaps must cover every
//     output character at least once. Every map's Out interval must lie
//     inside Text and every In interval inside its input entry's text.
//     Overlapping maps are allowed and union their sources; a position
//     with no map and no approved source is rejected.
//
//   - Whole-block mode (WholeBlock == true): the caller only knows that
//     the whole output was produced from the whole inputs. The library
//     then conservatively attaches the union of every input source to
//     every output character; RangeMaps must be empty.
//
// ApprovedRanges marks output intervals containing replacement strings a
// human has approved. Each such interval receives one independent
// SourceID. When ApprovedInherit is true (the semantics used by Replace),
// the interval additionally keeps the sources of whatever the input maps
// place there, so the output mapping stays whole while the replacement
// still has an identity of its own: revoking an inherited source masks
// the replacement too, while revoking only the approved source leaves
// the rest of the entry untouched. When false, the interval carries only
// its new independent source. Approved ranges must not overlap each
// other.
type TransformSpec struct {
	Text            string
	Inputs          []EntryID
	RangeMaps       []RangeMap
	WholeBlock      bool
	ApprovedRanges  []Interval
	ApprovedInherit bool
}

// ApprovedSource pairs one approved output range with the independent
// source allocated to it.
type ApprovedSource struct {
	Range  Interval
	Source SourceID
}

// TransformResult is returned by Transform and the helpers built on it.
type TransformResult struct {
	ID       EntryID
	Entry    Entry
	Approved []ApprovedSource
}

// Transform creates a new history entry from spec and tracks provenance at
// character-interval granularity. It never mutates its input entries.
func (l *Library) Transform(spec TransformSpec) (TransformResult, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.transformLocked(spec)
}

func (l *Library) transformLocked(spec TransformSpec) (TransformResult, error) {
	n := utf8.RuneCountInString(spec.Text)
	if n == 0 {
		return TransformResult{}, ErrEmptyText
	}

	// Resolve and deduplicate inputs.
	inputs := make(map[EntryID]entryVersion, len(spec.Inputs))
	for _, id := range spec.Inputs {
		ve, ok := l.entries[id]
		if !ok {
			return TransformResult{}, fmt.Errorf("%w: %d", ErrEntryNotFound, id)
		}
		if _, dup := inputs[id]; dup {
			return TransformResult{}, fmt.Errorf("%w: entry %d", ErrDuplicateInput, id)
		}
		inputs[id] = ve.current
	}

	// Approved ranges: within bounds and mutually non-overlapping.
	if err := checkNonOverlapping(spec.ApprovedRanges, n); err != nil {
		return TransformResult{}, err
	}

	cov := newCoverage(n)

	if spec.WholeBlock {
		if len(spec.RangeMaps) != 0 {
			return TransformResult{}, fmt.Errorf("cliphist: whole-block transform cannot also specify range maps")
		}
		if len(inputs) == 0 {
			return TransformResult{}, fmt.Errorf("%w: whole-block transform needs at least one input entry", ErrOutputNotCovered)
		}
		union := make(map[SourceID]struct{})
		for _, v := range inputs {
			for _, s := range v.spans {
				for _, src := range s.Sources {
					union[src] = struct{}{}
				}
			}
		}
		// Conservative policy: every input source is attached to the
		// whole output block, including characters whose real origin was
		// only one of the inputs.
		cov.addAll(sortedSources(union))
	} else {
		for _, m := range spec.RangeMaps {
			v, ok := inputs[m.Input]
			if !ok {
				return TransformResult{}, fmt.Errorf("%w: map references entry %d which is not listed in Inputs", ErrEntryNotFound, m.Input)
			}
			if err := validateInterval(m.In, utf8.RuneCountInString(v.text)); err != nil {
				return TransformResult{}, fmt.Errorf("%w: input interval", err)
			}
			if err := validateInterval(m.Out, n); err != nil {
				return TransformResult{}, fmt.Errorf("%w: output interval", err)
			}
			srcs := sourcesIn(v.spans, m.In)
			if len(srcs) == 0 {
				return TransformResult{}, fmt.Errorf("%w: input interval %v carries no provenance", ErrOutputNotCovered, m.In)
			}
			cov.add(m.Out, srcs)
		}
		if err := cov.checkCoveredExcept(spec.ApprovedRanges); err != nil {
			return TransformResult{}, err
		}
	}

	// Approved replacement strings: independent source per range. With
	// ApprovedInherit the input mapping already placed the inherited
	// sources on these positions, so only the new source is added; without
	// inheritance the approved positions are allowed to have no input
	// mapping and the new source becomes their only provenance.
	approved := make([]ApprovedSource, 0, len(spec.ApprovedRanges))
	sortedApproved := append([]Interval(nil), spec.ApprovedRanges...)
	sortIntervals(sortedApproved)
	for _, iv := range sortedApproved {
		if iv.Len() == 0 {
			continue
		}
		if spec.ApprovedInherit {
			for p := iv.Start; p < iv.End; p++ {
				if cov.hits[p] == 0 {
					return TransformResult{}, fmt.Errorf("%w: inheriting approved range %v has no input mapping", ErrOutputNotCovered, iv)
				}
			}
		}
		src := l.allocSourceLocked()
		cov.addSource(iv, src)
		approved = append(approved, ApprovedSource{Range: iv, Source: src})
	}

	// Every output character must carry at least one source, whether it
	// arrived through an input mapping or an approved range.
	for p := 0; p < n; p++ {
		if len(cov.sets[p]) == 0 {
			return TransformResult{}, fmt.Errorf("%w: position %d", ErrOutputNotCovered, p)
		}
	}

	spans := cov.spans()
	id := l.allocEntryLocked()
	l.entries[id] = &versionedEntry{
		id:      id,
		current: entryVersion{text: spec.Text, spans: spans},
	}
	return TransformResult{
		ID:       id,
		Entry:    Entry{ID: id, Text: spec.Text, Spans: cloneSpans(spans)},
		Approved: approved,
	}, nil
}

// ConcatPart is one piece of a concatenation.
type ConcatPart struct {
	Entry EntryID
}

// Concat joins whole entries in order. It is an explicit transform whose
// range maps are derived automatically, so each output segment keeps only
// the sources of its own input entry.
func (l *Library) Concat(parts []ConcatPart) (TransformResult, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	var b strings.Builder
	inputs := make([]EntryID, 0, len(parts))
	maps := make([]RangeMap, 0, len(parts))
	offset := 0
	seen := make(map[EntryID]struct{})
	for _, p := range parts {
		ve, ok := l.entries[p.Entry]
		if !ok {
			return TransformResult{}, fmt.Errorf("%w: %d", ErrEntryNotFound, p.Entry)
		}
		if _, dup := seen[p.Entry]; dup {
			return TransformResult{}, fmt.Errorf("%w: entry %d", ErrDuplicateInput, p.Entry)
		}
		seen[p.Entry] = struct{}{}
		n := utf8.RuneCountInString(ve.current.text)
		b.WriteString(ve.current.text)
		if n > 0 {
			inputs = append(inputs, p.Entry)
			maps = append(maps, RangeMap{
				Input: p.Entry,
				In:    Interval{0, n},
				Out:   Interval{offset, offset + n},
			})
		}
		offset += n
	}
	if offset == 0 {
		return TransformResult{}, ErrEmptyText
	}
	return l.transformLocked(TransformSpec{
		Text:      b.String(),
		Inputs:    inputs,
		RangeMaps: maps,
	})
}

// Extract derives a new entry from the half-open rune interval iv of an
// existing entry, preserving its provenance.
func (l *Library) Extract(id EntryID, iv Interval) (TransformResult, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	ve, ok := l.entries[id]
	if !ok {
		return TransformResult{}, fmt.Errorf("%w: %d", ErrEntryNotFound, id)
	}
	n := utf8.RuneCountInString(ve.current.text)
	if err := validateInterval(iv, n); err != nil {
		return TransformResult{}, err
	}
	if iv.Len() == 0 {
		return TransformResult{}, ErrEmptyText
	}
	text := string([]rune(ve.current.text)[iv.Start:iv.End])
	return l.transformLocked(TransformSpec{
		Text:   text,
		Inputs: []EntryID{id},
		RangeMaps: []RangeMap{{
			Input: id,
			In:    iv,
			Out:   Interval{0, iv.Len()},
		}},
	})
}

// Replace replaces iv in entry id with an approved replacement string and
// returns the new entry plus the independent source allocated to the
// replacement. The replacement has no lineage to the replaced text. An
// empty replacement performs a deletion and returns source 0.
func (l *Library) Replace(id EntryID, iv Interval, replacement string) (TransformResult, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	ve, ok := l.entries[id]
	if !ok {
		return TransformResult{}, fmt.Errorf("%w: %d", ErrEntryNotFound, id)
	}
	runes := []rune(ve.current.text)
	n := len(runes)
	if err := validateInterval(iv, n); err != nil {
		return TransformResult{}, err
	}
	rep := []rune(replacement)
	outRunes := make([]rune, 0, n-iv.Len()+len(rep))
	outRunes = append(outRunes, runes[:iv.Start]...)
	repStart := iv.Start
	repEnd := repStart + len(rep)
	outRunes = append(outRunes, rep...)
	outRunes = append(outRunes, runes[iv.End:]...)

	spec := TransformSpec{
		Text:            string(outRunes),
		Inputs:          []EntryID{id},
		ApprovedInherit: true,
	}
	// The prefix keeps its original provenance.
	if iv.Start > 0 {
		spec.RangeMaps = append(spec.RangeMaps, RangeMap{
			Input: id,
			In:    Interval{0, iv.Start},
			Out:   Interval{0, iv.Start},
		})
	}
	// The replaced interval is mapped whole: its inherited sources cover
	// the output replacement positions, where the independent approved
	// source is added on top. When the replacement length differs, the
	// input and output interval lengths may differ; only the source union
	// of the input interval matters.
	if iv.Len() > 0 && len(rep) > 0 {
		spec.RangeMaps = append(spec.RangeMaps, RangeMap{
			Input: id,
			In:    Interval{iv.Start, iv.End},
			Out:   Interval{repStart, repEnd},
		})
	}
	// The suffix shifts by (len(rep) - len(iv)); its sources are mapped
	// to the shifted output positions.
	if iv.End < n {
		suffixLen := n - iv.End
		spec.RangeMaps = append(spec.RangeMaps, RangeMap{
			Input: id,
			In:    Interval{iv.End, n},
			Out:   Interval{repEnd, repEnd + suffixLen},
		})
	}
	if len(rep) > 0 {
		spec.ApprovedRanges = []Interval{{repStart, repEnd}}
	}
	if utf8.RuneCountInString(spec.Text) == 0 {
		return TransformResult{}, ErrEmptyText
	}
	return l.transformLocked(spec)
}
