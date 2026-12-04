package secalloc

import (
	"fmt"
	"sort"
)

// spanSet tracks the half-open byte ranges of live buffers.
type spanSet struct {
	spans []Segment
}

func (s *spanSet) overlaps(start, length int) bool {
	end := start + length
	for _, sp := range s.spans {
		if sp.Start < end && sp.Start+sp.Length > start {
			return true
		}
	}
	return false
}

func (s *spanSet) add(start, length int) {
	s.spans = append(s.spans, Segment{Start: start, Length: length})
	sort.Slice(s.spans, func(i, j int) bool { return s.spans[i].Start < s.spans[j].Start })
}

func (s *spanSet) remove(start, length int) {
	keep := s.spans[:0]
	for _, sp := range s.spans {
		if sp.Start == start && sp.Length == length {
			continue
		}
		keep = append(keep, sp)
	}
	s.spans = keep
}

// state is the mutable replay state: a byte-granular tag map plus live buffers.
type state struct {
	cfg    Config
	owners []Tenant
	bufs   map[int]*BufferView
	spans  spanSet
}

func newState(cfg Config) *state {
	return &state{
		cfg:    cfg,
		owners: make([]Tenant, cfg.ArenaSize),
		bufs:   make(map[int]*BufferView),
	}
}

// needsWipeAt reports whether byte i carries residue that must not be handed
// to tenant: another tenant's data.  Virgin bytes were never written by any
// tenant and reveal nothing, so they never need wiping.
func (st *state) needsWipeAt(i int, tenant Tenant) bool {
	return st.owners[i] != tenant && st.owners[i] != Virgin
}

// foreignHull returns the smallest Align-aligned range [hStart, hEnd) covering
// every other-tenant byte of [s, e).  A negative hStart means nothing needs to
// be wiped.  ok is false when the hull would leave the arena.
func (st *state) foreignHull(s, e int, tenant Tenant) (hStart, hEnd int, ok bool) {
	if e < s || e > len(st.owners) {
		return 0, 0, false
	}
	first, last := -1, -1
	for i := s; i < e; i++ {
		if st.needsWipeAt(i, tenant) {
			if first < 0 {
				first = i
			}
			last = i
		}
	}
	if first < 0 {
		return -1, -1, true
	}
	a := st.cfg.Align
	hStart = first / a * a
	hEnd = ((last + a) / a) * a
	if hEnd > len(st.owners) || hStart >= hEnd {
		return 0, 0, false
	}
	return hStart, hEnd, true
}

// hullCrossesLive reports whether [hStart, hEnd) touches a live buffer other
// than self.
func (st *state) hullCrossesLive(hStart, hEnd int, self *BufferView) bool {
	for _, b := range st.bufs {
		if b == self {
			continue
		}
		if b.Start < hEnd && b.Start+b.Size > hStart {
			return true
		}
	}
	return false
}

func (st *state) clearRange(start, end int) int {
	for i := start; i < end; i++ {
		st.owners[i] = Virgin
	}
	return end - start
}

func (st *state) tagRange(start, end int, tenant Tenant) {
	for i := start; i < end; i++ {
		st.owners[i] = tenant
	}
}

// tagRuns splits [s, e) into runs of equal owner tag.
func (st *state) tagRuns(s, e int) []Segment {
	if s < 0 || e > len(st.owners) || s >= e {
		return []Segment{}
	}
	out := []Segment{}
	cur, start := st.owners[s], s
	for i := s + 1; i < e; i++ {
		if st.owners[i] != cur {
			out = append(out, Segment{Tenant: cur, Start: start, Length: i - start})
			cur, start = st.owners[i], i
		}
	}
	return append(out, Segment{Tenant: cur, Start: start, Length: e - start})
}

// tenantRuns returns the runs of [s, e) still tagged tenant.
func (st *state) tenantRuns(s, e int, tenant Tenant) []Segment {
	out := []Segment{}
	for _, r := range st.tagRuns(s, e) {
		if r.Tenant == tenant {
			out = append(out, r)
		}
	}
	return out
}

// clipRuns removes the part of each run that falls inside [hStart, hEnd).
func clipRuns(runs []Segment, hStart, hEnd int) []Segment {
	if hStart < 0 {
		return runs
	}
	out := []Segment{}
	for _, r := range runs {
		s, e := r.Start, r.Start+r.Length
		if s < hStart {
			ke := e
			if ke > hStart {
				ke = hStart
			}
			out = append(out, Segment{Tenant: r.Tenant, Start: s, Length: ke - s})
		}
		if e > hEnd {
			bs := s
			if bs < hEnd {
				bs = hEnd
			}
			out = append(out, Segment{Tenant: r.Tenant, Start: bs, Length: e - bs})
		}
	}
	return out
}

// place makes a buffer live at start.  The capture order is:
//
//  1. record the visible initial tags of the buffer (before any write),
//  2. compute the aligned hull of foreign residue inside the buffer,
//  3. reject the placement if that hull would touch another live buffer,
//  4. wipe the hull (only whole Align-width segments),
//  5. write the tenant's tag over the whole buffer.
//
// A rejected placement is never partially applied.
func (st *state) place(start, size, id int, tenant Tenant) (Action, error) {
	if size <= 0 {
		return Action{}, fmt.Errorf("allocation size %d must be positive", size)
	}
	if tenant <= Virgin {
		return Action{}, fmt.Errorf("allocation tenant %d must be positive", int(tenant))
	}
	end := start + size
	if start < 0 || end > len(st.owners) {
		return Action{}, fmt.Errorf("allocation [%d,%d) is outside the arena of %d bytes",
			start, end, len(st.owners))
	}
	if _, dup := st.bufs[id]; dup {
		return Action{}, fmt.Errorf("buffer id %d is already live", id)
	}
	if st.spans.overlaps(start, size) {
		return Action{}, fmt.Errorf("allocation [%d,%d) overlaps a live buffer", start, end)
	}

	visible := st.tagRuns(start, end)
	hStart, hEnd, ok := st.foreignHull(start, end, tenant)
	if !ok {
		return Action{}, fmt.Errorf("aligned erase hull of [%d,%d) leaves the arena", start, end)
	}
	if hStart >= 0 && st.hullCrossesLive(hStart, hEnd, nil) {
		return Action{}, fmt.Errorf(
			"aligned erase hull [%d,%d) would overwrite another live buffer", hStart, hEnd)
	}

	recovered := clipRuns(st.tenantRuns(start, end, tenant), hStart, hEnd)
	action := Action{
		Start:      start,
		Size:       size,
		Visible:    visible,
		Recovered:  recovered,
		EraseStart: -1,
	}
	if hStart >= 0 {
		action.EraseStart = hStart
		action.EraseLen = st.clearRange(hStart, hEnd)
	}
	st.tagRange(start, end, tenant)
	st.spans.add(start, size)
	st.bufs[id] = &BufferView{ID: id, Tenant: tenant, Start: start, Size: size}
	return action, nil
}

// zero performs a background zero request over [start, start+length).  It must
// be Align-aligned and must not touch any live buffer.
func (st *state) zero(start, length int) (Action, error) {
	if length <= 0 {
		return Action{}, fmt.Errorf("zero length %d must be positive", length)
	}
	end := start + length
	if start < 0 || end > len(st.owners) {
		return Action{}, fmt.Errorf("zero range [%d,%d) is outside the arena", start, end)
	}
	if start%st.cfg.Align != 0 || end%st.cfg.Align != 0 {
		return Action{}, fmt.Errorf("zero range [%d,%d) is not aligned to %d",
			start, end, st.cfg.Align)
	}
	if st.spans.overlaps(start, length) {
		return Action{}, fmt.Errorf("zero range [%d,%d) covers a live buffer", start, end)
	}
	n := st.clearRange(start, end)
	return Action{Start: start, Size: length, ZeroStart: start, ZeroLen: n}, nil
}

// shrink reduces a live buffer in place.  The released tail keeps its byte-by-
// byte tenant markers; nothing is cleared.
func (st *state) shrink(id, size int) (Action, error) {
	b, ok := st.bufs[id]
	if !ok {
		return Action{}, fmt.Errorf("shrink of unknown buffer %d", id)
	}
	if size <= 0 || size > b.Size {
		return Action{}, fmt.Errorf("shrink of buffer %d to %d is outside [1,%d]", id, size, b.Size)
	}
	st.spans.remove(b.Start, b.Size)
	b.Size = size
	st.spans.add(b.Start, size)
	return Action{Start: b.Start, Size: size}, nil
}

// free releases a buffer without clearing any tags: the released interval
// keeps its byte-by-byte tenant markers as residue that the same tenant may
// later recover.
func (st *state) free(id int) (Action, error) {
	b, ok := st.bufs[id]
	if !ok {
		return Action{}, fmt.Errorf("free of unknown buffer %d", id)
	}
	st.spans.remove(b.Start, b.Size)
	delete(st.bufs, id)
	return Action{Start: b.Start, Size: b.Size}, nil
}

// liveViews returns live buffers in a deterministic order.
func (st *state) liveViews() []BufferView {
	out := make([]BufferView, 0, len(st.bufs))
	for _, b := range st.bufs {
		out = append(out, *b)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID < out[j].ID })
	return out
}

// candidateStarts enumerates every start offset a request may be attempted at.
// Only allocations have a choice; all other requests have exactly one outcome.
func candidateStarts(st *state, req Request) []int {
	if req.Kind != OpAlloc {
		return []int{-1}
	}
	out := make([]int, 0, len(st.owners))
	for s := 0; s+req.Size <= len(st.owners); s++ {
		out = append(out, s)
	}
	return out
}

// apply runs one request at one start.  A start of -1 for an allocation means
// the allocation is deliberately left unplaced (a recorded failure).
func apply(st *state, req Request, start int) (Action, error) {
	switch req.Kind {
	case OpAlloc:
		if start < 0 {
			return Action{}, fmt.Errorf("allocation not placed")
		}
		return st.place(start, req.Size, req.ID, req.Tenant)
	case OpShrink:
		return st.shrink(req.ID, req.Size)
	case OpFree:
		return st.free(req.ID)
	case OpZero:
		return st.zero(req.Start, req.Length)
	default:
		return Action{}, fmt.Errorf("unknown request kind %d", uint8(req.Kind))
	}
}

func cloneState(st *state) *state {
	cp := &state{
		cfg:    st.cfg,
		owners: append([]Tenant(nil), st.owners...),
		bufs:   make(map[int]*BufferView, len(st.bufs)),
		spans:  spanSet{spans: append([]Segment(nil), st.spans.spans...)},
	}
	for k, v := range st.bufs {
		c := *v
		cp.bufs[k] = &c
	}
	return cp
}

// zeroBytes is the number of bytes this action writes to zero.
func (a Action) zeroBytes() int { return a.EraseLen + a.ZeroLen }
