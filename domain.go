package readahead

import (
	"fmt"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Segment is a contiguous range of page ordinals in one read-only layer.
type Segment struct {
	ID          int
	Layer       Layer
	StartOffset int64
	EndOffset   int64
	PageCount   int
}

func (s Segment) contains(loc PageLocation) bool {
	return s.Layer == loc.Layer &&
		loc.Offset >= s.StartOffset &&
		loc.Offset <= s.EndOffset
}

func (s Segment) cost(cfg Config) time.Duration {
	return cfg.FixedLatency + time.Duration(s.PageCount)*cfg.PerPageLatency
}

func (s Segment) coordinates() []PageLocation {
	out := make([]PageLocation, 0, s.PageCount)
	for off := s.StartOffset; off <= s.EndOffset; off++ {
		out = append(out, PageLocation{Layer: s.Layer, Offset: off})
	}
	return out
}

type cacheSet map[PageLocation]struct{}

func cloneCache(in cacheSet) cacheSet {
	out := make(cacheSet, len(in))
	for k := range in {
		out[k] = struct{}{}
	}
	return out
}

func cacheHas(c cacheSet, loc PageLocation) bool {
	_, ok := c[loc]
	return ok
}

func cacheKey(c cacheSet) string {
	locs := make([]PageLocation, 0, len(c))
	for loc := range c {
		locs = append(locs, loc)
	}
	sortLocations(locs)
	var b strings.Builder
	for _, loc := range locs {
		b.WriteString(strconv.Itoa(len(string(loc.Layer))))
		b.WriteByte(':')
		b.WriteString(string(loc.Layer))
		b.WriteByte(':')
		b.WriteString(strconv.FormatInt(loc.Offset, 10))
		b.WriteByte('|')
	}
	return b.String()
}

func sortLocations(locs []PageLocation) {
	sort.Slice(locs, func(i, j int) bool {
		if locs[i].Layer != locs[j].Layer {
			return locs[i].Layer < locs[j].Layer
		}
		return locs[i].Offset < locs[j].Offset
	})
}

type cacheOutcome struct {
	cache    cacheSet
	eviction *Eviction
}

// applySegment adds a segment to the cache and enumerates every minimum
// eviction set needed to restore the resident-page limit. Evicting more pages
// at this instant is dominated by retaining them and choosing the same victims
// at a later forced insertion.
func applySegment(current cacheSet, seg Segment, at time.Duration, capPages int) []cacheOutcome {
	incoming := seg.coordinates()
	union := cloneCache(current)
	for _, loc := range incoming {
		union[loc] = struct{}{}
	}

	if len(union) <= capPages {
		return []cacheOutcome{{cache: union}}
	}

	victimCount := len(union) - capPages
	oldOnly := make([]PageLocation, 0, len(current))
	for loc := range current {
		if !seg.contains(loc) {
			oldOnly = append(oldOnly, loc)
		}
	}
	sortLocations(oldOnly)

	if victimCount > len(oldOnly) {
		return nil
	}

	var outcomes []cacheOutcome
	var chosen []PageLocation
	var enumerate func(start, remaining int)
	enumerate = func(start, remaining int) {
		if remaining == 0 {
			next := cloneCache(union)
			pages := make([]PageLocation, len(chosen))
			copy(pages, chosen)
			for _, victim := range pages {
				delete(next, victim)
			}
			ev := Eviction{At: at, Pages: pages, Count: len(pages)}
			outcomes = append(outcomes, cacheOutcome{cache: next, eviction: &ev})
			return
		}
		for idx := start; idx <= len(oldOnly)-remaining; idx++ {
			chosen = append(chosen, oldOnly[idx])
			enumerate(idx+1, remaining-1)
			chosen = chosen[:len(chosen)-1]
		}
	}
	enumerate(0, victimCount)
	return outcomes
}

func validateInput(in Input) ([]PageLocation, error) {
	if len(in.Trace) > MaxTraceEvents {
		return nil, fmt.Errorf("%w: %d events", ErrTooManyEvents, len(in.Trace))
	}
	if in.Config.MaxResidentPages <= 0 {
		return nil, fmt.Errorf("%w: MaxResidentPages must be positive", ErrInvalidInput)
	}
	if in.Config.FixedLatency < 0 || in.Config.PerPageLatency < 0 {
		return nil, fmt.Errorf("%w: latency values must be non-negative", ErrInvalidInput)
	}

	locations := make([]PageLocation, len(in.Trace))
	for i, ev := range in.Trace {
		if ev.Page == "" {
			return nil, fmt.Errorf("%w: event %d has empty page ID", ErrInvalidInput, i)
		}
		loc, ok := in.Pages[ev.Page]
		if !ok {
			return nil, fmt.Errorf("%w: page %q is absent from Pages", ErrInvalidInput, ev.Page)
		}
		if loc.Layer == "" {
			return nil, fmt.Errorf("%w: page %q has empty layer", ErrInvalidInput, ev.Page)
		}
		if loc.Offset < 0 {
			return nil, fmt.Errorf("%w: page %q has negative offset %d", ErrInvalidInput, ev.Page, loc.Offset)
		}
		if ev.ComputationGap < 0 {
			return nil, fmt.Errorf("%w: event %d has negative computation gap", ErrInvalidInput, i)
		}
		locations[i] = loc
	}

	initial := make(map[PageID]struct{}, len(in.InitialCache))
	for _, id := range in.InitialCache {
		if _, ok := in.Pages[id]; !ok {
			return nil, fmt.Errorf("%w: initial cache page %q is absent from Pages", ErrInvalidInput, id)
		}
		initial[id] = struct{}{}
	}
	if len(initial) > in.Config.MaxResidentPages {
		return nil, fmt.Errorf("%w: initial cache has %d unique pages but limit is %d",
			ErrInvalidInput, len(initial), in.Config.MaxResidentPages)
	}
	return locations, nil
}

func buildSegments(in Input, locations []PageLocation) []Segment {
	byLayer := make(map[Layer][]int64)
	for _, loc := range locations {
		byLayer[loc.Layer] = append(byLayer[loc.Layer], loc.Offset)
	}

	var raw []Segment
	capPages := int64(in.Config.MaxResidentPages)
	for layer, offsets := range byLayer {
		sort.Slice(offsets, func(i, j int) bool { return offsets[i] < offsets[j] })
		unique := offsets[:0]
		for _, off := range offsets {
			if len(unique) == 0 || unique[len(unique)-1] != off {
				unique = append(unique, off)
			}
		}
		for a := 0; a < len(unique); a++ {
			for b := a; b < len(unique); b++ {
				start, end := unique[a], unique[b]
				// PageCount = end-start+1; compare without overflow.
				if end-start >= capPages {
					continue
				}
				raw = append(raw, Segment{
					Layer:       layer,
					StartOffset: start,
					EndOffset:   end,
					PageCount:   int(end - start + 1),
				})
			}
		}
	}

	sort.Slice(raw, func(i, j int) bool {
		if raw[i].Layer != raw[j].Layer {
			return raw[i].Layer < raw[j].Layer
		}
		if raw[i].StartOffset != raw[j].StartOffset {
			return raw[i].StartOffset < raw[j].StartOffset
		}
		return raw[i].EndOffset < raw[j].EndOffset
	})
	for i := range raw {
		raw[i].ID = i
	}
	return raw
}

func segmentsContaining(segments []Segment, loc PageLocation) []Segment {
	var out []Segment
	for _, seg := range segments {
		if seg.contains(loc) {
			out = append(out, seg)
		}
	}
	return out
}

func initialCacheSet(in Input) cacheSet {
	c := make(cacheSet, len(in.InitialCache))
	for _, id := range in.InitialCache {
		// Duplicate IDs are harmless because the map is coordinate-keyed.
		c[in.Pages[id]] = struct{}{}
	}
	return c
}
