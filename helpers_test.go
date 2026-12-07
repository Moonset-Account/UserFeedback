package idxscan_test

import (
	"fmt"
	"sort"

	"idxscan"
)

// allSpecs returns every combination of direction and null placement for the
// three key columns (2^6 = 64 physical orderings).
func allSpecs() []idxscan.SortSpecs {
	dirs := []idxscan.Direction{idxscan.Asc, idxscan.Desc}
	nf := []bool{false, true}
	var out []idxscan.SortSpecs
	for _, d1 := range dirs {
		for _, n1 := range nf {
			for _, d2 := range dirs {
				for _, n2 := range nf {
					for _, d3 := range dirs {
						for _, n3 := range nf {
							out = append(out, idxscan.SortSpecs{
								C1: idxscan.SortSpec{Dir: d1, NullsFirst: n1},
								C2: idxscan.SortSpec{Dir: d2, NullsFirst: n2},
								C3: idxscan.SortSpec{Dir: d3, NullsFirst: n3},
							})
						}
					}
				}
			}
		}
	}
	return out
}

func specCol(sp idxscan.SortSpec) idxscan.SortSpec { return sp }

// bruteForce evaluates the query against every entry and returns the matching
// row ids in the physical order of specs. It is the independent reference
// implementation used by the scan tests.
func bruteForce(entries []idxscan.Entry, specs idxscan.SortSpecs, q idxscan.Query) []int64 {
	c2, err := normalizeForTest(q.C2Ranges)
	if err != nil {
		panic(err)
	}
	c3, err := normalizeForTest(q.C3Ranges)
	if err != nil {
		panic(err)
	}
	var matched []idxscan.Entry
	for _, e := range entries {
		k := e.Key
		if k.C2.IsNull || !containsForTest(c2, k.C2.Int) {
			continue
		}
		if len(c3) > 0 {
			if k.C3.IsNull || !containsForTest(c3, k.C3.Int) {
				continue
			}
		}
		matched = append(matched, e)
	}
	sort.SliceStable(matched, func(i, j int) bool {
		return compareForTest(matched[i].Key, matched[j].Key, specs) < 0
	})
	out := make([]int64, len(matched))
	for i, e := range matched {
		out[i] = e.Key.RowID
	}
	return out
}

type testInterval struct{ lo, hi int64 }

func normalizeForTest(rs []idxscan.Range) ([]testInterval, error) {
	var ivs []testInterval
	for _, r := range rs {
		lo := r.Start
		if !r.StartInclusive {
			lo++
		}
		hi := int64(^uint64(0) >> 1)
		if r.End != nil {
			hi = *r.End
			if !r.EndInclusive {
				hi--
			}
		}
		if lo > hi {
			continue
		}
		ivs = append(ivs, testInterval{lo, hi})
	}
	sort.Slice(ivs, func(i, j int) bool { return ivs[i].lo < ivs[j].lo })
	var merged []testInterval
	for _, iv := range ivs {
		if len(merged) == 0 || iv.lo > merged[len(merged)-1].hi+1 {
			merged = append(merged, iv)
			continue
		}
		if iv.hi > merged[len(merged)-1].hi {
			merged[len(merged)-1].hi = iv.hi
		}
	}
	return merged, nil
}

func containsForTest(ivs []testInterval, v int64) bool {
	for _, iv := range ivs {
		if iv.lo <= v && v <= iv.hi {
			return true
		}
	}
	return false
}

func compareForTest(a, b idxscan.Key, specs idxscan.SortSpecs) int {
	if c := cmpCol(a.C1, b.C1, specs.C1); c != 0 {
		return c
	}
	if c := cmpCol(a.C2, b.C2, specs.C2); c != 0 {
		return c
	}
	if c := cmpCol(a.C3, b.C3, specs.C3); c != 0 {
		return c
	}
	if a.RowID < b.RowID {
		return -1
	}
	if a.RowID > b.RowID {
		return 1
	}
	return 0
}

func cmpCol(a, b idxscan.Value, sp idxscan.SortSpec) int {
	base := cmpBase(a, b)
	if base == 2 {
		if a.IsNull {
			if sp.NullsFirst {
				return -1
			}
			return 1
		}
		if sp.NullsFirst {
			return 1
		}
		return -1
	}
	if sp.Dir == idxscan.Desc {
		return -base
	}
	return base
}

func cmpBase(a, b idxscan.Value) int {
	if a.IsNull || b.IsNull {
		if a.IsNull && b.IsNull {
			return 0
		}
		return 2
	}
	ra, rb := rank(a), rank(b)
	if ra != rb {
		if ra < rb {
			return -1
		}
		return 1
	}
	if a.Int < b.Int {
		return -1
	}
	if a.Int > b.Int {
		return 1
	}
	return 0
}

func rank(v idxscan.Value) int {
	if v.IsNegInf {
		return -1
	}
	if v.IsPlusInf {
		return 1
	}
	return 0
}

// collect runs a full scan without pagination.
func collect(s *idxscan.Scanner) ([]int64, error) {
	var got []int64
	for {
		page, cur, err := s.NextPage(64)
		if err != nil {
			return nil, err
		}
		got = append(got, page...)
		if cur.State == idxscan.StateFinished {
			return got, nil
		}
	}
}

// pagedCollect runs the scan with the given page size, round-tripping the
// cursor through JSON between every page to prove reentrancy.
func pagedCollect(store *idxscan.MemStorage, specs idxscan.SortSpecs, q idxscan.Query, pageSize int) ([]int64, error) {
	s, err := idxscan.NewScanner(store, specs, q)
	if err != nil {
		return nil, err
	}
	var got []int64
	for {
		page, cur, err := s.NextPage(pageSize)
		if err != nil {
			return nil, err
		}
		got = append(got, page...)
		if cur.State == idxscan.StateFinished {
			return got, nil
		}
		data, err := idxscan.MarshalCursor(cur)
		if err != nil {
			return nil, err
		}
		got2, err := idxscan.UnmarshalCursor(data)
		if err != nil {
			return nil, err
		}
		s, err = idxscan.Resume(store, got2)
		if err != nil {
			return nil, fmt.Errorf("resume: %w", err)
		}
	}
}

func intPtr(v int64) *int64 { return &v }

// keySet returns the set of row ids present in an entry slice.
func keySet(entries []idxscan.Entry) map[int64]bool {
	m := make(map[int64]bool, len(entries))
	for _, e := range entries {
		m[e.Key.RowID] = true
	}
	return m
}
