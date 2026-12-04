package ringverify

import "fmt"

// Status is the decoder's top-level verdict.
type Status string

const (
	// StatusUnique means the observations pin down exactly one registered
	// module (all consistent hypotheses belong to that module).
	StatusUnique Status = "unique"
	// StatusReread means the library cannot safely name one module: the
	// observation is ambiguous, inconsistent, or violates the at-most-one
	// unknown contract. The caller should perform a fresh verification read.
	StatusReread Status = "reread"
)

// Reread reasons returned in Outcome.Reason.
const (
	ReasonAmbiguous        = "ambiguous_between_modules"
	ReasonNoMatch          = "no_consistent_module"
	ReasonTooManyUnknown   = "more_than_one_unknown_head"
	ReasonBadReading       = "invalid_reading_value"
	ReasonDuplicateReading = "duplicate_reading_for_head"
	ReasonUnknownHead      = "reading_for_head_not_in_plan"
	ReasonBadLength        = "vector_length_mismatch"
	ReasonNilPlan          = "nil_plan"
)

// Reading is one actual head observation. Seq is the selected head's
// Head.Index (the angle sequence number). When Unknown is true the position
// is marked as unknown and Value is ignored.
type Reading struct {
	Seq     int
	Value   Bit
	Unknown bool
}

// Match is one consistent (module, shared deviation) hypothesis.
type Match struct {
	ModuleID  string
	Deviation int
}

// Outcome is the result of Plan.Identify.
type Outcome struct {
	// Status is StatusUnique or StatusReread.
	Status Status
	// ModuleID is the unique module when Status == StatusUnique.
	ModuleID string
	// Candidates are the distinct module IDs consistent with the observation,
	// in registration order. On a unique outcome this has length one.
	Candidates []string
	// Matches lists every consistent (module, deviation) hypothesis. The
	// deviation is the single shared rotation deviation of that check.
	Matches []Match
	// UnknownSeq is the Index of the marked unknown head, if any.
	UnknownSeq *int
	// Reason explains a StatusReread outcome (empty for StatusUnique).
	Reason string
}

// IsUnique reports whether the outcome names exactly one module.
func (o Outcome) IsUnique() bool { return o.Status == StatusUnique }

func rereadOutcome(reason string, unknownSeq *int) Outcome {
	return Outcome{Status: StatusReread, Reason: reason, UnknownSeq: unknownSeq}
}

func intPtr(v int) *int { return &v }

// Identify is the required entry point: given the actual observations of the
// installed combination (at most one head unknown and its position marked),
// it returns the unique registered module or a Reread outcome.
//
// Matching enumerates one shared deviation d in D per candidate hypothesis
// and applies that same d to every selected head, matching the physical
// fact that the whole ring shares one rotation deviation in a check. Known
// coordinates must equal the expected marker bits; the marked unknown
// coordinate is treated as a wildcard.
func (p *Plan) Identify(readings []Reading) Outcome {
	if p == nil {
		return rereadOutcome(ReasonNilPlan, nil)
	}
	l := p.lib

	selectedSeq := make(map[int]bool, len(p.selected))
	for _, h := range p.selected {
		selectedSeq[h.Index] = true
	}
	bySeq := make(map[int]Reading, len(readings))
	for _, r := range readings {
		if _, dup := bySeq[r.Seq]; dup {
			return rereadOutcome(ReasonDuplicateReading, nil)
		}
		if !selectedSeq[r.Seq] {
			return rereadOutcome(ReasonUnknownHead, nil)
		}
		bySeq[r.Seq] = r
	}

	type knownCoord struct {
		rank int
		val  Bit
	}
	coords := make([]knownCoord, 0, len(p.ranks))
	unknownSeq := -1
	unknownCount := 0

	for _, rank := range p.ranks {
		seq := l.heads[l.order[rank]].Index
		r, present := bySeq[seq]
		if !present || r.Unknown {
			// A missing entry is tolerated as an explicitly unreported
			// unknown coordinate; the spec guarantees at most one.
			unknownCount++
			if unknownSeq == -1 {
				unknownSeq = seq
			}
			continue
		}
		if !r.Value.valid() {
			return rereadOutcome(ReasonBadReading, intPtr(seq))
		}
		coords = append(coords, knownCoord{rank: rank, val: r.Value})
	}

	var unknownPtr *int
	if unknownSeq != -1 {
		unknownPtr = intPtr(unknownSeq)
	}
	if unknownCount > 1 {
		return Outcome{
			Status:     StatusReread,
			Reason:     ReasonTooManyUnknown,
			UnknownSeq: unknownPtr,
		}
	}

	var matches []Match
	candidateSet := make(map[string]bool)
	candidates := make([]string, 0, len(l.modules))
	for mi := range l.modules {
		for di, d := range l.deviations {
			consistent := true
			for _, c := range coords {
				if l.vec[mi][di][c.rank] != c.val {
					consistent = false
					break
				}
			}
			if !consistent {
				continue
			}
			id := l.modules[mi].ID
			matches = append(matches, Match{ModuleID: id, Deviation: d})
			if !candidateSet[id] {
				candidateSet[id] = true
				candidates = append(candidates, id)
			}
		}
	}

	if len(candidates) == 0 {
		return Outcome{
			Status:     StatusReread,
			Reason:     ReasonNoMatch,
			Matches:    matches,
			UnknownSeq: unknownPtr,
		}
	}
	if len(candidates) == 1 {
		return Outcome{
			Status:     StatusUnique,
			ModuleID:   candidates[0],
			Candidates: candidates,
			Matches:    matches,
			UnknownSeq: unknownPtr,
		}
	}
	return Outcome{
		Status:     StatusReread,
		Reason:     ReasonAmbiguous,
		Candidates: candidates,
		Matches:    matches,
		UnknownSeq: unknownPtr,
	}
}

// IdentifyVector is a convenience entry for a complete, fully known reading
// vector aligned with SelectedHeads order (no unknown head). It is also used
// by offline simulation and tests.
func (p *Plan) IdentifyVector(values []Bit) Outcome {
	if len(values) != len(p.selected) {
		return rereadOutcome(ReasonBadLength, nil)
	}
	readings := make([]Reading, len(values))
	for i, v := range values {
		readings[i] = Reading{Seq: p.selected[i].Index, Value: v}
	}
	return p.Identify(readings)
}

// ExpectedReading returns the synthetic reading vector for moduleID at
// deviation d, aligned with SelectedHeads order. It is intended for offline
// synthesis, simulation and tests.
func (p *Plan) ExpectedReading(moduleID string, deviation int) ([]Bit, error) {
	l := p.lib
	mi := -1
	for i, m := range l.modules {
		if m.ID == moduleID {
			mi = i
			break
		}
	}
	if mi < 0 {
		return nil, fmt.Errorf("%w: unknown module ID %q", ErrInvalidInput, moduleID)
	}
	di := -1
	for i, d := range l.deviations {
		if d == deviation {
			di = i
			break
		}
	}
	if di < 0 {
		return nil, fmt.Errorf("%w: deviation %d is outside allowed set %v", ErrInvalidInput, deviation, l.deviations)
	}
	out := make([]Bit, len(p.ranks))
	for i, rank := range p.ranks {
		out[i] = l.vec[mi][di][rank]
	}
	return out, nil
}
