// Package refmix implements a per-sample echo-cancellation reference-track
// generator for a secure conference bridge.
//
// The bridge feeds each endpoint an echo reference built from every source
// channel it is allowed to hear. The library mixes discrete integer sample
// streams through an acyclic graph of connections that carry an integer tap
// coefficient and an integer delay. For every destination it produces the
// reference track that is exactly equal to recomputing the whole mix after
// discarding the source samples the destination is not authorized to hear.
//
// Permission is checked twice for every contribution: once at the capture
// time of the source sample (its index on the common sample clock) and once
// at the playback time at the destination (the output sample index reached
// after the total path delay).
//
// All arithmetic is exact integer arithmetic (int64); there is no floating
// point and no normalization or saturation.
package refmix

import (
	"errors"
	"fmt"
	"sort"
)

// ErrInvalidSpec is wrapped by every validation error returned by the
// package. Callers can use errors.Is(err, refmix.ErrInvalidSpec).
var ErrInvalidSpec = errors.New("refmix: invalid specification")

// Interval is a half-open interval [Start, End) on the common integer sample
// clock. Sample index t is covered when Start <= t && t < End.
type Interval struct {
	Start int
	End   int
}

// Source is one discrete integer sample channel. Sample index 0 is the first
// sample on the common clock. Indices outside Samples are silence (zero).
type Source struct {
	ID      string
	Samples []int64
}

// Edge is a mixing connection From -> To with an integer tap Coeff and an
// integer Delay measured in samples. At output time t the edge contributes
//
//	Coeff * signal(From)[t-Delay]
//
// to the signal of To; a negative delayed index reads as zero.
//
// The connection graph must be a directed acyclic graph: multi-level mixing
// is supported, feedback loops are rejected.
type Edge struct {
	From  string
	To    string
	Coeff int64
	Delay int
}

// Grant states that DestinationID may hear SourceID during the given Windows.
// Windows are half-open intervals on the common sample clock. An empty
// Windows slice (or no Grant for a source) means the source is never
// authorized for that destination.
type Grant struct {
	SourceID string
	Windows  []Interval
}

// Access is the time-segmented listening permission schedule of one
// destination endpoint.
type Access struct {
	DestinationID string
	Grants        []Grant
}

// Spec is the complete input for a whole-segment reference render.
type Spec struct {
	// Sources are the per-channel integer sample streams.
	Sources []Source

	// Edges are the acyclic mixing connections. Nodes that are not Source IDs
	// are implicit mixer/destination nodes; a destination is any ID listed in
	// Access.DestinationID and normally appears as an edge target.
	Edges []Edge

	// Access is the per-destination permission schedule. Every destination
	// that should receive a track must appear here.
	Access []Access

	// Length is the number of output samples rendered for every destination.
	// When zero, each destination uses its automatic horizon
	// max(len(source)+totalPathDelay) over all of its source taps, i.e. the
	// track ends once every delayed source sample has passed.
	Length int
}

// tap is one aggregated source -> destination contribution: a source sample
// read Delay samples behind the output clock and multiplied by Coeff (the
// product of all edge coefficients along the represented paths).
type tap struct {
	source string
	delay  int
	coeff  int64
}

// compiled holds the validated, normalized parts of a Spec that are
// independent of the active edge set (needed when edges switch per block).
type compiled struct {
	sources map[string][]int64
	access  map[string]map[string][]Interval
}

// compileBase validates sources and permission schedules and normalizes the
// permission windows into sorted, merged half-open intervals.
func compileBase(spec Spec) (*compiled, error) {
	if spec.Length < 0 {
		return nil, fmt.Errorf("%w: Length must be >= 0, got %d", ErrInvalidSpec, spec.Length)
	}
	c := &compiled{
		sources: make(map[string][]int64, len(spec.Sources)),
		access:  make(map[string]map[string][]Interval, len(spec.Access)),
	}
	for i, s := range spec.Sources {
		if s.ID == "" {
			return nil, fmt.Errorf("%w: source at index %d has an empty ID", ErrInvalidSpec, i)
		}
		if _, dup := c.sources[s.ID]; dup {
			return nil, fmt.Errorf("%w: duplicate source ID %q", ErrInvalidSpec, s.ID)
		}
		c.sources[s.ID] = s.Samples
	}
	for ai, a := range spec.Access {
		if a.DestinationID == "" {
			return nil, fmt.Errorf("%w: Access entry at index %d has an empty DestinationID", ErrInvalidSpec, ai)
		}
		grants, ok := c.access[a.DestinationID]
		if !ok {
			grants = make(map[string][]Interval)
			c.access[a.DestinationID] = grants
		}
		for gi, g := range a.Grants {
			if _, ok := c.sources[g.SourceID]; !ok {
				return nil, fmt.Errorf("%w: destination %q grant %d references unknown source %q",
					ErrInvalidSpec, a.DestinationID, gi, g.SourceID)
			}
			wins, err := normalizeWindows(g.Windows)
			if err != nil {
				return nil, fmt.Errorf("%w: destination %q source %q: %v",
					ErrInvalidSpec, a.DestinationID, g.SourceID, err)
			}
			// Several Access entries may name the same destination/source;
			// combine their windows and renormalize at lookup time is not
			// needed because containsInterval scans merged lists, so merge
			// the new normalized windows into the accumulated list.
			grants[g.SourceID] = mergeWindowLists(grants[g.SourceID], wins)
		}
	}
	return c, nil
}

// normalizeWindows validates and sorts windows and merges overlapping or
// adjacent intervals.
func normalizeWindows(in []Interval) ([]Interval, error) {
	if len(in) == 0 {
		return nil, nil
	}
	w := make([]Interval, len(in))
	copy(w, in)
	for i, iv := range w {
		if iv.Start < 0 {
			return nil, fmt.Errorf("window %d has negative Start %d", i, iv.Start)
		}
		if iv.End <= iv.Start {
			return nil, fmt.Errorf("window %d [%d,%d) is empty or reversed", i, iv.Start, iv.End)
		}
	}
	sort.Slice(w, func(i, j int) bool {
		if w[i].Start != w[j].Start {
			return w[i].Start < w[j].Start
		}
		return w[i].End < w[j].End
	})
	out := w[:0]
	for _, iv := range w {
		if len(out) == 0 || iv.Start > out[len(out)-1].End {
			out = append(out, iv)
			continue
		}
		if iv.End > out[len(out)-1].End {
			out[len(out)-1].End = iv.End
		}
	}
	return out, nil
}

// mergeWindowLists merges two already-normalized sorted window lists.
func mergeWindowLists(a, b []Interval) []Interval {
	if len(a) == 0 {
		return b
	}
	if len(b) == 0 {
		return a
	}
	combined := make([]Interval, 0, len(a)+len(b))
	combined = append(combined, a...)
	combined = append(combined, b...)
	w, err := normalizeWindows(combined)
	if err != nil {
		// Both inputs were validated; this cannot happen.
		panic(fmt.Sprintf("refmix: internal error merging windows: %v", err))
	}
	return w
}

// containsInterval reports whether t lies in one of the sorted, merged
// half-open windows.
func containsInterval(windows []Interval, t int) bool {
	if t < 0 || len(windows) == 0 {
		return false
	}
	// First window whose End is strictly greater than t.
	i := sort.Search(len(windows), func(i int) bool { return windows[i].End > t })
	return i < len(windows) && t >= windows[i].Start
}

// graphCompile is the result of expanding one edge set into per-destination
// aggregated source taps.
type graphCompile struct {
	taps    map[string][]tap
	horizon map[string]int
}

// compileGraph validates an edge set, rejects cycles, expands the DAG into
// source->destination path taps and aggregates parallel paths that share the
// same source and total delay (so opposite coefficients cancel exactly).
func (c *compiled) compileGraph(edges []Edge) (*graphCompile, error) {
	nodes := make(map[string]struct{})
	outEdges := make(map[string][]Edge)
	indeg := make(map[string]int)
	ensure := func(id string) {
		if _, ok := nodes[id]; !ok {
			nodes[id] = struct{}{}
			indeg[id] = 0
		}
	}
	for i, e := range edges {
		if e.From == "" || e.To == "" {
			return nil, fmt.Errorf("%w: edge %d has an empty endpoint", ErrInvalidSpec, i)
		}
		if e.Delay < 0 {
			return nil, fmt.Errorf("%w: edge %d %q->%q has negative delay %d",
				ErrInvalidSpec, i, e.From, e.To, e.Delay)
		}
		if _, isSource := c.sources[e.To]; isSource {
			return nil, fmt.Errorf("%w: edge %d targets source node %q; sources are origins",
				ErrInvalidSpec, i, e.To)
		}
		ensure(e.From)
		ensure(e.To)
		outEdges[e.From] = append(outEdges[e.From], e)
		indeg[e.To]++
	}

	// Kahn topological sort. A leftover node means the graph has a cycle.
	queue := make([]string, 0, len(nodes))
	for id := range nodes {
		if indeg[id] == 0 {
			queue = append(queue, id)
		}
	}
	sort.Strings(queue) // deterministic processing order
	topo := make([]string, 0, len(nodes))
	for len(queue) > 0 {
		u := queue[0]
		queue = queue[1:]
		topo = append(topo, u)
		for _, e := range outEdges[u] {
			indeg[e.To]--
			if indeg[e.To] == 0 {
				queue = append(queue, e.To)
			}
		}
	}
	if len(topo) != len(nodes) {
		return nil, fmt.Errorf("%w: mixing connection graph contains a cycle", ErrInvalidSpec)
	}

	// Forward path expansion. acc[n] collects every source->n path as
	// (source, total delay, product coefficient).
	acc := make(map[string][]tap, len(nodes)+len(c.sources))
	for sid := range c.sources {
		acc[sid] = []tap{{source: sid, delay: 0, coeff: 1}}
	}
	for _, u := range topo {
		for _, e := range outEdges[u] {
			base := acc[u]
			if len(base) == 0 {
				continue
			}
			propagated := make([]tap, 0, len(base))
			for _, tp := range base {
				propagated = append(propagated, tap{
					source: tp.source,
					delay:  tp.delay + e.Delay,
					coeff:  tp.coeff * e.Coeff,
				})
			}
			acc[e.To] = append(acc[e.To], propagated...)
		}
	}

	gc := &graphCompile{
		taps:    make(map[string][]tap, len(c.access)),
		horizon: make(map[string]int, len(c.access)),
	}
	type tapKey struct {
		source string
		delay  int
	}
	for dest := range c.access {
		agg := make(map[tapKey]int64)
		for _, tp := range acc[dest] {
			k := tapKey{source: tp.source, delay: tp.delay}
			agg[k] += tp.coeff
		}
		taps := make([]tap, 0, len(agg))
		horizon := 0
		for k, coeff := range agg {
			if coeff == 0 {
				// Exact cancellation of parallel paths with equal delay.
				continue
			}
			taps = append(taps, tap{source: k.source, delay: k.delay, coeff: coeff})
			if n := len(c.sources[k.source]) + k.delay; n > horizon {
				horizon = n
			}
		}
		sort.Slice(taps, func(i, j int) bool {
			if taps[i].source != taps[j].source {
				return taps[i].source < taps[j].source
			}
			return taps[i].delay < taps[j].delay
		})
		gc.taps[dest] = taps
		gc.horizon[dest] = horizon
	}
	return gc, nil
}

// evalRange renders n output samples for one destination over the global
// time range [t0, t0+n). srcAt resolves the source sample at absolute
// capture index c; ok is false for absent samples. The dual permission check
// is applied per tap contribution at capture time c and playback time t.
func evalRange(taps []tap, grants map[string][]Interval, n, t0 int,
	srcAt func(source string, captureIndex int) (int64, bool)) []int64 {
	out := make([]int64, n)
	for i := 0; i < n; i++ {
		t := t0 + i
		var sum int64
		for _, tp := range taps {
			c := t - tp.delay
			if c < 0 {
				continue // delayed tap points before the clock start: silence
			}
			x, ok := srcAt(tp.source, c)
			if !ok {
				continue // source sample does not exist: silence
			}
			windows, granted := grants[tp.source]
			if !granted || !containsInterval(windows, c) || !containsInterval(windows, t) {
				continue // capture-time or playback-time authorization failed
			}
			sum += tp.coeff * x
		}
		out[i] = sum
	}
	return out
}

// Render computes the reference tracks for every destination listed in
// spec.Access using the whole-segment (non-blocked) definition. The returned
// map is keyed by destination ID. See Spec.Length for output length behavior.
func Render(spec Spec) (map[string][]int64, error) {
	c, err := compileBase(spec)
	if err != nil {
		return nil, err
	}
	gc, err := c.compileGraph(spec.Edges)
	if err != nil {
		return nil, err
	}
	out := make(map[string][]int64, len(c.access))
	for dest := range c.access {
		n := spec.Length
		if n == 0 {
			n = gc.horizon[dest]
		}
		taps := gc.taps[dest]
		grants := c.access[dest]
		sources := c.sources
		out[dest] = evalRange(taps, grants, n, 0, func(source string, c int) (int64, bool) {
			s := sources[source]
			if c >= 0 && c < len(s) {
				return s[c], true
			}
			return 0, false
		})
	}
	return out, nil
}

// RenderDestination renders a single destination track. If length is zero the
// automatic horizon for that destination is used.
func RenderDestination(spec Spec, destinationID string, length int) ([]int64, error) {
	if length < 0 {
		return nil, fmt.Errorf("%w: length must be >= 0, got %d", ErrInvalidSpec, length)
	}
	c, err := compileBase(spec)
	if err != nil {
		return nil, err
	}
	grants, ok := c.access[destinationID]
	if !ok {
		return nil, fmt.Errorf("%w: unknown destination %q (not present in Access)", ErrInvalidSpec, destinationID)
	}
	gc, err := c.compileGraph(spec.Edges)
	if err != nil {
		return nil, err
	}
	n := length
	if n == 0 {
		n = gc.horizon[destinationID]
	}
	taps := gc.taps[destinationID]
	sources := c.sources
	return evalRange(taps, grants, n, 0, func(source string, c int) (int64, bool) {
		s := sources[source]
		if c >= 0 && c < len(s) {
			return s[c], true
		}
		return 0, false
	}), nil
}
