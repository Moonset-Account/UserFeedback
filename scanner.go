package idxscan

import (
	"encoding/json"
	"errors"
	"math"
)

// Scanner is the reentrant index skip-scan operator.
//
// It only drives a Store through Seek/Read/Next. Progress is fully captured
// by Cursor, which can be serialized (JSON) and fed to Resume on a fresh
// process to continue the exact same scan without repeating or skipping rows.
type Scanner struct {
	store Store
	specs SortSpecs
	query Query

	c2 []closedInterval // merged, sorted, disjoint
	c3 []closedInterval // may be empty

	started  bool
	finished bool

	// Prefix currently being scanned. curPrefix is meaningful once started
	// and not finished.
	curPrefix Value
	atPrefix  bool

	// Last key emitted to the caller; used for mid-tie pagination.
	lastKey Key
	hasLast bool
	emitted int64
}

// NewScanner builds an operator over store for query. The store's physical
// ordering must be supplied explicitly so a resumed scanner never has to trust
// serialized ordering data.
func NewScanner(store Store, specs SortSpecs, query Query) (*Scanner, error) {
	if err := validateSpecs(specs); err != nil {
		return nil, err
	}
	c2, err := mergeRanges(query.C2Ranges)
	if err != nil {
		return nil, err
	}
	if len(c2) == 0 {
		return nil, errors.New("idxscan: query must constrain C2 with at least one non-empty range")
	}
	c3, err := mergeRanges(query.C3Ranges)
	if err != nil {
		return nil, err
	}
	return &Scanner{
		store: store,
		specs: specs,
		query: query,
		c2:    c2,
		c3:    c3,
	}, nil
}

// ScanState is the machine state stored inside a Cursor.
type ScanState string

const (
	StateStarted  ScanState = "started"
	StateFinished ScanState = "finished"
)

// Cursor is the serializable continuation of a scan. It records the full last
// emitted composite key (including RowID) so pagination that stops in the
// middle of a tie group can resume with an exclusive seek: the tie group is
// neither repeated nor skipped.
type Cursor struct {
	State     ScanState `json:"state"`
	Specs     SortSpecs `json:"specs"`
	Query     Query     `json:"query"`
	CurPrefix Value     `json:"cur_prefix"`
	AtPrefix  bool      `json:"at_prefix"`
	LastKey   Key       `json:"last_key"`
	HasLast   bool      `json:"has_last"`
	Emitted   int64     `json:"emitted"`
}

// Cursor serializes the current continuation point.
func (s *Scanner) Cursor() Cursor {
	return Cursor{
		State:     s.state(),
		Specs:     s.specs,
		Query:     s.query,
		CurPrefix: s.curPrefix,
		AtPrefix:  s.atPrefix,
		LastKey:   s.lastKey,
		HasLast:   s.hasLast,
		Emitted:   s.emitted,
	}
}

func (s *Scanner) state() ScanState {
	if s.finished {
		return StateFinished
	}
	return StateStarted
}

// MarshalJSON returns the JSON encoding of the current cursor.
func (s *Scanner) MarshalJSON() ([]byte, error) {
	return json.Marshal(s.Cursor())
}

// Emitted returns the number of row ids produced so far.
func (s *Scanner) Emitted() int64 { return s.emitted }

// Finished reports whether the scan has consumed every matching entry.
func (s *Scanner) Finished() bool { return s.finished }

// NextPage returns up to limit row ids in physical index order together with
// the continuation cursor. limit must be positive. On a finished scanner it
// returns an empty slice and a finished cursor.
func (s *Scanner) NextPage(limit int) ([]int64, Cursor, error) {
	if limit <= 0 {
		return nil, Cursor{}, errors.New("idxscan: page limit must be positive")
	}
	if err := s.ensureStarted(); err != nil {
		return nil, Cursor{}, err
	}
	if s.finished {
		return []int64{}, s.Cursor(), nil
	}

	out := make([]int64, 0, limit)
	for len(out) < limit {
		e, err := s.store.Read()
		if errors.Is(err, ErrEOF) {
			s.finished = true
			s.atPrefix = false
			break
		}
		if err != nil {
			return nil, Cursor{}, err
		}
		k := e.Key

		// A seek landed in a later prefix: switch to it.
		if !prefixEqual(k.C1, s.curPrefix) {
			if err := s.enterPrefix(k.C1); err != nil {
				return nil, Cursor{}, err
			}
			continue
		}

		if s.beyondWindow(k) {
			// No later entry inside this prefix can match: jump to the next
			// prefix, skipping the whole tail (the long gap).
			if err := s.seekEndOfPrefix(k); err != nil {
				return nil, Cursor{}, err
			}
			continue
		}

		if s.matches(k) {
			out = append(out, k.RowID)
			s.lastKey = k
			s.hasLast = true
			s.emitted++
			s.store.Next()
			continue
		}

		// Non-matching but still inside the window: jump between merged
		// ranges with a seek whenever possible instead of walking every
		// entry. advanceTo guarantees the cursor moves strictly past k.
		if b, ok := s.reseekBoundary(k); ok {
			if err := s.advanceTo(b, k); err != nil {
				return nil, Cursor{}, err
			}
		} else {
			s.store.Next()
		}
	}

	if len(out) == 0 && !s.finished {
		// Defensive: a non-finished scan must always make progress.
		return nil, Cursor{}, errors.New("idxscan: internal scan stall")
	}
	return out, s.Cursor(), nil
}

// advanceTo seeks to boundary b and guarantees the cursor ends at a strictly
// later physical position than the entry current. If the computed boundary
// does not move the cursor forward (a direction/null corner case), it
// re-establishes current with an inclusive seek and then performs one Next,
// which always advances by exactly one physical entry (or reaches EOF). This
// is an ordering-independent termination guarantee using only the three
// primitives plus opaque position handles.
func (s *Scanner) advanceTo(b Boundary, current Key) error {
	before := s.store.Position()
	if err := s.store.Seek(b); err != nil {
		return err
	}
	if s.store.Position() > before {
		return nil
	}
	if err := s.store.Seek(Boundary{Key: current, Inclusive: true}); err != nil {
		return err
	}
	s.store.Next()
	return nil
}

// ensureStarted performs the very first positioning: a global seek to the
// physical start of the index, followed by entering the first prefix.
func (s *Scanner) ensureStarted() error {
	if s.started || s.finished {
		return nil
	}
	s.started = true
	first := Key{
		C1: smallestPhysicalValue(s.specs.C1),
		C2: smallestPhysicalValue(s.specs.C2),
		C3: smallestPhysicalValue(s.specs.C3),
	}
	if err := s.store.Seek(Boundary{Key: first, Inclusive: true}); err != nil {
		return err
	}
	e, err := s.store.Read()
	if errors.Is(err, ErrEOF) {
		s.finished = true
		return nil
	}
	if err != nil {
		return err
	}
	return s.enterPrefix(e.Key.C1)
}

// enterPrefix (re)positions the store at the first key of prefix p that can
// satisfy the C2/C3 predicates. When C3 is constrained the seek starts at its
// physical lower cut as well, which also skips a leading NULL group under
// NULLS FIRST.
func (s *Scanner) enterPrefix(p Value) error {
	s.curPrefix = p
	s.atPrefix = true
	c3Start := smallestPhysicalValue(s.specs.C3)
	if len(s.c3) > 0 {
		c3Start = physicalLowerValue(s.c3, s.specs.C3)
	}
	b := Boundary{
		Key: Key{
			C1: p,
			C2: physicalLowerValue(s.c2, s.specs.C2),
			C3: c3Start,
		},
		Inclusive: true,
	}
	return s.store.Seek(b)
}

// seekEndOfPrefix positions the store at the first key strictly after the
// current prefix. The boundary key uses an exclusive C1 comparison: C2/C3 are
// set to the physical extremes so the first differing key is the next prefix.
// RowID is pinned to MaxInt64 so that stored NULL/NULL tail keys (which only
// differ from the synthetic boundary by the RowID tie-breaker) cannot sort
// after it and trap the scan inside the same prefix.
func (s *Scanner) seekEndOfPrefix(current Key) error {
	b := Boundary{
		Key: Key{
			C1:    s.curPrefix,
			C2:    largestPhysicalValue(s.specs.C2),
			C3:    largestPhysicalValue(s.specs.C3),
			RowID: math.MaxInt64,
		},
		Inclusive: false,
	}
	if err := s.advanceTo(b, current); err != nil {
		return err
	}
	s.atPrefix = false
	return nil
}

// beyondWindow reports whether key k (known to be in the current prefix) is
// physically past every value the predicates could accept. NULLs are treated
// as beyond; the leading prefix seek already skipped NULLs that sit before the
// first candidate when NULLS FIRST applies.
func (s *Scanner) beyondWindow(k Key) bool {
	if k.C2.IsNull {
		// A NULL can only be reached at the physical tail of a prefix because
		// the prefix-entry seek starts at the first covered C2 value. Under
		// NULLS FIRST a trailing NULL never occurs (NULLs lead), so reaching
		// one here means NULLS LAST: it is genuinely past every match.
		return true
	}
	// Past the physical tail of the C2 window.
	c2Tail := windowPhysicalHigh(s.c2, s.specs.C2.Dir)
	if s.specs.C2.Dir == Asc && k.C2.Int > c2Tail {
		return true
	}
	if s.specs.C2.Dir == Desc && k.C2.Int < c2Tail {
		return true
	}
	// C2 is still inside its window. A C3 miss can only end the prefix once
	// C2 itself is on the physical-tail edge, because otherwise a later C2
	// value inside the window can still produce matches.
	if len(s.c3) == 0 || !s.c2AtPhysicalTail(k.C2.Int) {
		return false
	}
	if k.C3.IsNull {
		// Same reasoning as C2: only a NULLS LAST NULL is physically trailing.
		return !s.specs.C3.NullsFirst
	}
	c3Tail := windowPhysicalHigh(s.c3, s.specs.C3.Dir)
	if s.specs.C3.Dir == Asc && k.C3.Int > c3Tail {
		return true
	}
	if s.specs.C3.Dir == Desc && k.C3.Int < c3Tail {
		return true
	}
	return false
}

// c2AtPhysicalTail reports whether v equals the physical-tail edge of the C2
// predicate window (the last C2 value that can still match).
func (s *Scanner) c2AtPhysicalTail(v int64) bool {
	return v == windowPhysicalHigh(s.c2, s.specs.C2.Dir)
}

// matches evaluates the logical predicates on a present, in-prefix key.
func (s *Scanner) matches(k Key) bool {
	if k.C2.IsNull || !intervalContains(s.c2, k.C2.Int) {
		return false
	}
	if len(s.c3) == 0 {
		return true
	}
	if k.C3.IsNull {
		return false
	}
	return intervalContains(s.c3, k.C3.Int)
}

// reseekBoundary builds a seek that jumps from a non-matching entry to the
// next interval entry within the current prefix. C3 misses are handled before
// C2 misses: a NULL or out-of-range C3 must never skip the remaining C3
// values of the same (still matching) C2 group.
func (s *Scanner) reseekBoundary(k Key) (Boundary, bool) {
	c2InWindow := !k.C2.IsNull && intervalContains(s.c2, k.C2.Int)

	if c2InWindow && len(s.c3) > 0 {
		// Only a C3 value that misses its intervals can justify a C3 reseek.
		// A C3 already covered must fall through to the caller's Next path;
		// seeking from it cannot produce a strictly later position.
		if k.C3.IsNull || intervalContains(s.c3, k.C3.Int) {
			return Boundary{}, false
		}
		if cut, ok := nextCutAfter(s.c3, k.C3.Int, s.specs.C3.Dir); ok {
			return Boundary{
				Key: Key{
					C1: s.curPrefix,
					C2: k.C2,
					C3: IntValue(cut),
				},
				Inclusive: true,
			}, true
		}
		return Boundary{}, false
	}

	if !k.C2.IsNull {
		if cut, ok := nextCutAfter(s.c2, k.C2.Int, s.specs.C2.Dir); ok {
			c3Start := smallestPhysicalValue(s.specs.C3)
			if len(s.c3) > 0 {
				c3Start = physicalLowerValue(s.c3, s.specs.C3)
			}
			return Boundary{
				Key: Key{
					C1: s.curPrefix,
					C2: IntValue(cut),
					C3: c3Start,
				},
				Inclusive: true,
			}, true
		}
	}
	return Boundary{}, false
}

// Resume rebuilds a Scanner from a serialized cursor over a (possibly new)
// Store containing the same index data. The continuation is positioned by an
// exclusive seek on the full last key, so a page boundary landing inside a
// tie group neither repeats nor skips entries.
func Resume(store Store, c Cursor) (*Scanner, error) {
	if c.State != StateStarted && c.State != StateFinished {
		return nil, errors.New("idxscan: invalid cursor state")
	}
	if err := validateSpecs(c.Specs); err != nil {
		return nil, err
	}
	c2, err := mergeRanges(c.Query.C2Ranges)
	if err != nil {
		return nil, err
	}
	if len(c2) == 0 {
		return nil, errors.New("idxscan: cursor holds an invalid C2 query")
	}
	c3, err := mergeRanges(c.Query.C3Ranges)
	if err != nil {
		return nil, err
	}
	s := &Scanner{
		store:     store,
		specs:     c.Specs,
		query:     c.Query,
		c2:        c2,
		c3:        c3,
		started:   true,
		finished:  c.State == StateFinished,
		curPrefix: c.CurPrefix,
		atPrefix:  c.AtPrefix,
		lastKey:   c.LastKey,
		hasLast:   c.HasLast,
		emitted:   c.Emitted,
	}
	if s.finished {
		return s, nil
	}
	if !c.AtPrefix {
		return nil, errors.New("idxscan: resumable cursor must be positioned inside a prefix")
	}
	if !c.HasLast {
		// Cursor created before any row was emitted (e.g. limit handling):
		// re-enter the prefix from its predicate lower bound.
		if err := s.enterPrefix(c.CurPrefix); err != nil {
			return nil, err
		}
		return s, nil
	}
	if err := store.Seek(Boundary{Key: c.LastKey, Inclusive: false}); err != nil {
		return nil, err
	}
	return s, nil
}

// MarshalCursor is a convenience wrapper around json.Marshal.
func MarshalCursor(c Cursor) ([]byte, error) { return json.Marshal(c) }

// UnmarshalCursor is a convenience wrapper around json.Unmarshal.
func UnmarshalCursor(data []byte) (Cursor, error) {
	var c Cursor
	if err := json.Unmarshal(data, &c); err != nil {
		return Cursor{}, err
	}
	return c, nil
}
