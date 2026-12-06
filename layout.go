package blockshrink

import (
	"fmt"
	"sort"
)

// mergeRanges merges sorted, possibly adjacent/overlapping ranges into
// disjoint sorted ranges.
func mergeRanges(rs []BlockRange) []BlockRange {
	if len(rs) == 0 {
		return nil
	}
	cp := append([]BlockRange(nil), rs...)
	sort.Slice(cp, func(i, j int) bool {
		if cp[i].Start != cp[j].Start {
			return cp[i].Start < cp[j].Start
		}
		return cp[i].Length < cp[j].Length
	})
	out := make([]BlockRange, 0, len(cp))
	cur := cp[0]
	for _, r := range cp[1:] {
		if r.Start <= cur.End() { // overlap or adjacent
			if r.End() > cur.End() {
				cur.Length = int64(r.End() - cur.Start)
			}
		} else {
			out = append(out, cur)
			cur = r
		}
	}
	out = append(out, cur)
	return out
}

// complement returns the sorted disjoint ranges inside [lo, hi) not covered
// by the given disjoint (possibly adjacent) occupied ranges.
func complement(occupied []BlockRange, lo, hi BlockID) []BlockRange {
	occ := mergeRanges(occupied)
	var free []BlockRange
	cur := lo
	for _, r := range occ {
		if r.End() <= lo || r.Start >= hi {
			continue
		}
		if r.Start > cur {
			free = append(free, BlockRange{Start: cur, Length: int64(r.Start - cur)})
		}
		if r.End() > cur {
			cur = r.End()
		}
		if cur >= hi {
			break
		}
	}
	if cur < hi {
		free = append(free, BlockRange{Start: cur, Length: int64(hi - cur)})
	}
	return free
}

// freeList is a sorted set of disjoint free intervals with allocation and
// release operations used by the planning simulation.
type freeList struct {
	gaps []BlockRange
}

func newFreeList(gaps []BlockRange) *freeList {
	return &freeList{gaps: mergeRanges(gaps)}
}

// contains reports whether the whole range is currently free.
func (f *freeList) contains(r BlockRange) bool {
	if r.Length <= 0 {
		return false
	}
	for _, g := range f.gaps {
		if g.Contains(r.Start) && r.End() <= g.End() {
			return true
		}
	}
	return false
}

// findSmallestFit returns the smallest free gap (by length) that can hold
// length blocks, left-aligned placement is performed by the caller via
// allocate.
func (f *freeList) findSmallestFit(length int64, preferOutside BlockID) (BlockRange, bool) {
	var best BlockRange
	found := false
	bestOutside := false
	for _, g := range f.gaps {
		if g.Length < length {
			continue
		}
		outside := g.Start >= preferOutside
		if !found {
			best, found, bestOutside = g, true, outside
			continue
		}
		if outside != bestOutside {
			// Prefer gaps outside the prefix tail boundary regardless of size.
			if outside && !bestOutside {
				best, bestOutside = g, true
			}
			continue
		}
		if g.Length < best.Length {
			best = g
		}
	}
	if !found {
		return BlockRange{}, false
	}
	return BlockRange{Start: best.Start, Length: length}, true
}

// allocate removes exactly r from the free set; r must be fully free.
func (f *freeList) allocate(r BlockRange) error {
	for i, g := range f.gaps {
		if g.Contains(r.Start) && r.End() <= g.End() {
			var next []BlockRange
			if g.Start < r.Start {
				next = append(next, BlockRange{Start: g.Start, Length: int64(r.Start - g.Start)})
			}
			if r.End() < g.End() {
				next = append(next, BlockRange{Start: r.End(), Length: int64(g.End() - r.End())})
			}
			f.gaps = append(append(append([]BlockRange{}, f.gaps[:i]...), next...), f.gaps[i+1:]...)
			return nil
		}
	}
	return fmt.Errorf("range %s is not fully free", r)
}

// release adds r back to the free set and merges neighbours.
func (f *freeList) release(r BlockRange) {
	f.gaps = mergeRanges(append(f.gaps, r))
}

// maxGap returns the largest free gap length.
func (f *freeList) maxGap() int64 {
	var m int64
	for _, g := range f.gaps {
		if g.Length > m {
			m = g.Length
		}
	}
	return m
}

// normRun is the planner's internal canonical run.
type normRun struct {
	id     RunID
	length int64
	init   BlockRange
	refs   []MappingRef
	data   []byte
	shared bool
}

// normalize validates the request and groups segments into canonical runs.
func normalize(req Request) ([]BlockRange, []string, []*normRun, error) {
	if req.TotalBlocks <= 0 {
		return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: "TotalBlocks must be positive"}
	}
	if req.PrefixLength < 0 || req.PrefixLength > req.TotalBlocks {
		return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("PrefixLength %d must be within [0,TotalBlocks=%d]", req.PrefixLength, req.TotalBlocks)}
	}
	if req.TransitBlocks < 0 {
		return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: "TransitBlocks must be non-negative"}
	}
	if len(req.Segments) == 0 {
		return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: "at least one Segment mapping is required"}
	}
	bs := req.BlockSize
	if bs <= 0 {
		bs = 64
	}

	// Fixed blocks: explicit ids plus ranges, merged.
	var fixedRaw []BlockRange
	for _, b := range req.Fixed {
		if b < 0 || b >= BlockID(req.TotalBlocks) {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("fixed block %d outside volume [0,%d)", b, req.TotalBlocks)}
		}
		fixedRaw = append(fixedRaw, BlockRange{Start: b, Length: 1})
	}
	for _, r := range req.FixedRanges {
		if r.Length <= 0 {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: "fixed range has non-positive length"}
		}
		if r.Start < 0 || r.End() > BlockID(req.TotalBlocks) {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("fixed range %s outside volume", r)}
		}
		fixedRaw = append(fixedRaw, r)
	}
	fixed := mergeRanges(fixedRaw)

	// Validate segments and per-view logical ranges.
	viewLogical := map[string][]BlockRange{}
	type physSeg struct {
		idx int
		r   BlockRange
	}
	var physSegs []physSeg
	for i, s := range req.Segments {
		if s.View == "" {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("segment %d has empty View", i)}
		}
		if s.Length <= 0 {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("segment %d view %q has non-positive Length", i, s.View)}
		}
		if s.Logical < 0 {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("segment %d has negative Logical", i)}
		}
		pr := BlockRange{Start: s.Phys, Length: s.Length}
		if pr.Start < 0 || pr.End() > BlockID(req.TotalBlocks) {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("segment %d physical range %s outside volume [0,%d)", i, pr, req.TotalBlocks)}
		}
		if len(s.Data) > 0 && int64(len(s.Data)) != s.Length*int64(bs) {
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("segment %d data length %d != Length*BlockSize (%d)", i, len(s.Data), s.Length*int64(bs))}
		}
		lr := BlockRange{Start: BlockID(s.Logical), Length: s.Length}
		for _, ex := range viewLogical[s.View] {
			if lr.Overlaps(ex) {
				return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("view %q has overlapping logical ranges %s and %s", s.View, ex, lr)}
			}
		}
		viewLogical[s.View] = append(viewLogical[s.View], lr)
		physSegs = append(physSegs, physSeg{idx: i, r: pr})
	}

	// Physical mapping consistency: no partial overlaps; identical ranges
	// are the sharing groups.
	ps := append([]physSeg(nil), physSegs...)
	sort.Slice(ps, func(i, j int) bool {
		if ps[i].r.Start != ps[j].r.Start {
			return ps[i].r.Start < ps[j].r.Start
		}
		return ps[i].r.Length < ps[j].r.Length
	})
	for i := 1; i < len(ps); i++ {
		prev, cur := ps[i-1].r, ps[i].r
		if cur.Start < prev.End() {
			if cur == prev {
				continue // exact sharing group, handled below
			}
			return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("physical ranges %s and %s partially overlap; only identical shared runs are supported", prev, cur)}
		}
	}

	// Fixed vs mapped overlap.
	for _, fs := range fixed {
		for _, p := range physSegs {
			if fs.Overlaps(p.r) {
				return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("fixed metadata range %s overlaps mapped segment physical range %s", fs, p.r)}
			}
		}
	}

	// Group by exact physical range, assign RunIDs in ascending phys order.
	groups := map[string]*normRun{}
	var order []BlockRange
	key := func(r BlockRange) string { return fmt.Sprintf("%d:%d", r.Start, r.Length) }
	for _, p := range physSegs {
		s := req.Segments[p.idx]
		k := key(p.r)
		g, ok := groups[k]
		if !ok {
			g = &normRun{length: s.Length, init: p.r}
			groups[k] = g
			order = append(order, p.r)
		}
		ref := MappingRef{SegmentIndex: p.idx, View: s.View, Logical: s.Logical, Length: s.Length}
		// Avoid duplicate refs if the exact same segment appears twice.
		dup := false
		for _, rf := range g.refs {
			if rf.SegmentIndex == ref.SegmentIndex {
				dup = true
				break
			}
		}
		if !dup {
			g.refs = append(g.refs, ref)
		}
		if len(s.Data) > 0 {
			if g.data != nil && string(g.data) != string(s.Data) {
				return nil, nil, nil, &PlanError{Code: ReasonInvalidInput, Message: fmt.Sprintf("shared run at %s has conflicting payloads", p.r)}
			}
			g.data = append([]byte(nil), s.Data...)
		}
	}
	sort.Slice(order, func(i, j int) bool { return order[i].Start < order[j].Start })
	runs := make([]*normRun, 0, len(order))
	for i, r := range order {
		g := groups[key(r)]
		g.id = RunID(fmt.Sprintf("run-%d", i))
		sort.Slice(g.refs, func(a, b int) bool {
			if g.refs[a].View != g.refs[b].View {
				return g.refs[a].View < g.refs[b].View
			}
			return g.refs[a].Logical < g.refs[b].Logical
		})
		g.shared = len(g.refs) > 1
		runs = append(runs, g)
	}
	return fixed, viewKeys(viewLogical), runs, nil
}

func viewKeys(m map[string][]BlockRange) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// prefixSegments returns the fixed-free contiguous segments of [0,P).
func prefixSegments(fixed []BlockRange, P BlockID) []BlockRange {
	return complement(fixed, 0, P)
}
