package windowintegral

import (
	"fmt"
	"math/big"
	"sort"
	"strconv"
	"strings"
)

// Curve is the canonical, immutable-in-practice timeline of a merged set of
// shards: samples sorted by time with at most one sample per timestamp, and
// gaps sorted and unioned. Build curves with NewCurve / MergeFragments /
// MergeCurves; evaluate them with Curve.Window.
type Curve struct {
	samples []Sample
	gaps    []Gap
}

// SampleKey returns the stable identity of a sample: its explicit Key, or a
// time-derived key when Key is empty.
func SampleKey(s Sample) string {
	if s.Key != "" {
		return s.Key
	}
	return "t:" + strconv.FormatInt(s.Time, 10)
}

// NewCurve canonicalises raw samples and gaps into a Curve.
//
// Samples are sorted by time. When several samples share a timestamp (the
// same boundary point reported by a left-limited shard and a right-limited
// shard, or a corrected copy), exactly one canonical sample is kept using a
// total, grouping-independent priority order: highest Version first, then
// highest exact Value, then lexicographically smallest Key. Because this is
// a total order, canonicalising a union is an associative fold: merging any
// grouping or permutation of the same shards yields the same curve. Rat
// values are copied so later mutation of the caller's big.Rat cannot affect
// the curve. Gaps with non-positive length are dropped and overlapping or
// touching gaps are merged into a union.
func NewCurve(samples []Sample, gaps []Gap) *Curve {
	cs := make([]Sample, 0, len(samples))
	for _, s := range samples {
		s.Value = cloneRat(s.Value)
		cs = append(cs, s)
	}
	sort.Slice(cs, func(i, j int) bool {
		if cs[i].Time != cs[j].Time {
			return cs[i].Time < cs[j].Time
		}
		if cs[i].Version != cs[j].Version {
			return cs[i].Version > cs[j].Version
		}
		if cmp := cs[i].Value.Cmp(cs[j].Value); cmp != 0 {
			return cmp > 0 // higher value wins the equal-version tie
		}
		return SampleKey(cs[i]) < SampleKey(cs[j])
	})

	uniq := make([]Sample, 0, len(cs))
	for _, s := range cs {
		if len(uniq) > 0 && uniq[len(uniq)-1].Time == s.Time {
			continue // first at this time already won the version/key ordering
		}
		uniq = append(uniq, s)
	}

	return &Curve{samples: uniq, gaps: NormalizeGaps(gaps)}
}

// NormalizeGaps drops invalid gaps and returns the sorted, merged union.
func NormalizeGaps(in []Gap) []Gap {
	gs := make([]Gap, 0, len(in))
	for _, g := range in {
		if g.End > g.Start {
			gs = append(gs, Gap{Start: g.Start, End: g.End})
		}
	}
	sort.Slice(gs, func(i, j int) bool {
		if gs[i].Start != gs[j].Start {
			return gs[i].Start < gs[j].Start
		}
		return gs[i].End < gs[j].End
	})
	if len(gs) == 0 {
		return nil
	}
	out := make([]Gap, 0, len(gs))
	out = append(out, gs[0])
	for _, g := range gs[1:] {
		last := &out[len(out)-1]
		if g.Start <= last.End {
			if g.End > last.End {
				last.End = g.End
			}
		} else {
			out = append(out, g)
		}
	}
	return out
}

// MergeCurves unions any number of curves. Merge is associative and
// commutative in the canonical result: MergeCurves(a,b,c) equals
// MergeCurves(MergeCurves(a,b),c) and every permutation. Nil curves are
// ignored.
func MergeCurves(curves ...*Curve) *Curve {
	var samples []Sample
	var gaps []Gap
	for _, c := range curves {
		if c == nil {
			continue
		}
		samples = append(samples, c.samples...)
		gaps = append(gaps, c.gaps...)
	}
	return NewCurve(samples, gaps)
}

// MergeFragments unions any number of shards into one canonical curve. The
// grouping/order of the arguments does not affect the result.
func MergeFragments(fragments ...Fragment) *Curve {
	var samples []Sample
	var gaps []Gap
	for _, f := range fragments {
		samples = append(samples, f.Samples...)
		gaps = append(gaps, f.Gaps...)
	}
	return NewCurve(samples, gaps)
}

// Samples returns a copy of the canonical samples in time order.
func (c *Curve) Samples() []Sample {
	if c == nil {
		return nil
	}
	out := make([]Sample, len(c.samples))
	copy(out, c.samples)
	return out
}

// Gaps returns a copy of the canonical merged gaps in time order.
func (c *Curve) Gaps() []Gap {
	if c == nil {
		return nil
	}
	out := make([]Gap, len(c.gaps))
	copy(out, c.gaps)
	return out
}

// Len returns the number of canonical samples.
func (c *Curve) Len() int {
	if c == nil {
		return 0
	}
	return len(c.samples)
}

// SampleAt returns the canonical sample exactly at t.
func (c *Curve) SampleAt(t int64) (Sample, bool) {
	if c == nil {
		return Sample{}, false
	}
	i := sort.Search(len(c.samples), func(i int) bool { return c.samples[i].Time >= t })
	if i < len(c.samples) && c.samples[i].Time == t {
		return c.samples[i], true
	}
	return Sample{}, false
}

// ValueAt returns the exact value of the underlying piecewise-linear curve
// at t. A sample time returns that sample's value; a time strictly between
// two adjacent samples returns the linear interpolation. Times outside the
// sample range return false. Note that ValueAt describes the raw line and
// does not carve explicit gaps; Window integration does.
func (c *Curve) ValueAt(t int64) (*big.Rat, bool) {
	if c == nil || len(c.samples) == 0 {
		return nil, false
	}
	i := sort.Search(len(c.samples), func(i int) bool { return c.samples[i].Time >= t })
	if i < len(c.samples) && c.samples[i].Time == t {
		return cloneRat(c.samples[i].Value), true
	}
	if i == 0 || i == len(c.samples) {
		return nil, false
	}
	a := c.samples[i-1]
	b := c.samples[i]
	if a.Time >= t || b.Time <= t {
		return nil, false
	}
	return LinearValue(a.Time, a.Value, b.Time, b.Value, t), true
}

// LinearValue evaluates the line through (t0,v0) and (t1,v1) at t using exact
// rational arithmetic.
func LinearValue(t0 int64, v0 *big.Rat, t1 int64, v1 *big.Rat, t int64) *big.Rat {
	span := big.NewRat(t1-t0, 1)
	delta := new(big.Rat).Sub(v1, v0)
	slope := new(big.Rat).Quo(delta, span)
	offset := big.NewRat(t-t0, 1)
	return new(big.Rat).Add(v0, new(big.Rat).Mul(slope, offset))
}

// CanonicalString renders the canonical timeline as a deterministic string,
// useful for tests and debugging.
func (c *Curve) CanonicalString() string {
	if c == nil {
		return "<nil-curve>"
	}
	var b strings.Builder
	for _, s := range c.samples {
		fmt.Fprintf(&b, "P{Key=%q,T=%d,Val=%s,Ver=%d};", s.Key, s.Time, ratOrZero(s.Value).RatString(), s.Version)
	}
	for _, g := range c.gaps {
		fmt.Fprintf(&b, "G[%d,%d);", g.Start, g.End)
	}
	return b.String()
}
