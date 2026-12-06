package adpcmseam

import (
	"fmt"
	"sort"
	"strings"
)

// RemovedInterval is a piece of a previously feasible seam interval that no
// longer survives after adding corroboration.
type RemovedInterval struct {
	// Index is the seam index of the removed piece.
	Index int `json:"index"`
	// Lo/Hi are the inclusive removed seam-sample interval.
	Lo int32 `json:"lo"`
	Hi int32 `json:"hi"`
	// Causes are the added witnesses that, each on its own together with the
	// base evidence, already make this piece entirely infeasible.
	Causes []Witness `json:"causes"`
	// CauseIDs is the stable ID list of Causes.
	CauseIDs []string `json:"causeIds"`
	// CombinedOnly is true when no single added witness excludes the piece by
	// itself; the exclusion only arises from the interaction of several new
	// witnesses.
	CombinedOnly bool `json:"combinedOnly"`
	// Detail is a human-readable Chinese explanation naming the evidence.
	Detail string `json:"detail"`
}

// Explanation is the result of ExplainAdditions: the report after all added
// evidence plus the attributed removals.
type Explanation struct {
	// Base is the report under the original (base) witness set.
	Base *Report `json:"-"`
	// After is the report under base + all added witnesses.
	After *Report `json:"-"`
	// Added is the new witness set that was evaluated.
	Added []Witness `json:"added"`
	// Removed is every seam interval piece that disappeared or shrank.
	Removed []RemovedInterval `json:"removed"`
}

type intInterval struct {
	lo int64
	hi int64
}

// subtractCover removes the covered intervals from [lo,hi] and returns the
// remaining inclusive integer pieces. Covers need not be sorted.
func subtractCover(lo, hi int32, covers []SeamRange) []intInterval {
	var cov []intInterval
	for _, c := range covers {
		cov = append(cov, intInterval{lo: int64(c.SampleLo), hi: int64(c.SampleHi)})
	}
	sort.Slice(cov, func(a, b int) bool { return cov[a].lo < cov[b].lo })

	var pieces []intInterval
	cur := int64(lo)
	end := int64(hi)
	for _, c := range cov {
		if c.hi < cur {
			continue
		}
		if c.lo > cur {
			pieceHi := c.lo - 1
			if pieceHi > end {
				pieceHi = end
			}
			if cur <= pieceHi {
				pieces = append(pieces, intInterval{lo: cur, hi: pieceHi})
			}
		}
		if c.hi+1 > cur {
			cur = c.hi + 1
		}
		if cur > end {
			break
		}
	}
	if cur <= end {
		pieces = append(pieces, intInterval{lo: cur, hi: end})
	}
	return pieces
}

// rangesOverlap reports whether rep has any feasible range at index covering
// any integer point of [lo,hi].
func rangesOverlap(rep *Report, index int, lo, hi int32) bool {
	for _, rg := range rep.Ranges {
		if rg.Index != index {
			continue
		}
		if int64(rg.SampleLo) <= int64(hi) && int64(rg.SampleHi) >= int64(lo) {
			return true
		}
	}
	return false
}

// DiffReports computes the seam intervals present in before but absent in
// after, at interval granularity and per seam index. It is a structural diff;
// use ExplainAdditions for witness attribution.
func DiffReports(before, after *Report) []RemovedInterval {
	if before == nil {
		return nil
	}
	var removed []RemovedInterval
	for _, rg := range before.Ranges {
		var covers []SeamRange
		if after != nil {
			for _, ar := range after.Ranges {
				if ar.Index == rg.Index {
					covers = append(covers, ar)
				}
			}
		}
		for _, p := range subtractCover(rg.SampleLo, rg.SampleHi, covers) {
			removed = append(removed, RemovedInterval{
				Index: rg.Index,
				Lo:    int32(p.lo),
				Hi:    int32(p.hi),
			})
		}
	}
	return removed
}

func cloneWitnesses(ws []Witness) []Witness {
	return append([]Witness(nil), ws...)
}

// ExplainAdditions replays the analysis with the base witness set, then with
// base+added, and explains which added corroboration excludes each originally
// feasible seam piece.
//
// For every removed piece Q it additionally runs Analyze with the base set
// plus each single added witness. An added witness w is recorded as a Cause of
// Q when base+w alone leaves no feasible seam state overlapping Q at the same
// seam index. If no single witness does so but the full addition removes Q,
// the piece is flagged CombinedOnly: the exclusion requires the interaction
// of several new evidence items.
func ExplainAdditions(base Request, added []Witness) (*Report, *Explanation, error) {
	before, err := Analyze(base)
	if err != nil {
		return nil, nil, fmt.Errorf("adpcmseam: base analysis failed: %w", err)
	}

	baseW := cloneWitnesses(base.Witnesses)
	full := base
	full.Witnesses = append(cloneWitnesses(baseW), cloneWitnesses(added)...)
	after, err := Analyze(full)
	if err != nil {
		return nil, nil, fmt.Errorf("adpcmseam: analysis with added evidence failed: %w", err)
	}

	diff := DiffReports(before, after)
	ex := &Explanation{
		Base:    before,
		After:   after,
		Added:   cloneWitnesses(added),
		Removed: make([]RemovedInterval, 0, len(diff)),
	}

	for _, q := range diff {
		ri := q
		var causes []Witness
		var ids []string
		for _, w := range added {
			single := base
			single.Witnesses = append(cloneWitnesses(baseW), w)
			rep1, err := Analyze(single)
			if err != nil {
				return nil, nil, fmt.Errorf("adpcmseam: single-witness attribution failed for %q: %w", w.ID, err)
			}
			if !rangesOverlap(rep1, ri.Index, ri.Lo, ri.Hi) {
				causes = append(causes, w)
				ids = append(ids, w.ID)
			}
		}
		ri.Causes = causes
		ri.CauseIDs = ids
		ri.CombinedOnly = len(causes) == 0
		ri.Detail = describeRemoval(ri)
		ex.Removed = append(ex.Removed, ri)
	}
	return after, ex, nil
}

// describeRemoval builds the Chinese attribution sentence for one removed
// piece, explicitly naming the responsible new witness IDs and positions.
func describeRemoval(ri RemovedInterval) string {
	interval := fmt.Sprintf("seam index=%d sample=[%d,%d]", ri.Index, ri.Lo, ri.Hi)
	if ri.CombinedOnly {
		return fmt.Sprintf("原可行接缝区间（%s）在加入全部新增旁证后不再可行；但任一条新增旁证单独加入都不能完全排除它，"+
			"因此该排除由多条新增旁证共同约束造成。", interval)
	}
	parts := make([]string, 0, len(ri.Causes))
	for _, w := range ri.Causes {
		parts = append(parts, fmt.Sprintf("旁证 %q（时间位置 At=%d，观测采样 %d±%d）",
			w.ID, w.At, w.Value, w.Error))
	}
	return fmt.Sprintf("原可行接缝区间（%s）被新增旁证 %s 单独排除：仅加入该条旁证后，该接缝区间已无任何满足全部约束的重放起点。",
		interval, strings.Join(parts, "；"))
}

// Text renders the full exclusion report as a Chinese plain-text explanation.
func (ex *Explanation) Text() string {
	if ex == nil {
		return ""
	}
	var b strings.Builder
	fmt.Fprintf(&b, "新增旁证排除分析：基准可行接缝区间 %d 个；加入 %d 条新增旁证后剩余区间 %d 个；被排除/收缩的接缝片段 %d 段。\n",
		len(ex.Base.Ranges), len(ex.Added), len(ex.After.Ranges), len(ex.Removed))
	if len(ex.Removed) == 0 {
		b.WriteString("没有任何原本可行的接缝区间被新增旁证排除或收缩。\n")
		return b.String()
	}
	for i, ri := range ex.Removed {
		fmt.Fprintf(&b, "  %d) %s\n", i+1, ri.Detail)
	}
	return b.String()
}
