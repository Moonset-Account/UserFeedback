package owdmeasure

import (
	"math"
	"sort"
)

// recvAgg accumulates everything learned about one probe's receive instant.
type recvAgg struct {
	seq     uint64
	sendAbs uint64
	hasRecv bool
	lo      uint64
	hi      uint64
	sources map[string]bool
}

// unwrapForward maps a raw counter value to the smallest absolute tick count
// that is congruent to raw modulo the counter modulus and is not earlier than
// ref. It assumes the true distance is less than one full counter period; a
// larger gap is fundamentally unobservable from fixed-width ticks.
func unwrapForward(ref, raw uint64, width uint) (uint64, bool) {
	if width >= 64 {
		// The full 64-bit space is used: no wrap can be disambiguated, so a
		// raw value earlier than the reference is an invalid backtrack.
		if raw < ref {
			return 0, false
		}
		return raw, true
	}
	mod := uint64(1) << width
	base := ref - ref%mod
	cand := base + raw // cand lies in [base, base+mod)
	if cand < ref {
		if cand > math.MaxUint64-mod {
			return 0, false
		}
		cand += mod
	}
	return cand, true
}

func u64min(a, b uint64) uint64 {
	if a < b {
		return a
	}
	return b
}

func u64max(a, b uint64) uint64 {
	if a > b {
		return a
	}
	return b
}

func fmin(a, b float64) float64 {
	if a < b {
		return a
	}
	return b
}

func fmax(a, b float64) float64 {
	if a > b {
		return a
	}
	return b
}

// ticksToSeconds converts an absolute tick span into a seconds interval,
// propagating the clock frequency uncertainty: seconds = ticks / frequency.
func ticksToSeconds(lo, hi uint64, c Clock) Interval {
	return Interval{
		Lower: float64(lo) / c.FreqMax,
		Upper: float64(hi) / c.FreqMin,
	}
}

func validateClock(c Clock) error {
	if c.Width == 0 || c.Width > 64 {
		return errf("clock width %d out of range 1..64", c.Width)
	}
	if c.FreqMin <= 0 || c.FreqMax < c.FreqMin {
		return errf("invalid frequency range [%v, %v] Hz", c.FreqMin, c.FreqMax)
	}
	return nil
}

// analyzeDirection reconstructs samples, per-segment baselines and adjacent
// OWD variations for one direction.
func analyzeDirection(in DirectionInput) DirectionResult {
	out := DirectionResult{Name: in.Name}
	if err := validateClock(in.Clock); err != nil {
		out.AnyError = append(out.AnyError, err.Error())
		return out
	}

	// 1. Unwrap transmit ticks in probe order. Probes are sent in Seq order.
	sort.Slice(in.Transmits, func(i, j int) bool { return in.Transmits[i].Seq < in.Transmits[j].Seq })
	aggs := make(map[uint64]*recvAgg)
	var order []uint64
	var cursor uint64
	for i, t := range in.Transmits {
		if _, dup := aggs[t.Seq]; dup {
			out.AnyError = append(out.AnyError, errf("duplicate transmit seq %d ignored", t.Seq).Error())
			continue
		}
		var abs uint64
		if i == 0 {
			abs = t.SendTick
		} else {
			next, ok := unwrapForward(cursor, t.SendTick, in.Clock.Width)
			if !ok {
				out.AnyError = append(out.AnyError, errf("send tick backtrack at seq %d", t.Seq).Error())
				next = cursor
			}
			abs = next
		}
		cursor = abs
		aggs[t.Seq] = &recvAgg{seq: t.Seq, sendAbs: abs, sources: map[string]bool{}}
		order = append(order, t.Seq)
	}

	// 2. Single-probe acks, including retransmissions.
	for _, a := range in.Acks {
		agg, ok := aggs[a.Seq]
		if !ok {
			out.AnyError = append(out.AnyError, errf("ack for unknown seq %d ignored", a.Seq).Error())
			continue
		}
		at, ok := unwrapForward(agg.sendAbs, a.ReceiveTick, in.Clock.Width)
		if !ok {
			out.AnyError = append(out.AnyError, errf("ack tick before send at seq %d ignored", a.Seq).Error())
			continue
		}
		agg.sources["retransmit"] = true
		if !agg.hasRecv {
			agg.hasRecv = true
			agg.lo, agg.hi = at, at
		} else {
			agg.lo = u64min(agg.lo, at)
			agg.hi = u64max(agg.hi, at)
		}
	}

	// 3. Grouped acks. The envelope applies to every member; the earliest
	// member send time additionally tightens the lower envelope.
	for _, g := range in.GroupAcks {
		if g.LastSeq < g.FirstSeq {
			out.AnyError = append(out.AnyError, errf("group ack range inverted [%d,%d] ignored", g.FirstSeq, g.LastSeq).Error())
			continue
		}
		var earliestSend uint64
		members := 0
		for s := g.FirstSeq; ; s++ {
			if agg, ok := aggs[s]; ok {
				if members == 0 || agg.sendAbs < earliestSend {
					earliestSend = agg.sendAbs
				}
				members++
			}
			if s == math.MaxUint64 || s == g.LastSeq {
				break
			}
		}
		if members == 0 {
			out.AnyError = append(out.AnyError, errf("group ack [%d,%d] matches no transmit, ignored", g.FirstSeq, g.LastSeq).Error())
			continue
		}
		lo, ok := unwrapForward(earliestSend, g.LoTick, in.Clock.Width)
		if !ok {
			out.AnyError = append(out.AnyError, errf("group ack lo tick invalid on [%d,%d]", g.FirstSeq, g.LastSeq).Error())
			continue
		}
		hi, ok := unwrapForward(lo, g.HiTick, in.Clock.Width)
		if !ok {
			out.AnyError = append(out.AnyError, errf("group ack hi tick before lo on [%d,%d]", g.FirstSeq, g.LastSeq).Error())
			continue
		}
		globalLo, globalHi := lo, hi
		for s := g.FirstSeq; ; s++ {
			agg, ok := aggs[s]
			if ok {
				// A member cannot have been received before it was sent, and
				// cannot be received after the group's last observed tick.
				mLo := u64max(globalLo, agg.sendAbs)
				if mLo > globalHi {
					out.AnyError = append(out.AnyError, errf("group ack [%d,%d] ends before seq %d was sent; member left unconfirmed", g.FirstSeq, g.LastSeq, s).Error())
				} else {
					agg.sources["group_ack"] = true
					if !agg.hasRecv {
						agg.hasRecv = true
						agg.lo, agg.hi = mLo, globalHi
					} else {
						agg.lo = u64min(agg.lo, mLo)
						agg.hi = u64max(agg.hi, globalHi)
					}
				}
			}
			if s == math.MaxUint64 || s == g.LastSeq {
				break
			}
		}
	}

	// 4. Build ordered samples and assign path segments.
	changeSeqs := make([]uint64, 0, len(in.PathChanges))
	for _, pc := range in.PathChanges {
		changeSeqs = append(changeSeqs, pc.AtSeq)
	}
	sort.Slice(changeSeqs, func(i, j int) bool { return changeSeqs[i] < changeSeqs[j] })
	uniq := changeSeqs[:0]
	for _, s := range changeSeqs {
		if len(uniq) == 0 || uniq[len(uniq)-1] != s {
			uniq = append(uniq, s)
		}
	}
	changeSeqs = uniq

	pathIndexOf := func(seq uint64) int {
		idx := 0
		for _, at := range changeSeqs {
			if seq >= at {
				idx++
			} else {
				break
			}
		}
		return idx
	}

	samples := make([]Sample, 0, len(order))
	for _, seq := range order {
		agg := aggs[seq]
		s := Sample{Seq: seq, PathIndex: pathIndexOf(seq)}
		if !agg.hasRecv {
			s.Quality = QualityMissing
		} else {
			iv := ticksToSeconds(agg.lo-agg.sendAbs, agg.hi-agg.sendAbs, in.Clock)
			s.OWD = &iv
			wide := (agg.sources["group_ack"]) ||
				(agg.sources["retransmit"] && agg.lo != agg.hi)
			if wide {
				s.Quality = QualityAmbiguous
				for src := range agg.sources {
					s.AmbiguitySources = append(s.AmbiguitySources, src)
				}
				sort.Strings(s.AmbiguitySources)
			} else {
				s.Quality = QualityExact
			}
		}
		samples = append(samples, s)
	}
	out.Samples = samples

	// 5. Adjacent-sample OWD variations.
	type pairKey struct{ from, to uint64 }
	pairByKey := map[pairKey]PairVariation{}
	for i := 1; i < len(samples); i++ {
		a, b := samples[i-1], samples[i]
		pk := pairKey{a.Seq, b.Seq}
		p := PairVariation{FromSeq: a.Seq, ToSeq: b.Seq}
		switch {
		case a.Quality == QualityMissing || b.Quality == QualityMissing:
			p.Usable = false
			p.Reason = "missing_sample"
		case a.PathIndex != b.PathIndex:
			p.Usable = false
			p.Reason = "path_change"
		default:
			p.Usable = true
			p.Delta = Interval{
				Lower: b.OWD.Lower - a.OWD.Upper,
				Upper: b.OWD.Upper - a.OWD.Lower,
			}
		}
		pairByKey[pk] = p
	}

	// 6. Per-segment baselines and usable measurement spans.
	segBounds := segmentBoundaries(order, changeSeqs)
	for si, b := range segBounds {
		seg := SegmentResult{Index: si, StartSeq: b.start, EndSeq: b.end}
		var baseL, baseU float64
		haveBase := false
		for _, s := range samples {
			if s.Seq < b.start || (b.end != math.MaxUint64 && s.Seq > b.end) {
				continue
			}
			seg.SampleSeqs = append(seg.SampleSeqs, s.Seq)
			if s.OWD != nil {
				if !haveBase {
					baseL, baseU = s.OWD.Lower, s.OWD.Upper
					haveBase = true
				} else {
					baseL = fmin(baseL, s.OWD.Lower)
					baseU = fmin(baseU, s.OWD.Upper)
				}
			}
		}
		if haveBase {
			seg.Baseline = &Interval{Lower: baseL, Upper: baseU}
		}
		for i := 1; i < len(seg.SampleSeqs); i++ {
			if p, ok := pairByKey[pairKey{seg.SampleSeqs[i-1], seg.SampleSeqs[i]}]; ok {
				seg.Pairs = append(seg.Pairs, p)
				if p.Usable {
					seg.Usable = true
				}
			}
		}
		out.Segments = append(out.Segments, seg)
	}
	return out
}

type segBoundary struct{ start, end uint64 }

// segmentBoundaries turns ordered probe seqs and change points into inclusive
// segment ranges.
func segmentBoundaries(orderedSeqs, changeSeqs []uint64) []segBoundary {
	if len(orderedSeqs) == 0 {
		return nil
	}
	first, last := orderedSeqs[0], orderedSeqs[len(orderedSeqs)-1]
	var bounds []segBoundary
	start := first
	for _, at := range changeSeqs {
		if at <= start {
			continue // change before/at current start: skip empty region
		}
		if at > last {
			break // no probe ever observes this or a later change
		}
		bounds = append(bounds, segBoundary{start, at - 1})
		start = at
	}
	if start <= last {
		// The final segment is open ended: any future probe belongs to it.
		bounds = append(bounds, segBoundary{start, math.MaxUint64})
	}
	return bounds
}

// AnalyzeSession runs both directions and performs cross-direction
// corroboration. It never returns an error for contradictory measurements:
// contradictions are first-class results. Structural input problems are kept
// in each DirectionResult.AnyError.
//
// Clock model: let C be the offset of clock B relative to clock A in seconds.
// A->B one-way delay is measuredTickSpan_ab + C and B->A is
// measuredTickSpan_ba - C; the offsets cancel in any round-trip sum. A sample
// is individually valid whenever its tick span is non-negative, but two
// directions can still fail a joint explanation when their minimum possible
// round-trip sum cannot fit any observed RTT window.
func AnalyzeSession(in SessionInput) Report {
	r := Report{
		AB: analyzeDirection(in.AB),
		BA: analyzeDirection(in.BA),
	}
	r.JointlyConsistent = true

	abBySeq := map[uint64]*Interval{}
	baBySeq := map[uint64]*Interval{}
	for i := range r.AB.Samples {
		if s := r.AB.Samples[i]; s.OWD != nil {
			abBySeq[s.Seq] = s.OWD
		}
	}
	for i := range r.BA.Samples {
		if s := r.BA.Samples[i]; s.OWD != nil {
			baBySeq[s.Seq] = s.OWD
		}
	}

	// Feasible shared offset C from non-negativity:
	//   span_ab + C >= 0  =>  C >= max(-Lower_ab)
	//   span_ba - C >= 0  =>  C <= min(Lower_ba)
	cLo := math.Inf(-1)
	cHi := math.Inf(1)
	haveAB, haveBA := false, false
	for iv := range abBySeq {
		haveAB = true
		cLo = fmax(cLo, -abBySeq[iv].Lower)
	}
	for iv := range baBySeq {
		haveBA = true
		cHi = fmin(cHi, baBySeq[iv].Lower)
	}
	if haveAB || haveBA {
		r.SharedOffset = &Interval{Lower: cLo, Upper: cHi}
		// Both sides must contribute a finite bound before the offset can be
		// pinned down; otherwise absolute OWDs stay uncertain.
		r.OffsetKnown = haveAB && haveBA &&
			!math.IsInf(cLo, -1) && !math.IsInf(cHi, 1) && cLo <= cHi
	}

	// RTT window corroboration on probes confirmed in both directions.
	for _, w := range in.RTTWindows {
		if w.Lower < 0 || w.Upper < w.Lower {
			continue
		}
		// Stable iteration for deterministic reporting.
		seqs := make([]uint64, 0, len(abBySeq))
		for seq := range abBySeq {
			if _, ok := baBySeq[seq]; ok {
				seqs = append(seqs, seq)
			}
		}
		sort.Slice(seqs, func(i, j int) bool { return seqs[i] < seqs[j] })
		for _, seq := range seqs {
			abIV, baIV := abBySeq[seq], baBySeq[seq]
			sum := Interval{Lower: abIV.Lower + baIV.Lower, Upper: abIV.Upper + baIV.Upper}
			if sum.Lower > w.Upper || sum.Upper < w.Lower {
				r.JointlyConsistent = false
				rtt := Interval{Lower: w.Lower, Upper: w.Upper}
				r.Contradictions = append(r.Contradictions, Contradiction{
					Kind: "rtt_window",
					Detail: errf("probe %d: A->B OWD [%g,%g] s and B->A OWD [%g,%g] s are each valid alone, but their sum [%g,%g] s cannot fit RTT window [%g,%g] s, so no single clock/offset interpretation explains both directions",
						seq, abIV.Lower, abIV.Upper, baIV.Lower, baIV.Upper,
						sum.Lower, sum.Upper, w.Lower, w.Upper).Error(),
					OWDAB: *abIV,
					OWDBA: *baIV,
					RTT:   &rtt,
				})
			}
		}
	}
	return r
}
