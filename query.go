package idxscan

import (
	"errors"
	"math"
	"sort"
)

// Range is a logical predicate range on one constrained column, expressed in
// the column's integer value domain (NULLs never satisfy any range).
//
// A nil End means "no upper bound". Bounds may independently be open or
// closed. Multiple ranges are allowed and may overlap; the operator merges
// them before scanning so that overlapping predicates cannot produce
// duplicate rows.
type Range struct {
	Start          int64
	StartInclusive bool
	End            *int64
	EndInclusive   bool
}

// Query constrains only the two trailing index columns. C2 must carry at
// least one range (it is the leading constrained column); C3 ranges are
// optional. Either list may contain mutually overlapping ranges.
type Query struct {
	C2Ranges []Range
	C3Ranges []Range
}

// closedInterval is a range normalized to the closed integer domain.
type closedInterval struct {
	lo int64
	hi int64 // math.MaxInt64 represents an unbounded upper end
}

// normalizeRange converts a logical range to a closed integer interval.
// Open bounds are shifted by one; the second result is false when the range
// contains no integer value at all.
func normalizeRange(r Range) (closedInterval, bool) {
	lo := r.Start
	if !r.StartInclusive {
		if lo == math.MaxInt64 {
			return closedInterval{}, false
		}
		lo++
	}
	hi := int64(math.MaxInt64)
	if r.End != nil {
		hi = *r.End
		if !r.EndInclusive {
			if hi == math.MinInt64 {
				return closedInterval{}, false
			}
			hi--
		}
	}
	if lo > hi {
		return closedInterval{}, false
	}
	return closedInterval{lo: lo, hi: hi}, true
}

// mergeRanges normalizes and merges ranges, including ranges that touch on
// adjacent integers (their integer sets are then contiguous). The result is
// sorted and disjoint.
func mergeRanges(rs []Range) ([]closedInterval, error) {
	var ivs []closedInterval
	for _, r := range rs {
		if iv, ok := normalizeRange(r); ok {
			ivs = append(ivs, iv)
		}
	}
	if len(ivs) == 0 {
		return nil, nil
	}
	sort.Slice(ivs, func(i, j int) bool { return ivs[i].lo < ivs[j].lo })
	merged := []closedInterval{ivs[0]}
	for _, iv := range ivs[1:] {
		last := &merged[len(merged)-1]
		// Containment / overlap / adjacency on the integer line.
		if iv.lo <= last.hi || (last.hi < math.MaxInt64 && iv.lo == last.hi+1) {
			if iv.hi > last.hi {
				last.hi = iv.hi
			}
			continue
		}
		merged = append(merged, iv)
	}
	return merged, nil
}

// contains reports whether a present value belongs to one of the intervals.
// Binary search keeps each probe logarithmic in the interval count.
func intervalContains(ivs []closedInterval, v int64) bool {
	i := sort.Search(len(ivs), func(i int) bool { return ivs[i].lo > v }) - 1
	return i >= 0 && ivs[i].lo <= v && v <= ivs[i].hi
}

// lowerPhysicalCut returns the value to put in a seek key so that the seek
// lands at the first physical entry that could match the intervals:
//
//	Asc  -> the smallest covered value (lo of the first interval);
//	Desc -> the largest covered value  (hi of the last interval).
func lowerPhysicalCut(ivs []closedInterval, dir Direction) int64 {
	if dir == Desc {
		return ivs[len(ivs)-1].hi
	}
	return ivs[0].lo
}

// physicalLowerValue returns the boundary value at which a seek should start
// for a constrained column: its interval lower cut in physical order. It
// differs from smallestPhysicalValue, which handles the unconstrained (full
// domain) case including NULLs.
func physicalLowerValue(ivs []closedInterval, spec SortSpec) Value {
	return IntValue(lowerPhysicalCut(ivs, spec.Dir))
}

// windowPhysicalHigh returns the largest value covered by the intervals in
// physical order, i.e. the physical-tail edge of the predicate window:
//
//	Asc  -> the largest covered integer (hi of the last interval);
//	Desc -> the smallest covered integer (lo of the first interval).
func windowPhysicalHigh(ivs []closedInterval, dir Direction) int64 {
	if dir == Desc {
		return ivs[0].lo
	}
	return ivs[len(ivs)-1].hi
}

// nextCutAfter returns a seek value that jumps from a present, currently
// non-matching value v to the adjacent covered interval in physical order,
// landing on that interval's physically first value so nothing is skipped:
//
//	Asc  (small->large): first interval with lo > v; cut = its lo;
//	Desc (large->small): first interval with hi < v; cut = its hi, the
//	                     largest (hence physically first) value of that
//	                     interval. The search condition hi < v proves the cut
//	                     is strictly physically after v, so the seek advances.
//
// The second result is false when no covered value remains physically after v
// (the caller must then leave the prefix).
func nextCutAfter(ivs []closedInterval, v int64, dir Direction) (int64, bool) {
	if dir == Desc {
		idx := sort.Search(len(ivs), func(i int) bool { return ivs[i].hi < v })
		if idx == len(ivs) {
			return 0, false
		}
		// hi is the physically first (largest) value of this adjacent
		// interval; hi < v guarantees the inclusive seek strictly advances.
		return ivs[idx].hi, true
	}
	// Ascending: first interval whose lower end is above v.
	idx := sort.Search(len(ivs), func(i int) bool { return ivs[i].lo > v })
	if idx == len(ivs) {
		return 0, false
	}
	return ivs[idx].lo, true
}

// validateSpecs rejects zero/unknown direction values.
func validateSpecs(s SortSpecs) error {
	check := func(sp SortSpec, name string) error {
		if sp.Dir != Asc && sp.Dir != Desc {
			return errors.New("idxscan: invalid sort direction for " + name)
		}
		return nil
	}
	if err := check(s.C1, "C1"); err != nil {
		return err
	}
	if err := check(s.C2, "C2"); err != nil {
		return err
	}
	if err := check(s.C3, "C3"); err != nil {
		return err
	}
	return nil
}

// smallestPhysicalValue / largestPhysicalValue build extreme boundary values
// that respect both NULL placement and direction. The physical extrema are:
//
//	                 minimum                 maximum
//	ASC  NULLS FIRST  NULL                    +infinity
//	ASC  NULLS LAST   -infinity               NULL
//	DESC NULLS FIRST  NULL                    -infinity
//	DESC NULLS LAST   +infinity               NULL
func smallestPhysicalValue(spec SortSpec) Value {
	if spec.NullsFirst {
		return NullValue()
	}
	if spec.Dir == Desc {
		return PlusInfValue()
	}
	return NegInfValue()
}

func largestPhysicalValue(spec SortSpec) Value {
	if !spec.NullsFirst {
		return NullValue()
	}
	if spec.Dir == Desc {
		return NegInfValue()
	}
	return PlusInfValue()
}
