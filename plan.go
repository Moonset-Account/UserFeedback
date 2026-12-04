package pagecodec

import (
	"errors"
	"fmt"
	"sort"
)

// ErrInfeasible is returned when no pagination and restart plan can fit the
// given page size (for example because a single absolute record plus the
// restart directory and trailer already exceeds the limit).
var ErrInfeasible = errors.New("pagecodec: no feasible page layout")

// PageResult is one encoded page in a Layout.
type PageResult struct {
	// Start is the global index of the first record covered by this page.
	Start int
	// End is the exclusive global index of the last record plus one.
	End int
	// Bytes is the complete encoded page (data + restart directory + trailer).
	Bytes []byte
	// Restarts lists the restart records of this page in directory order.
	// Record is the global record index; Offset is the actual byte offset
	// inside Bytes where that restart record begins.
	Restarts []RestartPoint
}

// Layout is the result of Encode: an optimized sequence of pages together
// with the frequency-weighted read cost of the chosen plan.
type Layout struct {
	records  []Record
	weights  []int64
	pageSize int
	pages    []PageResult
	cost     int64
}

// Encode chooses pagination and restart points for recs under pageSize and
// returns the encoded Layout. weights[i] is the non-negative access frequency
// of record i; a nil weights slice is treated as all-zero (the optimizer then
// minimizes feasibility-related choices and any feasible plan is optimal).
//
// The optimization is an exact dynamic program over the record sequence.
// For every record i the DP considers three decisions: ordinary delta record
// in the current page, interior restart of the current page, or a page break
// that starts a new page with i as its absolute restart. A DP state carries
// the current restart, the open page's data offset, accumulated directory
// entry bytes and restart count, so the varint width growth at offset/count
// digit boundaries is accounted for exactly when enforcing pageSize. States
// with identical keys merge on the best cost; an exact per-restart dominance
// prune keeps the frontier small without dropping the optimum.
//
// The primary objective is the statement's weighted number of bytes scanned
// from each record's nearest restart to the record itself. Ties are broken
// by deterministic state-key order, so repeated runs yield identical bytes.
func Encode(recs []Record, weights []int64, pageSize int) (*Layout, error) {
	if pageSize <= 0 {
		return nil, &InvalidInputError{Index: -1, Reason: "page size must be positive"}
	}
	if len(weights) != 0 && len(weights) != len(recs) {
		return nil, &InvalidInputError{Index: -1, Reason: "weights length must match records length"}
	}
	for i, w := range weights {
		if w < 0 {
			return nil, &InvalidInputError{Index: i, Reason: "access frequencies must be non-negative"}
		}
	}
	if err := validateSequence(recs); err != nil {
		return nil, err
	}

	n := len(recs)
	layout := &Layout{
		records:  append([]Record(nil), recs...),
		weights:  append([]int64(nil), weights...),
		pageSize: pageSize,
		pages:    nil,
		cost:     0,
	}
	if n == 0 {
		return layout, nil
	}
	if len(layout.weights) == 0 {
		layout.weights = make([]int64, n)
	}

	absLenArr := make([]int, n)
	deltaLenArr := make([]int, n)
	prefixDelta := make([]int64, n) // prefixDelta[i] = sum of deltaLen[1..i]
	for i, r := range recs {
		absLenArr[i] = absLen(r)
		if i > 0 {
			deltaLenArr[i] = deltaLen(r, recs[i-1])
			prefixDelta[i] = prefixDelta[i-1] + int64(deltaLenArr[i])
		}
	}
	// restartCoeff[p] = absLen[p] - prefixDelta[p]. For a target i read from
	// restart p the scanned byte count is prefixDelta[i] + restartCoeff[p].
	readBytes := func(p, i int) int64 {
		return prefixDelta[i] + int64(absLenArr[p]) - prefixDelta[p]
	}

	// ---- Dynamic program -------------------------------------------------

	pageSizeOfKey := func(k dKey) int {
		return k.off + k.dir + uvarintLen(uint64(k.nr)) + TrailerLen
	}
	pageFits := func(k dKey) bool {
		return pageSizeOfKey(k) <= pageSize
	}
	insert := func(m map[dKey]*dState, k dKey, s *dState) {
		if ex, ok := m[k]; !ok || s.cost < ex.cost {
			m[k] = s
		}
	}
	keyLess := func(a, b dKey) bool {
		if a.p != b.p {
			return a.p < b.p
		}
		if a.off != b.off {
			return a.off < b.off
		}
		if a.dir != b.dir {
			return a.dir < b.dir
		}
		return a.nr < b.nr
	}

	// Record 0 always starts the first page as an absolute restart at offset 0.
	firstKey := dKey{p: 0, off: absLenArr[0], dir: uvarintLen(0), nr: 1}
	if !pageFits(firstKey) {
		return nil, fmt.Errorf("%w: record 0 alone needs %d bytes but page size is %d",
			ErrInfeasible, pageSizeOfKey(firstKey), pageSize)
	}
	cur := map[dKey]*dState{
		firstKey: {key: firstKey, cost: layout.weights[0] * int64(absLenArr[0]),
			act: action{kind: actStart, rec: 0}},
	}

	for i := 1; i < n; i++ {
		states := make([]*dState, 0, len(cur))
		for _, s := range cur {
			states = append(states, s)
		}
		sort.Slice(states, func(a, b int) bool { return keyLess(states[a].key, states[b].key) })

		next := make(map[dKey]*dState)
		w := layout.weights[i]
		for _, s := range states {
			k := s.key

			// Choice 1: record i is a normal delta record in the current page.
			nk := dKey{p: k.p, off: k.off + deltaLenArr[i], dir: k.dir, nr: k.nr}
			if pageFits(nk) {
				c := s.cost + w*readBytes(k.p, i)
				insert(next, nk, &dState{key: nk, cost: c, par: s,
					act: action{kind: actNormal, rec: i}})
			}

			// Choice 2: record i is an interior restart of the current page.
			// Its directory entry stores the offset where record i begins,
			// which is the current data offset before adding its bytes.
			entryWidth := uvarintLen(uint64(k.off))
			rk := dKey{p: i, off: k.off + absLenArr[i], dir: k.dir + entryWidth, nr: k.nr + 1}
			if pageFits(rk) {
				c := s.cost + w*int64(absLenArr[i])
				insert(next, rk, &dState{key: rk, cost: c, par: s,
					act: action{kind: actRestart, rec: i}})
			}

			// Choice 3: close the current page before i and start a new page
			// whose first record i is an absolute restart at offset 0.
			if pageFits(k) {
				bk := dKey{p: i, off: absLenArr[i], dir: uvarintLen(0), nr: 1}
				if pageFits(bk) {
					c := s.cost + w*int64(absLenArr[i])
					insert(next, bk, &dState{key: bk, cost: c, par: s,
						act: action{kind: actBreak, rec: i}})
				}
			}
		}
		if len(next) == 0 {
			return nil, fmt.Errorf("%w: no plan covers record %d within page size %d",
				ErrInfeasible, i, pageSize)
		}
		// Exact dominance pruning keeps the state space bounded without
		// dropping any optimal continuation.
		cur = pruneDominant(next)
	}

	// Close the final open page and pick the cheapest complete plan. Ties are
	// broken by the deterministic state-key order so repeated runs produce
	// identical bytes.
	var best *dState
	for _, s := range cur {
		if !pageFits(s.key) {
			continue
		}
		if best == nil || s.cost < best.cost ||
			(s.cost == best.cost && keyLess(s.key, best.key)) {
			best = s
		}
	}
	if best == nil {
		return nil, fmt.Errorf("%w: final page cannot be closed within page size %d", ErrInfeasible, pageSize)
	}

	// ---- Reconstruct the action chain and build pages --------------------

	acts := make([]action, 0, n)
	for s := best; s != nil; s = s.par {
		acts = append(acts, s.act)
	}
	reverseActions(acts)
	if len(acts) != n || acts[0].kind != actStart || acts[0].rec != 0 {
		return nil, errors.New("pagecodec: internal error: invalid DP reconstruction")
	}

	type pagePlan struct {
		start    int
		end      int // inclusive
		restarts []int
	}
	var plans []*pagePlan
	cp := &pagePlan{start: 0, restarts: []int{0}}
	for _, a := range acts[1:] {
		switch a.kind {
		case actBreak:
			cp.end = a.rec - 1
			plans = append(plans, cp)
			cp = &pagePlan{start: a.rec, restarts: []int{a.rec}}
		case actRestart:
			cp.restarts = append(cp.restarts, a.rec)
		case actNormal:
			// nothing
		default:
			return nil, fmt.Errorf("pagecodec: internal error: unknown action %d", a.kind)
		}
	}
	cp.end = n - 1
	plans = append(plans, cp)

	totalCost := int64(0)
	for _, pp := range plans {
		recsPage := recs[pp.start : pp.end+1]
		localRestarts := make([]int, len(pp.restarts))
		for j, g := range pp.restarts {
			localRestarts[j] = g - pp.start
		}
		raw, offsets, err := EncodePage(recsPage, localRestarts)
		if err != nil {
			return nil, err
		}
		if len(raw) > pageSize {
			return nil, fmt.Errorf("%w: page [%d,%d] is %d bytes > page size %d",
				ErrInfeasible, pp.start, pp.end, len(raw), pageSize)
		}
		pr := PageResult{Start: pp.start, End: pp.end + 1, Bytes: raw,
			Restarts: make([]RestartPoint, 0, len(pp.restarts))}
		for j, g := range pp.restarts {
			pr.Restarts = append(pr.Restarts, RestartPoint{Record: g, Offset: offsets[j]})
		}
		layout.pages = append(layout.pages, pr)

		// Independent recomputation of the objective for this page.
		ri := 0
		for i := pp.start; i <= pp.end; i++ {
			for ri+1 < len(pp.restarts) && pp.restarts[ri+1] <= i {
				ri++
			}
			p := pp.restarts[ri]
			totalCost += layout.weights[i] * readBytes(p, i)
		}
	}
	if totalCost != best.cost {
		return nil, fmt.Errorf("pagecodec: internal error: cost mismatch dp=%d rebuilt=%d",
			best.cost, totalCost)
	}
	layout.cost = totalCost
	return layout, nil
}

// dKey is the DP state summary of the currently open page.
type dKey struct {
	p   int // current nearest restart (global index, inside the open page)
	off int // data-section bytes accumulated in the open page
	dir int // bytes of restart offset entries accumulated (excluding count)
	nr  int // number of restarts in the open page
}

// dState is one DP node: its key, the accumulated objective cost and the
// linked-list parent used to reconstruct the chosen actions.
type dState struct {
	key  dKey
	cost int64
	par  *dState
	act  action
}

// pruneDominant removes dominated DP states at one layer. States are grouped
// by the current nearest restart p: for equal p, every future cost increment
// depends only on p and on the future decisions, and resource evolution is
// monotone in (off, dir, nr). States are sorted by the resource dimensions;
// an earlier state A with dir/nr no larger than B's and cost no larger than
// B's can replay any continuation of B with no worse feasibility and cost,
// so B is discarded. The pruning is exact for the stated objective.
func pruneDominant(in map[dKey]*dState) map[dKey]*dState {
	groups := make(map[int][]*dState)
	for _, s := range in {
		groups[s.key.p] = append(groups[s.key.p], s)
	}
	out := make(map[dKey]*dState, len(in))
	for _, g := range groups {
		sort.Slice(g, func(a, b int) bool {
			ka, kb := g[a].key, g[b].key
			if ka.off != kb.off {
				return ka.off < kb.off
			}
			if ka.dir != kb.dir {
				return ka.dir < kb.dir
			}
			return ka.nr < kb.nr
		})
		for i, b := range g {
			dominated := false
			for j := 0; j < i; j++ {
				a := g[j]
				if a.key.dir <= b.key.dir && a.key.nr <= b.key.nr && a.cost <= b.cost {
					dominated = true
					break
				}
			}
			if !dominated {
				out[b.key] = b
			}
		}
	}
	return out
}

// actionKind labels the decision taken for one record in the DP.
type actionKind int

const (
	actStart   actionKind = iota // record 0: first page, absolute restart
	actNormal                    // ordinary delta record
	actRestart                   // interior restart in the current page
	actBreak                     // page break before this record; it is a page-start restart
)

type action struct {
	kind actionKind
	rec  int
}

func reverseActions(a []action) {
	for i, j := 0, len(a)-1; i < j; i, j = i+1, j-1 {
		a[i], a[j] = a[j], a[i]
	}
}

// Cost returns the minimized frequency-weighted number of bytes scanned from
// each record's nearest restart to the record itself.
func (l *Layout) Cost() int64 { return l.cost }

// PageSize returns the configured maximum page size in bytes.
func (l *Layout) PageSize() int { return l.pageSize }

// Pages returns the encoded pages in record order. The returned slice and the
// byte slices inside it are owned by the Layout and must not be modified.
func (l *Layout) Pages() []PageResult { return l.pages }

// Records returns a copy of the input records in original order.
func (l *Layout) Records() []Record { return append([]Record(nil), l.records...) }

// PageCount returns the number of encoded pages.
func (l *Layout) PageCount() int { return len(l.pages) }

// pageIndexFor returns the index of the page covering global record index i.
func (l *Layout) pageIndexFor(i int) int {
	return sort.Search(len(l.pages), func(k int) bool {
		return l.pages[k].End > i
	})
}

// Read randomly reads back the record with the given global index using the
// restart directory: it locates the nearest restart at or before the target,
// seeks to that restart's actual byte offset and decodes only the span up to
// the target. The full record stream is never scanned.
func (l *Layout) Read(globalIndex int) (Record, error) {
	if globalIndex < 0 || globalIndex >= len(l.records) {
		return Record{}, &InvalidInputError{Index: globalIndex, Reason: "record index out of range"}
	}
	if len(l.pages) == 0 {
		return Record{}, ErrPage
	}
	pi := l.pageIndexFor(globalIndex)
	if pi >= len(l.pages) {
		return Record{}, ErrPage
	}
	pg := &l.pages[pi]
	local := globalIndex - pg.Start

	ord := sort.Search(len(pg.Restarts), func(k int) bool {
		return pg.Restarts[k].Record > globalIndex
	}) - 1
	if ord < 0 {
		return Record{}, ErrPage
	}
	rp := pg.Restarts[ord]
	restartLocal := rp.Record - pg.Start
	if restartLocal > local {
		return Record{}, ErrPage
	}
	return decodeSpan(pg.Bytes, rp.Offset, local-restartLocal+1)
}

// ReadByAddr finds the record with the given strictly increasing logical
// address and returns it together with its global index.
func (l *Layout) ReadByAddr(addr uint64) (Record, int, error) {
	i := sort.Search(len(l.records), func(k int) bool {
		return l.records[k].Addr >= addr
	})
	if i >= len(l.records) || l.records[i].Addr != addr {
		return Record{}, -1, &InvalidInputError{Index: -1, Reason: "logical address not found"}
	}
	r, err := l.Read(i)
	if err != nil {
		return Record{}, -1, err
	}
	return r, i, nil
}
