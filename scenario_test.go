package subtitleaudit_test

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"

	sa "subtitleaudit"
)

// interleavingBundle builds the A-B-A-B interleaving scenario that mixes
// 1:1, 2:1 merge and 1:2 split correspondences. Every segment exists in
// exactly one proof, so the source sequence is forced.
func interleavingBundle() (master, a, b, final *sa.Script, opts sa.Options) {
	opts = testOptions()
	opts.SwitchCost = 3

	master = mkScript("总稿",
		mkCue(1, "甲段一", 0, 10),
		mkCue(2, "乙段切换段", 10, 22),
		mkCue(3, "甲段二", 22, 34),
		mkCue(4, "乙段二", 34, 44),
	)
	a = mkScript("校样甲",
		mkCue(11, "甲段一", 0, 10),
		mkCue(12, "甲段", 22, 28),
		mkCue(13, "二", 28, 34),
	)
	b = mkScript("校样乙",
		mkCue(21, "乙段切换段", 10, 22),
		mkCue(22, "乙段二", 34, 44),
	)
	final = mkScript("最终放映稿",
		mkCue(1, "甲段一", 0, 10),
		mkCue(2, "乙段", 10, 16),
		mkCue(3, "切换段", 16, 22),
		mkCue(4, "甲段二", 22, 34),
		mkCue(5, "乙段二", 34, 44),
	)
	return master, a, b, final, opts
}

// TestInterleavingForcedSwitches verifies alternating source selection with
// mixed split/merge shapes, the fixed switch cost and exact consensus runs.
func TestInterleavingForcedSwitches(t *testing.T) {
	master, a, b, final, opts := interleavingBundle()
	rep, err := sa.Review(sa.ReviewRequest{
		Master: master, ProofA: a, ProofB: b, Final: final, Options: opts,
	})
	requireNoErr(t, err)
	r := rep.Result

	if len(r.Alternatives) != 1 {
		t.Fatalf("Alternatives = %d, want exactly 1 (unique forced path)", len(r.Alternatives))
	}
	best := r.Best
	wantSeq := []string{"1:1/proof-a", "2:1/proof-b", "1:2/proof-a", "1:1/proof-b"}
	if got := blockSequence(best); !reflect.DeepEqual(got, wantSeq) {
		t.Fatalf("block sequence = %v, want %v", got, wantSeq)
	}
	if best.SwitchCount != 3 {
		t.Fatalf("SwitchCount = %d, want 3", best.SwitchCount)
	}
	if r.OptimalCost != 9 { // 3 switches * SwitchCost 3
		t.Fatalf("OptimalCost = %d, want 9", r.OptimalCost)
	}
	for i, wantSwitch := range []bool{false, true, true, true} {
		if best.Blocks[i].IncurredSwitch != wantSwitch {
			t.Errorf("block %d IncurredSwitch = %v, want %v", i, best.Blocks[i].IncurredSwitch, wantSwitch)
		}
	}
	wantRuns := []sa.FrameRun{
		{Start: 0, End: 10, Source: sa.SourceA},
		{Start: 10, End: 22, Source: sa.SourceB},
		{Start: 22, End: 34, Source: sa.SourceA},
		{Start: 34, End: 44, Source: sa.SourceB},
	}
	if !frameRunsEqual(r.ConsensusRuns, wantRuns) {
		t.Fatalf("ConsensusRuns = %+v\nwant %+v", r.ConsensusRuns, wantRuns)
	}
	if len(r.AmbiguousRuns) != 0 {
		t.Fatalf("AmbiguousRuns = %+v, want none", r.AmbiguousRuns)
	}
	// Frame-level spot checks on the half-open convention.
	checks := map[int64]sa.FrameLabel{
		5: sa.FrameProofA, 9: sa.FrameProofA,
		10: sa.FrameProofB, 21: sa.FrameProofB,
		22: sa.FrameProofA, 33: sa.FrameProofA,
		34: sa.FrameProofB, 43: sa.FrameProofB,
		44: sa.FrameEmpty, 100: sa.FrameEmpty,
	}
	for f, want := range checks {
		if got := r.Track.At(f); got != want {
			t.Errorf("Track.At(%d) = %d want %d", f, got, want)
		}
	}
	if rep.Master == nil || !rep.Master.AllCorroborated {
		t.Fatalf("master audit should fully corroborate: %+v", rep.Master)
	}

	// Removing one master segment must downgrade the advisory audit only;
	// the solver result is unchanged.
	master.Cues = master.Cues[:2] // keep 甲段一 and 乙段切换段
	rep2, err := sa.Review(sa.ReviewRequest{Master: master, ProofA: a, ProofB: b, Final: final, Options: opts})
	requireNoErr(t, err)
	if rep2.Master.AllCorroborated || rep2.Master.Corroborated != 2 {
		t.Fatalf("partial master audit = %+v, want 2/4", rep2.Master)
	}
	missing := rep2.Master.Checks[2]
	if missing.Corroborated || missing.Reason == "" {
		t.Fatalf("block 2 check should be uncorroborated with reason: %+v", missing)
	}
}

// TestRepeatedLineTieKeepsTwoBacktracks is the headline tie case: both proofs
// carry the same repeated dialogue at the same positions. Under strict
// contiguous alignment the two zero-switch explanations (all-A and all-B)
// are the unique optimal paths; the module must retain both backtracks and
// report every repeated frame as mixed in the cross-optimal consensus.
func TestRepeatedLineTieKeepsTwoBacktracks(t *testing.T) {
	opts := testOptions() // AllowSourceSkips=false by default
	proofA := mkScript("校样甲",
		mkCue(11, "我们走吧", 10, 20),
		mkCue(12, "明天再说", 20, 30),
	)
	proofB := mkScript("校样乙",
		mkCue(21, "我们走吧", 10, 20),
		mkCue(22, "明天再说", 20, 30),
	)
	final := mkScript("最终放映稿",
		mkCue(1, "我们走吧", 10, 20),
		mkCue(2, "明天再说", 20, 30),
	)
	rep, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireNoErr(t, err)
	r := rep.Result

	if r.OptimalCost != 0 {
		t.Fatalf("OptimalCost = %d, want 0 (either proof alone gives zero switches)", r.OptimalCost)
	}
	if len(r.Alternatives) != 2 {
		t.Fatalf("Alternatives = %d, want exactly two tie backtracks: %v", len(r.Alternatives), dumpPaths(r.Alternatives))
	}
	if r.AlternativesTruncated || r.OptimalPathCountCapped != 2 {
		t.Fatalf("count capped=%d truncated=%v, want 2/false", r.OptimalPathCountCapped, r.AlternativesTruncated)
	}
	seqs := [][]sa.SourceID{
		{cueSource(r.Alternatives[0], 0), cueSource(r.Alternatives[0], 1)},
		{cueSource(r.Alternatives[1], 0), cueSource(r.Alternatives[1], 1)},
	}
	want := [][]sa.SourceID{{sa.SourceA, sa.SourceA}, {sa.SourceB, sa.SourceB}}
	if !reflect.DeepEqual(seqs, want) {
		t.Fatalf("tie backtrack sources = %v, want %v (order deterministic A-first)", seqs, want)
	}
	for _, exp := range r.Alternatives {
		if exp.SwitchCount != 0 || exp.Cost != 0 {
			t.Fatalf("tie explanation should have zero cost/switches: %+v", exp)
		}
	}
	// No frame has a source common to ALL optimal explanations.
	if len(r.ConsensusRuns) != 0 {
		t.Fatalf("ConsensusRuns = %+v, want empty (full tie)", r.ConsensusRuns)
	}
	wantMixed := []sa.FrameRun{{Start: 10, End: 30}}
	if !frameRunsEqual(r.AmbiguousRuns, wantMixed) {
		t.Fatalf("AmbiguousRuns = %+v want %+v", r.AmbiguousRuns, wantMixed)
	}
	for i, cc := range r.CueConsensus {
		if cc.Unanimous || !reflect.DeepEqual(cc.Candidates, []sa.SourceID{sa.SourceA, sa.SourceB}) {
			t.Errorf("cue %d consensus = %+v, want non-unanimous {A,B}", i, cc)
		}
	}
	if r.Track.At(15) != sa.FrameMixed || r.Track.At(25) != sa.FrameMixed {
		t.Fatalf("track should label repeated frames mixed: %+v", r.Track.Labels)
	}
}

// TestPartialConsensusTieWithCrossedNeighbors builds the forensic case where
// a forced-B line precedes a repeated line and a forced-A line follows it.
// Two optimal explanations tie at one switch each; the surrounding frames are
// unanimously sourced while the repeated segment is ambiguous. One branch
// must skip an unselected earlier proof cue, exercising source gaps.
func TestPartialConsensusTieWithCrossedNeighbors(t *testing.T) {
	opts := testOptions()
	opts.AllowSourceSkips = true
	opts.SourceSkipCost = 0

	proofA := mkScript("校样甲",
		mkCue(11, "重复台词", 10, 20),
		mkCue(12, "结尾台词", 20, 30),
	)
	proofB := mkScript("校样乙",
		mkCue(21, "开头台词", 0, 10),
		mkCue(22, "重复台词", 10, 20),
	)
	final := mkScript("最终放映稿",
		mkCue(1, "开头台词", 0, 10),
		mkCue(2, "重复台词", 10, 20),
		mkCue(3, "结尾台词", 20, 30),
	)
	rep, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireNoErr(t, err)
	r := rep.Result

	if r.OptimalCost != 1 { // one switch in either tie branch
		t.Fatalf("OptimalCost = %d want 1", r.OptimalCost)
	}
	labelByCue := map[int]map[sa.SourceID]bool{}
	for _, exp := range r.Alternatives {
		for ci := 0; ci < 3; ci++ {
			src := cueSource(exp, ci)
			if labelByCue[ci] == nil {
				labelByCue[ci] = map[sa.SourceID]bool{}
			}
			labelByCue[ci][src] = true
		}
	}
	if !reflect.DeepEqual(labelByCue[0], map[sa.SourceID]bool{sa.SourceB: true}) {
		t.Errorf("cue0 should be B in every retained backtrack: %v", labelByCue[0])
	}
	if !reflect.DeepEqual(labelByCue[2], map[sa.SourceID]bool{sa.SourceA: true}) {
		t.Errorf("cue2 should be A in every retained backtrack: %v", labelByCue[2])
	}
	if !reflect.DeepEqual(labelByCue[1], map[sa.SourceID]bool{sa.SourceA: true, sa.SourceB: true}) {
		t.Errorf("cue1 repeated line must be attributed A and B across backtracks: %v", labelByCue[1])
	}
	wantConsensus := []sa.FrameRun{
		{Start: 0, End: 10, Source: sa.SourceB},
		{Start: 20, End: 30, Source: sa.SourceA},
	}
	if !frameRunsEqual(r.ConsensusRuns, wantConsensus) {
		t.Fatalf("ConsensusRuns = %+v want %+v", r.ConsensusRuns, wantConsensus)
	}
	wantMixed := []sa.FrameRun{{Start: 10, End: 20}}
	if !frameRunsEqual(r.AmbiguousRuns, wantMixed) {
		t.Fatalf("AmbiguousRuns = %+v want %+v", r.AmbiguousRuns, wantMixed)
	}

	// Enumeration cap must not weaken the exact consensus: with cap 1 the
	// retained backtracks are truncated but the edge analysis still finds
	// both labels for the repeated cue.
	capped := opts
	capped.MaxAlternatives = 1
	rep2, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: capped})
	requireNoErr(t, err)
	r2 := rep2.Result
	if len(r2.Alternatives) != 1 || !r2.AlternativesTruncated {
		t.Fatalf("cap=1: alternatives=%d truncated=%v", len(r2.Alternatives), r2.AlternativesTruncated)
	}
	mid := r2.CueConsensus[1]
	if mid.Unanimous || !reflect.DeepEqual(mid.Candidates, []sa.SourceID{sa.SourceA, sa.SourceB}) {
		t.Fatalf("cap must not affect consensus: %+v", mid)
	}
	if !frameRunsEqual(r2.AmbiguousRuns, wantMixed) {
		t.Fatalf("capped AmbiguousRuns = %+v", r2.AmbiguousRuns)
	}
}

// TestDeterministicOutput runs the same tie bundle twice and compares the
// full JSON report, ensuring map iteration cannot leak into ordering.
func TestDeterministicOutput(t *testing.T) {
	opts := testOptions()
	a := mkScript("校样甲", mkCue(1, "重复", 0, 10), mkCue(2, "第二", 10, 20))
	b := mkScript("校样乙", mkCue(1, "重复", 0, 10), mkCue(2, "第二", 10, 20))
	f := mkScript("最终", mkCue(1, "重复", 0, 10), mkCue(2, "第二", 10, 20))
	req := sa.ReviewRequest{ProofA: a, ProofB: b, Final: f, Options: opts}

	r1, err := sa.Review(req)
	requireNoErr(t, err)
	r2, err := sa.Review(req)
	requireNoErr(t, err)
	j1, err := json.Marshal(r1.Result)
	requireNoErr(t, err)
	j2, err := json.Marshal(r2.Result)
	requireNoErr(t, err)
	if string(j1) != string(j2) {
		t.Fatalf("non-deterministic result:\n%s\nvs\n%s", j1, j2)
	}
}

func dumpPaths(paths []*sa.Explanation) []string {
	out := make([]string, 0, len(paths))
	for _, p := range paths {
		out = append(out, strings.Join(blockSequence(p), ",")+" cost="+itoa64(p.Cost)+" switches="+itoa(p.SwitchCount)+" skips="+itoa(len(p.Skips)))
	}
	return out
}

func itoa64(v int64) string {
	if v == 0 {
		return "0"
	}
	neg := v < 0
	if neg {
		v = -v
	}
	var buf [20]byte
	i := len(buf)
	for v > 0 {
		i--
		buf[i] = byte('0' + v%10)
		v /= 10
	}
	if neg {
		i--
		buf[i] = '-'
	}
	return string(buf[i:])
}

func itoa(v int) string { return itoa64(int64(v)) }
