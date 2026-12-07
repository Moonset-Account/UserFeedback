package offlinecorrection

import (
	"errors"
	"fmt"
	"sort"
	"time"
)

// Correct runs the offline correction over Input and returns the corrected
// time-window histogram together with every traceable correction record.
//
// It is deterministic: equal inputs produce equal results (IDs are assigned in
// a fixed client/tick order and all output slices are ordered).
func Correct(in Input) (*Result, error) {
	cfg := in.Config
	if cfg.WindowSize <= 0 {
		return nil, errors.New("correction: Config.WindowSize must be a positive duration")
	}

	edges := normalizeLatencyBins(cfg.LatencyBins)
	for i, e := range edges {
		if e <= 0 {
			return nil, fmt.Errorf("correction: LatencyBins[%d] must be positive, got %s", i, e)
		}
		if i > 0 && e <= edges[i-1] {
			return nil, fmt.Errorf("correction: LatencyBins must be strictly increasing after sorting, edge %s is out of order", e)
		}
	}

	if len(in.Schedules) == 0 {
		return nil, errors.New("correction: at least one ClientSchedule is required")
	}

	// Validate schedules and resolve pauses.
	type clientState struct {
		sched      ClientSchedule
		pauses     []resolvedPause
		ticks      []PlannedTick
		requests   []Request
		suppressed int
	}
	states := make(map[string]*clientState, len(in.Schedules))
	clientOrder := make([]string, 0, len(in.Schedules))
	for _, cs := range in.Schedules {
		rp, err := validateSchedule(cs)
		if err != nil {
			return nil, fmt.Errorf("correction: %w", err)
		}
		if _, exists := states[cs.ClientID]; exists {
			return nil, fmt.Errorf("correction: duplicate ClientID %q", cs.ClientID)
		}
		states[cs.ClientID] = &clientState{sched: cs, pauses: rp}
		clientOrder = append(clientOrder, cs.ClientID)
	}

	base := cfg.WindowBase
	if base.IsZero() {
		base = in.Schedules[0].Origin
		for _, cs := range in.Schedules[1:] {
			if cs.Origin.Before(base) {
				base = cs.Origin
			}
		}
	}
	horizon := resolveHorizon(cfg.Horizon, in.Schedules, in.Requests)

	// Validate and group requests.
	seenRequest := make(map[string]struct{}, len(in.Requests))
	for _, r := range in.Requests {
		if r.ID == "" {
			return nil, errors.New("correction: a Request has an empty ID")
		}
		if _, dup := seenRequest[r.ID]; dup {
			return nil, fmt.Errorf("correction: duplicate Request.ID %q", r.ID)
		}
		seenRequest[r.ID] = struct{}{}
		st, ok := states[r.ClientID]
		if !ok {
			return nil, fmt.Errorf("correction: request %q references unknown ClientID %q", r.ID, r.ClientID)
		}
		if r.End.Before(r.Start) {
			return nil, fmt.Errorf("correction: request %q ends (%s) before it starts (%s)", r.ID, r.End, r.Start)
		}
		st.requests = append(st.requests, r)
	}
	for _, cid := range clientOrder {
		rs := states[cid].requests
		sort.Slice(rs, func(i, j int) bool { return rs[i].Start.Before(rs[j].Start) })
		for i := 1; i < len(rs); i++ {
			if rs[i].Start.Before(rs[i-1].End) {
				return nil, fmt.Errorf(
					"correction: client %q has overlapping real intervals for requests %q [%s,%s) and %q [%s,%s); "+
						"a closed-loop client has at most one outstanding request",
					cid, rs[i-1].ID, rs[i-1].Start, rs[i-1].End,
					rs[i].ID, rs[i].Start, rs[i].End)
			}
		}
	}

	// Reconstruct every client's planned timeline.
	plans := make(map[string][]PlannedTick, len(clientOrder))
	var stats Stats
	stats.Clients = len(clientOrder)
	for _, cid := range clientOrder {
		st := states[cid]
		ticks, suppressed := buildPlan(st.sched, st.pauses, horizon)
		st.ticks = ticks
		st.suppressed = suppressed
		plans[cid] = ticks
		stats.PlannedTicks += len(ticks)
		stats.PauseSuppressedTicks += suppressed
		stats.Pauses += len(st.pauses)
	}

	var samples []Sample
	var corrections []Correction
	var diagnostics []Diagnostic
	corrSeq := make(map[string]int)

	// Preserve every measured value, windowed by its original planned time.
	for _, r := range in.Requests {
		st := states[r.ClientID]
		plannedAt := resolveRequestPlannedAt(r, st.ticks, &diagnostics)
		idx := windowIndex(base, plannedAt, cfg.WindowSize)
		samples = append(samples, Sample{
			Kind:        SampleMeasured,
			ClientID:    r.ClientID,
			RequestID:   r.ID,
			PlannedAt:   plannedAt,
			WindowIndex: idx,
			Value:       r.End.Sub(r.Start),
		})
		stats.MeasuredSamples++
	}

	// Add one correction per planned tick occupied by a blocking request.
	for _, cid := range clientOrder {
		st := states[cid]
		for _, tk := range st.ticks {
			blocker := findBlockingRequest(st.requests, tk.At)
			if blocker == nil {
				continue
			}
			corrSeq[cid]++
			id := fmt.Sprintf("CORR-%s-%04d", cid, corrSeq[cid])
			idx := windowIndex(base, tk.At, cfg.WindowSize)
			ws, we := windowBounds(base, cfg.WindowSize, idx)
			c := Correction{
				ID:                id,
				ClientID:          cid,
				PlannedAt:         tk.At,
				WindowIndex:       idx,
				WindowStart:       ws,
				WindowEnd:         we,
				BlockingRequestID: blocker.ID,
				BlockingStart:     blocker.Start,
				BlockingEnd:       blocker.End,
				Delay:             blocker.End.Sub(tk.At),
				Leg:               tk.Leg,
			}
			corrections = append(corrections, c)
			samples = append(samples, Sample{
				Kind:         SampleCorrection,
				ClientID:     cid,
				RequestID:    blocker.ID,
				CorrectionID: id,
				PlannedAt:    tk.At,
				WindowIndex:  idx,
				Value:        c.Delay,
			})
			stats.CorrectionSamples++
		}
	}

	// Deterministic sample order.
	sort.SliceStable(samples, func(i, j int) bool {
		a, b := samples[i], samples[j]
		if a.WindowIndex != b.WindowIndex {
			return a.WindowIndex < b.WindowIndex
		}
		if !a.PlannedAt.Equal(b.PlannedAt) {
			return a.PlannedAt.Before(b.PlannedAt)
		}
		if a.Kind != b.Kind {
			return a.Kind < b.Kind // "correction" before "measured"
		}
		if a.RequestID != b.RequestID {
			return a.RequestID < b.RequestID
		}
		return a.CorrectionID < b.CorrectionID
	})

	// Aggregate contiguous windows from the minimum to maximum occupied index.
	accs := make(map[int64]*windowAccumulator)
	blockersByWindow := make(map[int64]map[string]struct{})
	overall := newLatencyHistogram(edges)
	haveWindow := false
	var minIdx, maxIdx int64
	for _, s := range samples {
		acc, ok := accs[s.WindowIndex]
		if !ok {
			acc = newWindowAccumulator(s.WindowIndex, base, cfg.WindowSize, edges)
			accs[s.WindowIndex] = acc
			blockersByWindow[s.WindowIndex] = make(map[string]struct{})
		}
		acc.add(s)
		overall.add(s.Value)
		if s.Kind == SampleCorrection {
			blockersByWindow[s.WindowIndex][s.RequestID] = struct{}{}
		}
		if !haveWindow || s.WindowIndex < minIdx {
			minIdx = s.WindowIndex
		}
		if !haveWindow || s.WindowIndex > maxIdx {
			maxIdx = s.WindowIndex
		}
		haveWindow = true
	}

	windows := make([]WindowResult, 0)
	if haveWindow {
		for idx := minIdx; idx <= maxIdx; idx++ {
			acc := accs[idx]
			if acc == nil {
				acc = newWindowAccumulator(idx, base, cfg.WindowSize, edges)
			}
			windows = append(windows, acc.finalize(blockersByWindow[idx]))
		}
	}

	return &Result{
		WindowBase:  base,
		WindowSize:  cfg.WindowSize,
		Windows:     windows,
		Overall:     overall,
		Corrections: corrections,
		Samples:     samples,
		Plans:       plans,
		Diagnostics: diagnostics,
		Stats:       stats,
	}, nil
}

// ReconstructPlan validates one client schedule and returns its planned
// initiation ticks up to horizon (inclusive). A zero horizon defaults to the
// latest timestamp implied by the schedule and its pauses. This is a
// convenience entry point for callers that only need the reconstructed plan.
func ReconstructPlan(cs ClientSchedule, horizon time.Time) ([]PlannedTick, error) {
	rp, err := validateSchedule(cs)
	if err != nil {
		return nil, err
	}
	if horizon.IsZero() {
		horizon = resolveHorizon(time.Time{}, []ClientSchedule{cs}, nil)
	}
	ticks, _ := buildPlan(cs, rp, horizon)
	return ticks, nil
}

// WindowFor returns the result window containing t, or nil if no window slice
// covers the requested index (the result only contains the contiguous range
// spanning its samples).
func (r *Result) WindowFor(t time.Time) *WindowResult {
	if r == nil {
		return nil
	}
	idx := windowIndex(r.WindowBase, t, r.WindowSize)
	for i := range r.Windows {
		if r.Windows[i].Index == idx {
			return &r.Windows[i]
		}
	}
	return nil
}

// CorrectionsForRequest returns all correction records traced to the given
// original blocking request ID, in generation order.
func (r *Result) CorrectionsForRequest(requestID string) []Correction {
	if r == nil {
		return nil
	}
	var out []Correction
	for _, c := range r.Corrections {
		if c.BlockingRequestID == requestID {
			out = append(out, c)
		}
	}
	return out
}

// CorrectionByID returns the correction with the given ID and true, or zero
// and false if absent.
func (r *Result) CorrectionByID(id string) (Correction, bool) {
	if r == nil {
		return Correction{}, false
	}
	for _, c := range r.Corrections {
		if c.ID == id {
			return c, true
		}
	}
	return Correction{}, false
}

func normalizeLatencyBins(in []time.Duration) []time.Duration {
	if len(in) == 0 {
		return DefaultLatencyBins()
	}
	out := make([]time.Duration, len(in))
	copy(out, in)
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

func resolveHorizon(configured time.Time, schedules []ClientSchedule, requests []Request) time.Time {
	if !configured.IsZero() {
		return configured
	}
	var h time.Time
	consider := func(t time.Time) {
		if t.After(h) {
			h = t
		}
	}
	for _, cs := range schedules {
		consider(cs.Origin)
		for _, p := range cs.Pauses {
			consider(p.End)
			no := p.NewOrigin
			if no.IsZero() {
				no = p.End
			}
			consider(no)
		}
	}
	for _, r := range requests {
		consider(r.Start)
		consider(r.End)
	}
	return h
}

// resolveRequestPlannedAt determines the original planned initiation time for
// a measured request.
func resolveRequestPlannedAt(r Request, ticks []PlannedTick, diagnostics *[]Diagnostic) time.Time {
	if !r.PlannedAt.IsZero() {
		return r.PlannedAt
	}
	for _, t := range ticks {
		if t.At.Equal(r.Start) {
			return t.At
		}
	}
	if len(ticks) == 0 {
		*diagnostics = append(*diagnostics, Diagnostic{
			Code:      DiagNoPlannedTicks,
			Message:   fmt.Sprintf("client %q has no planned tick within the horizon; request %q is windowed by its real Start", r.ClientID, r.ID),
			ClientID:  r.ClientID,
			RequestID: r.ID,
			At:        r.Start,
		})
		return r.Start
	}
	best := ticks[0]
	bestDist := absDuration(ticks[0].At.Sub(r.Start))
	for _, t := range ticks[1:] {
		d := absDuration(t.At.Sub(r.Start))
		if d < bestDist {
			best, bestDist = t, d
		}
	}
	*diagnostics = append(*diagnostics, Diagnostic{
		Code:      DiagPlannedNearestMatch,
		Message:   fmt.Sprintf("request %q has no planned tick at its Start %s; nearest planned tick %s was used for windowing", r.ID, r.Start, best.At),
		ClientID:  r.ClientID,
		RequestID: r.ID,
		At:        best.At,
	})
	return best.At
}

// findBlockingRequest returns the non-overlapping client request whose real
// occupation interval strictly contains plannedAt on the left and right:
//
//	request.Start < plannedAt < request.End
//
// The strict lower bound excludes the blocking request's own initiation
// tick (which is preserved as a measured sample); the strict upper bound
// excludes the exact unblock instant (where the correction delay would be
// zero). Requests are validated non-overlapping per client, so at most one
// match exists.
func findBlockingRequest(requests []Request, plannedAt time.Time) *Request {
	for i := range requests {
		r := &requests[i]
		if r.Start.Before(plannedAt) && plannedAt.Before(r.End) {
			return r
		}
	}
	return nil
}

func absDuration(d time.Duration) time.Duration {
	if d < 0 {
		return -d
	}
	return d
}
