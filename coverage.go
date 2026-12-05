package cliphist

import "sort"

// coverage accumulates the source sets of every output character while a
// transform is being built. Each character starts with no source; an
// explicit transform must finish with every character covered exactly
// once, while a whole-block transform covers every character with the
// union of all input sources (plus any approved sources).
type coverage struct {
	n    int
	sets []map[SourceID]struct{}
	// counts how many non-approved mappings covered each position, so the
	// explicit path can reject gaps and overlaps.
	hits []int
}

func newCoverage(n int) *coverage {
	sets := make([]map[SourceID]struct{}, n)
	for i := range sets {
		sets[i] = make(map[SourceID]struct{})
	}
	return &coverage{n: n, sets: sets, hits: make([]int, n)}
}

// add attaches the given sources to every character in iv and records one
// coverage hit per character, so the explicit-transform path can reject
// gaps and overlapping input mappings.
func (c *coverage) add(iv Interval, sources []SourceID) {
	for p := iv.Start; p < iv.End; p++ {
		c.hits[p]++
		for _, src := range sources {
			c.sets[p][src] = struct{}{}
		}
	}
}

// attach attaches sources without recording a coverage hit. It is used for
// provenance that is merely preserved (whole-block conservative mode,
// prefix/suffix around a user edit, approved replacements): several
// retained spans may legitimately meet at one position, so their sources
// are unioned rather than counted as duplicate mappings.
func (c *coverage) attach(iv Interval, sources []SourceID) {
	for p := iv.Start; p < iv.End; p++ {
		for _, src := range sources {
			c.sets[p][src] = struct{}{}
		}
	}
}

// addSource attaches one source without recording a coverage hit. It is
// used for approved ranges, whose provenance is independent and must not
// count toward the "exactly once" requirement for input mappings.
func (c *coverage) addSource(iv Interval, src SourceID) {
	c.attach(iv, []SourceID{src})
}

// addAll attaches the sources to every position (whole-block mode) without
// inflating hit counts; coverage of whole-block mode is structural.
func (c *coverage) addAll(sources []SourceID) {
	for p := 0; p < c.n; p++ {
		for _, src := range sources {
			c.sets[p][src] = struct{}{}
		}
	}
}

// checkCoveredExcept fails if any output character received no input
// mapping, unless that position lies inside one of the approved
// intervals: a non-inheriting approved replacement supplies its own
// independent provenance instead. Overlapping mappings are legal and
// simply union their sources.
func (c *coverage) checkCoveredExcept(approved []Interval) error {
	for p, h := range c.hits {
		if h > 0 {
			continue
		}
		exempt := false
		for _, iv := range approved {
			if p >= iv.Start && p < iv.End {
				exempt = true
				break
			}
		}
		if !exempt {
			return ErrOutputNotCovered
		}
	}
	return nil
}

// spans compacts the per-character sets into merged Spans.
func (c *coverage) spans() []Span {
	type seg struct {
		start int
		end   int
		srcs  []SourceID
	}
	var segs []seg
	for p := 0; p < c.n; {
		srcs := sortedSources(c.sets[p])
		q := p + 1
		for q < c.n && sameSources(srcs, sortedSources(c.sets[q])) {
			q++
		}
		segs = append(segs, seg{start: p, end: q, srcs: srcs})
		p = q
	}
	out := make([]Span, 0, len(segs))
	for _, s := range segs {
		out = append(out, Span{Start: s.start, End: s.end, Sources: s.srcs})
	}
	return mergeSpans(out)
}

// validateInterval checks a half-open rune interval against a text length.
func validateInterval(iv Interval, length int) error {
	if iv.Start < 0 || iv.End < iv.Start || iv.End > length {
		return ErrInvalidInterval
	}
	return nil
}

// sortIntervals sorts intervals by start, then end, in place.
func sortIntervals(ivs []Interval) {
	sort.Slice(ivs, func(i, j int) bool {
		if ivs[i].Start != ivs[j].Start {
			return ivs[i].Start < ivs[j].Start
		}
		return ivs[i].End < ivs[j].End
	})
}

// checkNonOverlapping fails if any two intervals overlap (touching is
// allowed) or if one lies outside [0, length). Out-of-bounds approved
// ranges report ErrApprovedRangeInvalid rather than the generic interval
// error.
func checkNonOverlapping(ivs []Interval, length int) error {
	sorted := make([]Interval, len(ivs))
	copy(sorted, ivs)
	sortIntervals(sorted)
	for i, iv := range sorted {
		if iv.Start < 0 || iv.End < iv.Start || iv.End > length {
			return ErrApprovedRangeInvalid
		}
		if i > 0 && iv.Start < sorted[i-1].End {
			return ErrApprovedOverlap
		}
	}
	return nil
}

// sourcesIn returns the union of sources carried by the spans over the
// half-open interval [start, end). Adjacent spans must tile the text with
// no gaps; positions without any span contribute nothing.
func sourcesIn(spans []Span, iv Interval) []SourceID {
	set := make(map[SourceID]struct{})
	for _, s := range spans {
		if s.End <= iv.Start || s.Start >= iv.End {
			continue
		}
		for _, src := range s.Sources {
			set[src] = struct{}{}
		}
	}
	return sortedSources(set)
}
