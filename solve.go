package subtitleaudit

import (
	"math"
	"sort"
)

// infCost is the "unreachable" marker for DP costs. Real costs are tiny in
// the intended frame/cue counts.
const infCost int64 = math.MaxInt64 / 4

// state is the DP vertex. i = final cues already covered; ja/jb = next
// unused cue index in ProofA/ProofB; last = source of the previous block
// ("" at the start). last is part of the state because the switch cost
// depends on it.
type state struct {
	i    int
	ja   int
	jb   int
	last SourceID
}

// edge is one feasible DP transition. block is non-nil for a correspondence
// block; skip is non-nil for an unused-proof-cue gap.
type edge struct {
	from  state
	to    state
	cost  int64
	block *Block
	skip  *SkipEvent
}

type solver struct {
	opts  Options
	final []Cue
	pa    []Cue
	pb    []Cue
	n     int
	na    int
	nb    int
}

var stateLasts = []SourceID{"", SourceA, SourceB}

// Review validates the evidence bundle and computes the minimum-cost source
// explanation for Final against ProofA and ProofB.
func Review(req ReviewRequest) (*Report, error) {
	opts := req.Options.withDefaults()

	if req.Final == nil {
		return nil, &ValidationError{Role: "final", Reason: "final screening script is required"}
	}
	if req.ProofA == nil {
		return nil, &ValidationError{Role: "proof-a", Reason: "first proof script is required"}
	}
	if req.ProofB == nil {
		return nil, &ValidationError{Role: "proof-b", Reason: "second proof script is required"}
	}
	if err := validateScript(req.Final, "final"); err != nil {
		return nil, err
	}
	if err := validateScript(req.ProofA, "proof-a"); err != nil {
		return nil, err
	}
	if err := validateScript(req.ProofB, "proof-b"); err != nil {
		return nil, err
	}
	if req.Master != nil {
		if err := validateScript(req.Master, "master"); err != nil {
			return nil, err
		}
	}
	if opts.SwitchCost < 0 || opts.SourceSkipCost < 0 {
		return nil, &ValidationError{Role: "options", Reason: "costs must be non-negative"}
	}

	s := &solver{
		opts:  opts,
		final: req.Final.Cues,
		pa:    req.ProofA.Cues,
		pb:    req.ProofB.Cues,
		n:     len(req.Final.Cues),
		na:    len(req.ProofA.Cues),
		nb:    len(req.ProofB.Cues),
	}

	result, err := s.solve()
	if err != nil {
		return nil, err
	}

	report := &Report{Result: result}
	if req.Master != nil {
		report.Master = auditMaster(req.Master, req.Final, result.Best, opts)
	}
	return report, nil
}

func (s *solver) sourceCues(src SourceID) []Cue {
	if src == SourceA {
		return s.pa
	}
	return s.pb
}

func (u state) pointer(src SourceID) int {
	if src == SourceA {
		return u.ja
	}
	return u.jb
}

func (u *state) advancePointer(src SourceID, delta int) {
	if src == SourceA {
		u.ja += delta
	} else {
		u.jb += delta
	}
}

// transitions enumerates every gate-passing outgoing transition from u in a
// fixed deterministic order: shape order (1:1, 1:2, 2:1), then source A then
// B, then source skips (A then B).
func (s *solver) transitions(u state) []edge {
	out := make([]edge, 0, 8)

	for _, sh := range allowedShapes {
		if u.i+sh.kf > s.n {
			continue
		}
		for _, src := range []SourceID{SourceA, SourceB} {
			cues := s.sourceCues(src)
			p := u.pointer(src)
			if p+sh.ks > len(cues) {
				continue
			}
			frLo, frHi := u.i, u.i+sh.kf
			srLo, srHi := p, p+sh.ks
			if !blockMatches(s.final, frLo, frHi, cues, srLo, srHi, s.opts) {
				continue
			}

			blk := &Block{
				FinalStart:  frLo,
				FinalEnd:    frHi,
				Source:      src,
				SourceStart: srLo,
				SourceEnd:   srHi,
				Shape:       sh.code,
			}
			if u.last != "" && u.last != src {
				blk.IncurredSwitch = true
				blk.SwitchCost = s.opts.SwitchCost
				blk.Cost = s.opts.SwitchCost
			}

			to := u
			to.i = u.i + sh.kf
			to.advancePointer(src, sh.ks)
			to.last = src

			out = append(out, edge{from: u, to: to, cost: blk.Cost, block: blk})
		}
	}

	if s.opts.AllowSourceSkips {
		for _, src := range []SourceID{SourceA, SourceB} {
			cues := s.sourceCues(src)
			p := u.pointer(src)
			if p >= len(cues) {
				continue
			}
			skip := &SkipEvent{Source: src, Index: p, Cost: s.opts.SourceSkipCost}
			to := u
			to.advancePointer(src, 1)
			// A skipped unused cue is not a selected segment and does not
			// reset the previous-block source context.
			to.last = u.last
			out = append(out, edge{from: u, to: to, cost: skip.Cost, skip: skip})
		}
	}

	return out
}

// solve runs the forward DP, the backward DP with capped optimal-path
// counting, exact optimal-edge consensus and tie-aware backtrack retention.
func (s *solver) solve() (*Result, error) {
	start := state{}

	// ---- Forward DP: f[u] = minimum cost from start to u. ----
	f := map[state]int64{start: 0}
	allEdges := make([]edge, 0, 64)

	// Every transition increases i+ja+jb, so nested ascending loops are a
	// topological order; the innermost last loop covers the label component.
	for i := 0; i <= s.n; i++ {
		for ja := 0; ja <= s.na; ja++ {
			for jb := 0; jb <= s.nb; jb++ {
				for _, last := range stateLasts {
					u := state{i: i, ja: ja, jb: jb, last: last}
					fu, reachable := f[u]
					if !reachable {
						continue
					}
					for _, e := range s.transitions(u) {
						allEdges = append(allEdges, e)
						nd := fu + e.cost
						if cur, ok := f[e.to]; !ok || nd < cur {
							f[e.to] = nd
						}
					}
				}
			}
		}
	}

	opt := infCost
	for u, c := range f {
		if u.i == s.n && c < opt {
			opt = c
		}
	}
	if opt >= infCost {
		return nil, ErrNoAlignment
	}

	// ---- Backward DP: b[u] = minimum cost from u to a complete terminal. ----
	b := map[state]int64{}
	ways := map[state]int{}
	waysCap := s.opts.MaxAlternatives + 1

	for i := s.n; i >= 0; i-- {
		for ja := s.na; ja >= 0; ja-- {
			for jb := s.nb; jb >= 0; jb-- {
				for _, last := range stateLasts {
					u := state{i: i, ja: ja, jb: jb, last: last}
					if i == s.n {
						b[u] = 0
						ways[u] = 1
						continue
					}
					best := int64(infCost)
					for _, e := range s.transitions(u) {
						bv, ok := b[e.to]
						if !ok || bv >= infCost {
							continue
						}
						if cand := e.cost + bv; cand < best {
							best = cand
						}
					}
					b[u] = best

					w := 0
					if best < infCost {
						for _, e := range s.transitions(u) {
							bv, ok := b[e.to]
							if !ok || bv >= infCost {
								continue
							}
							if e.cost+bv != best {
								continue
							}
							w += ways[e.to]
							if w > waysCap {
								w = waysCap
								break
							}
						}
					}
					ways[u] = w
				}
			}
		}
	}

	optimalEdge := func(e edge) bool {
		fu := f[e.from]
		bv, ok := b[e.to]
		if !ok || bv >= infCost {
			return false
		}
		return fu+e.cost+bv == opt
	}

	// ---- Exact per-cue candidate sources across ALL optimal paths. ----
	candidates := make([]map[SourceID]struct{}, s.n)
	for i := range candidates {
		candidates[i] = map[SourceID]struct{}{}
	}
	for _, e := range allEdges {
		if e.block == nil || !optimalEdge(e) {
			continue
		}
		blk := e.block
		for ci := blk.FinalStart; ci < blk.FinalEnd; ci++ {
			candidates[ci][blk.Source] = struct{}{}
		}
	}

	cueConsensus, consensusRuns, ambiguousRuns, track, trackSkipped := s.buildConsensus(candidates)

	// ---- Retain distinct optimal backtracks (capped). ----
	alternatives := s.enumerateOptimal(f, b, opt)

	res := &Result{
		OptimalCost:            opt,
		SwitchCost:             s.opts.SwitchCost,
		Alternatives:           alternatives,
		AlternativeLimit:       s.opts.MaxAlternatives,
		AlternativesTruncated:  ways[start] > s.opts.MaxAlternatives,
		OptimalPathCountCapped: ways[start],
		ConsensusRuns:          consensusRuns,
		AmbiguousRuns:          ambiguousRuns,
		CueConsensus:           cueConsensus,
		Track:                  track,
		TrackSkipped:           trackSkipped,
	}
	if len(alternatives) > 0 {
		res.Best = alternatives[0]
	}
	return res, nil
}

// buildConsensus turns per-cue candidate source sets into cue consensus
// records, merged frame runs and the optional expanded frame track.
func (s *solver) buildConsensus(candidates []map[SourceID]struct{}) ([]CueConsensus, []FrameRun, []FrameRun, *FrameTrack, bool) {
	ccs := make([]CueConsensus, 0, s.n)
	firstFrame := int64(0)
	lastFrame := int64(0)
	haveRange := false
	totalCells := int64(0)

	for ci, c := range s.final {
		set := candidates[ci]
		cc := CueConsensus{CueIndex: ci, Candidates: sortedSources(set)}
		if len(set) == 1 {
			for src := range set {
				cc.Unanimous = true
				cc.Source = src
			}
		}
		cc.StartFrame = c.StartFrame
		cc.EndFrame = c.EndFrame
		ccs = append(ccs, cc)

		totalCells += c.EndFrame - c.StartFrame
		if !haveRange || c.StartFrame < firstFrame {
			firstFrame = c.StartFrame
		}
		if !haveRange || c.EndFrame > lastFrame {
			lastFrame = c.EndFrame
		}
		haveRange = true
	}

	type interval struct {
		start int64
		end   int64
		label FrameLabel
		src   SourceID
	}
	ivs := make([]interval, 0, len(ccs))
	for _, cc := range ccs {
		if cc.Unanimous {
			ivs = append(ivs, interval{cc.StartFrame, cc.EndFrame, labelForSource(cc.Source), cc.Source})
		} else {
			ivs = append(ivs, interval{cc.StartFrame, cc.EndFrame, FrameMixed, ""})
		}
	}
	sort.SliceStable(ivs, func(i, j int) bool {
		if ivs[i].start != ivs[j].start {
			return ivs[i].start < ivs[j].start
		}
		return ivs[i].end < ivs[j].end
	})

	mergeRuns := func(label FrameLabel) []FrameRun {
		var runs []FrameRun
		curStart, curEnd := int64(0), int64(0)
		curSource := SourceID("")
		haveCur := false
		flush := func() {
			if haveCur {
				runs = append(runs, FrameRun{Start: curStart, End: curEnd, Source: curSource})
			}
		}
		for _, iv := range ivs {
			if iv.label != label {
				continue
			}
			if haveCur && iv.start <= curEnd {
				if iv.end > curEnd {
					curEnd = iv.end
				}
				continue
			}
			flush()
			curStart, curEnd = iv.start, iv.end
			curSource = iv.src
			haveCur = true
		}
		flush()
		return runs
	}
	consensusRuns := mergeRuns(FrameProofA)
	consensusRuns = append(consensusRuns, mergeRuns(FrameProofB)...)
	sortFrameRuns(consensusRuns)
	ambiguousRuns := mergeRuns(FrameMixed)

	// Expanded per-frame track, guarded against enormous frame coordinates.
	var track *FrameTrack
	trackSkipped := false
	span := lastFrame - firstFrame
	if haveRange && span >= 0 && span <= s.opts.MaxTrackFrames && totalCells <= s.opts.MaxTrackFrames {
		labels := make([]FrameLabel, span)
		for _, cc := range ccs {
			lab := FrameMixed
			if cc.Unanimous {
				lab = labelForSource(cc.Source)
			}
			for f := cc.StartFrame; f < cc.EndFrame; f++ {
				idx := f - firstFrame
				if idx >= 0 && idx < int64(len(labels)) {
					labels[idx] = lab
				}
			}
		}
		track = &FrameTrack{FirstFrame: firstFrame, LastFrame: lastFrame, Labels: labels}
	} else if haveRange {
		trackSkipped = true
	}

	return ccs, consensusRuns, ambiguousRuns, track, trackSkipped
}

// enumerateOptimal performs a depth-first walk over globally optimal edges
// and retains up to MaxAlternatives distinct complete explanations.
func (s *solver) enumerateOptimal(f map[state]int64, b map[state]int64, opt int64) []*Explanation {
	maxAlt := s.opts.MaxAlternatives
	paths := make([]*Explanation, 0, maxAlt)
	blocks := make([]Block, 0, s.n)
	skips := make([]SkipEvent, 0)
	cost := int64(0)
	switches := 0

	var dfs func(u state)
	dfs = func(u state) {
		if len(paths) >= maxAlt {
			return
		}
		if u.i == s.n {
			p := &Explanation{
				Blocks:      append([]Block(nil), blocks...),
				Skips:       append([]SkipEvent(nil), skips...),
				Cost:        cost,
				SwitchCount: switches,
			}
			paths = append(paths, p)
			return
		}
		for _, e := range s.transitions(u) {
			fu := f[e.from]
			bv, ok := b[e.to]
			if !ok || bv >= infCost || fu+e.cost+bv != opt {
				continue
			}
			if e.block != nil {
				blocks = append(blocks, *e.block)
				if e.block.IncurredSwitch {
					switches++
				}
			} else if e.skip != nil {
				skips = append(skips, *e.skip)
			}
			cost += e.cost

			dfs(e.to)

			cost -= e.cost
			if e.block != nil {
				blocks = blocks[:len(blocks)-1]
				if e.block.IncurredSwitch {
					switches--
				}
			} else if e.skip != nil {
				skips = skips[:len(skips)-1]
			}
			if len(paths) >= maxAlt {
				return
			}
		}
	}
	dfs(state{})
	return paths
}

func labelForSource(src SourceID) FrameLabel {
	if src == SourceA {
		return FrameProofA
	}
	return FrameProofB
}

func sortedSources(set map[SourceID]struct{}) []SourceID {
	out := make([]SourceID, 0, len(set))
	for src := range set {
		out = append(out, src)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

func sortFrameRuns(runs []FrameRun) {
	sort.SliceStable(runs, func(i, j int) bool {
		if runs[i].Start != runs[j].Start {
			return runs[i].Start < runs[j].Start
		}
		return runs[i].End < runs[j].End
	})
}
