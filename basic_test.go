package subtitleaudit_test

import (
	"errors"
	"testing"

	sa "subtitleaudit"
)

// ---- synthetic data builders (all data is local and invented) ----

func mkCue(no int, text string, start, end int64) sa.Cue {
	return sa.Cue{No: no, Text: text, StartFrame: start, EndFrame: end}
}

func mkScript(name string, cues ...sa.Cue) *sa.Script {
	return &sa.Script{Name: name, Cues: cues}
}

func testOptions() sa.Options {
	o := sa.DefaultOptions()
	o.FrameTolerance = 0
	o.SwitchCost = 1
	o.MaxAlternatives = 16
	return o
}

// cueSource returns the source label attributed to final cue index ci in exp.
func cueSource(exp *sa.Explanation, ci int) sa.SourceID {
	for _, b := range exp.Blocks {
		if ci >= b.FinalStart && ci < b.FinalEnd {
			return b.Source
		}
	}
	return ""
}

// blockShapeSequence returns "(shape,source)" pairs of an explanation.
func blockSequence(exp *sa.Explanation) []string {
	out := make([]string, 0, len(exp.Blocks))
	for _, b := range exp.Blocks {
		out = append(out, b.Shape+"/"+string(b.Source))
	}
	return out
}

func requireNoErr(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
}

func requireErrIs(t *testing.T, err error, target error) {
	t.Helper()
	if err == nil {
		t.Fatalf("expected error wrapping %v, got nil", target)
	}
	if !errors.Is(err, target) {
		t.Fatalf("expected error wrapping %v, got %v", target, err)
	}
}

// TestNormalOneToOneBaseline verifies the ordinary 1:1 case: exact text and
// frames match ProofA only, cost zero, one explanation and one merged
// unanimous frame run covering the whole final timeline.
func TestNormalOneToOneBaseline(t *testing.T) {
	opts := testOptions()
	master := mkScript("总稿",
		mkCue(1, "第一句台词", 0, 24),
		mkCue(2, "第二句台词", 24, 48),
		mkCue(3, "第三句台词", 48, 72),
	)
	proofA := mkScript("校样甲",
		mkCue(101, "第一句台词", 0, 24),
		mkCue(102, "第二句台词", 24, 48),
		mkCue(103, "第三句台词", 48, 72),
	)
	proofB := mkScript("校样乙",
		mkCue(201, "乙稿的第一句", 0, 24),
		mkCue(202, "乙稿的第二句", 24, 48),
		mkCue(203, "乙稿的第三句", 48, 72),
	)
	final := mkScript("最终放映稿",
		mkCue(7, "第一句台词", 0, 24),
		mkCue(8, "第二句台词", 24, 48),
		mkCue(9, "第三句台词", 48, 72),
	)

	rep, err := sa.Review(sa.ReviewRequest{
		Master: master, ProofA: proofA, ProofB: proofB, Final: final, Options: opts,
	})
	requireNoErr(t, err)
	r := rep.Result

	if r.OptimalCost != 0 {
		t.Fatalf("OptimalCost = %d, want 0", r.OptimalCost)
	}
	if len(r.Alternatives) != 1 {
		t.Fatalf("Alternatives = %d, want 1: %+v", len(r.Alternatives), r.Alternatives)
	}
	best := r.Best
	if best.SwitchCount != 0 || len(best.Blocks) != 3 {
		t.Fatalf("best explanation blocks=%d switches=%d", len(best.Blocks), best.SwitchCount)
	}
	for i, b := range best.Blocks {
		if b.Source != sa.SourceA || b.Shape != "1:1" || b.IncurredSwitch {
			t.Fatalf("block %d unexpected: %+v", i, b)
		}
	}
	wantRuns := []sa.FrameRun{{Start: 0, End: 72, Source: sa.SourceA}}
	if !frameRunsEqual(r.ConsensusRuns, wantRuns) {
		t.Fatalf("ConsensusRuns = %+v, want %+v", r.ConsensusRuns, wantRuns)
	}
	if len(r.AmbiguousRuns) != 0 {
		t.Fatalf("AmbiguousRuns = %+v, want empty", r.AmbiguousRuns)
	}
	if r.Track == nil {
		t.Fatal("Track is nil")
	}
	for f, want := range map[int64]sa.FrameLabel{0: sa.FrameProofA, 23: sa.FrameProofA, 24: sa.FrameProofA, 71: sa.FrameProofA, 72: sa.FrameEmpty} {
		if got := r.Track.At(f); got != want {
			t.Errorf("Track.At(%d) = %d, want %d", f, got, want)
		}
	}
	for i, cc := range r.CueConsensus {
		if !cc.Unanimous || cc.Source != sa.SourceA || len(cc.Candidates) != 1 {
			t.Errorf("cue %d consensus = %+v, want unanimous A", i, cc)
		}
	}
	if rep.Master == nil || !rep.Master.AllCorroborated || rep.Master.Corroborated != 3 {
		t.Fatalf("master audit = %+v", rep.Master)
	}
}

// TestSplitOneFinalCueToTwoProofCues covers the 1:2 split correspondence and
// the tolerance applied to the union coverage.
func TestSplitOneFinalCueToTwoProofCues(t *testing.T) {
	opts := testOptions()
	opts.FrameTolerance = 1
	proofA := mkScript("校样甲",
		mkCue(11, "你好", 0, 12),
		mkCue(12, "世界", 12, 24),
	)
	proofB := mkScript("校样乙", mkCue(21, "完全无关", 0, 24))
	// Boundaries drift by exactly one frame, within tolerance.
	final := mkScript("最终放映稿", mkCue(1, "你好世界", 1, 23))

	rep, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireNoErr(t, err)
	b := rep.Result.Best.Blocks[0]
	if b.Shape != "1:2" || b.Source != sa.SourceA || b.FinalStart != 0 || b.FinalEnd != 1 ||
		b.SourceStart != 0 || b.SourceEnd != 2 {
		t.Fatalf("split block unexpected: %+v", b)
	}
	if rep.Result.OptimalCost != 0 {
		t.Fatalf("cost = %d want 0", rep.Result.OptimalCost)
	}
}

// TestMergeTwoFinalCuesToOneProofCue covers the 2:1 merge correspondence.
func TestMergeTwoFinalCuesToOneProofCue(t *testing.T) {
	opts := testOptions()
	proofA := mkScript("校样甲", mkCue(11, "无关甲", 0, 30))
	proofB := mkScript("校样乙", mkCue(21, "合并台词", 0, 30))
	final := mkScript("最终放映稿",
		mkCue(1, "合并", 0, 15),
		mkCue(2, "台词", 15, 30),
	)
	rep, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireNoErr(t, err)
	b := rep.Result.Best.Blocks[0]
	if b.Shape != "2:1" || b.Source != sa.SourceB ||
		b.FinalStart != 0 || b.FinalEnd != 2 || b.SourceStart != 0 || b.SourceEnd != 1 {
		t.Fatalf("merge block unexpected: %+v", b)
	}
	wantRuns := []sa.FrameRun{{Start: 0, End: 30, Source: sa.SourceB}}
	if !frameRunsEqual(rep.Result.ConsensusRuns, wantRuns) {
		t.Fatalf("ConsensusRuns = %+v want %+v", rep.Result.ConsensusRuns, wantRuns)
	}
}

// TestTimeToleranceBoundary is a table of boundary cases: exactly at the
// tolerance passes; one frame beyond fails; asymmetric drift is judged on
// both boundaries.
func TestTimeToleranceBoundary(t *testing.T) {
	cases := []struct {
		name    string
		tol     int64
		fStart  int64
		fEnd    int64
		wantErr bool
		wantSrc sa.SourceID
	}{
		{name: "exact", tol: 0, fStart: 100, fEnd: 200, wantErr: false, wantSrc: sa.SourceA},
		{name: "drift equal to tolerance passes", tol: 2, fStart: 102, fEnd: 198, wantErr: false, wantSrc: sa.SourceA},
		{name: "start one beyond tolerance fails", tol: 2, fStart: 103, fEnd: 200, wantErr: true},
		{name: "end one beyond tolerance fails", tol: 2, fStart: 100, fEnd: 203, wantErr: true},
		{name: "asymmetric both inside", tol: 3, fStart: 97, fEnd: 203, wantErr: false, wantSrc: sa.SourceA},
		{name: "asymmetric one outside", tol: 3, fStart: 96, fEnd: 202, wantErr: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			opts := testOptions()
			opts.FrameTolerance = tc.tol
			proofA := mkScript("校样甲", mkCue(1, "边界台词", 100, 200))
			proofB := mkScript("校样乙", mkCue(2, "其他", 100, 200))
			final := mkScript("最终放映稿", mkCue(9, "边界台词", tc.fStart, tc.fEnd))
			rep, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
			if tc.wantErr {
				requireErrIs(t, err, sa.ErrNoAlignment)
				return
			}
			requireNoErr(t, err)
			if rep.Result.Best.Blocks[0].Source != tc.wantSrc {
				t.Fatalf("source = %s want %s", rep.Result.Best.Blocks[0].Source, tc.wantSrc)
			}
		})
	}
}

// TestRenumberingDoesNotMatter proves cue numbers never participate: wildly
// different No values across drafts still align.
func TestRenumberingDoesNotMatter(t *testing.T) {
	opts := testOptions()
	proofA := mkScript("校样甲",
		mkCue(9001, "编号无关台词一", 0, 10),
		mkCue(9002, "编号无关台词二", 10, 20),
	)
	proofB := mkScript("校样乙",
		mkCue(-5, "乙稿内容", 0, 20),
	)
	final := mkScript("最终放映稿",
		mkCue(42, "编号无关台词一", 0, 10),
		mkCue(43, "编号无关台词二", 10, 20),
	)
	rep, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireNoErr(t, err)
	if len(rep.Result.Best.Blocks) != 2 {
		t.Fatalf("blocks = %d want 2", len(rep.Result.Best.Blocks))
	}
}

// TestWhitespaceJoinedAcrossCues verifies normalization happens after
// concatenation so whitespace split across cue boundaries is tolerated.
func TestWhitespaceJoinedAcrossCues(t *testing.T) {
	opts := testOptions()
	proofA := mkScript("校样甲",
		mkCue(1, "你好 ", 0, 10),
		mkCue(2, " 世界", 10, 20),
	)
	proofB := mkScript("校样乙", mkCue(3, "无关", 0, 20))
	final := mkScript("最终放映稿", mkCue(1, "你好 世界", 0, 20))
	rep, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireNoErr(t, err)
	if rep.Result.Best.Blocks[0].Shape != "1:2" {
		t.Fatalf("shape = %s want 1:2", rep.Result.Best.Blocks[0].Shape)
	}
}

// TestNoAlignmentReturnsSentinel covers a final line with no admissible
// correspondence in either proof.
func TestNoAlignmentReturnsSentinel(t *testing.T) {
	opts := testOptions()
	proofA := mkScript("校样甲", mkCue(1, "甲稿所有", 0, 10))
	proofB := mkScript("校样乙", mkCue(2, "乙稿所有", 0, 10))
	final := mkScript("最终放映稿", mkCue(1, "最终稿独有的新台词", 0, 10))
	_, err := sa.Review(sa.ReviewRequest{ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireErrIs(t, err, sa.ErrNoAlignment)
}

// TestValidation covers malformed evidence and invalid options.
func TestValidation(t *testing.T) {
	opts := testOptions()
	goodA := mkScript("甲", mkCue(1, "甲", 0, 10))
	goodB := mkScript("乙", mkCue(1, "乙", 0, 10))
	goodF := mkScript("终", mkCue(1, "终", 0, 10))

	if _, err := sa.Review(sa.ReviewRequest{ProofA: goodA, ProofB: goodB, Final: nil, Options: opts}); err == nil {
		t.Error("nil final must error")
	}
	if _, err := sa.Review(sa.ReviewRequest{ProofA: nil, ProofB: goodB, Final: goodF, Options: opts}); err == nil {
		t.Error("nil proofA must error")
	}
	empty := &sa.Script{Name: "空"}
	if _, err := sa.Review(sa.ReviewRequest{ProofA: empty, ProofB: goodB, Final: goodF, Options: opts}); err == nil {
		t.Error("empty proof must error")
	}
	badFrame := mkScript("坏帧", mkCue(1, "坏", 30, 10))
	if _, err := sa.Review(sa.ReviewRequest{ProofA: badFrame, ProofB: goodB, Final: goodF, Options: opts}); err == nil {
		t.Error("end<start must error")
	}
	negFrame := mkScript("负帧", mkCue(1, "负", -1, 10))
	if _, err := sa.Review(sa.ReviewRequest{ProofA: negFrame, ProofB: goodB, Final: goodF, Options: opts}); err == nil {
		t.Error("negative start must error")
	}
	badOpts := testOptions()
	badOpts.SwitchCost = -1
	if _, err := sa.Review(sa.ReviewRequest{ProofA: goodA, ProofB: goodB, Final: goodF, Options: badOpts}); err == nil {
		t.Error("negative switch cost must error")
	}
}

func frameRunsEqual(got, want []sa.FrameRun) bool {
	if len(got) != len(want) {
		return false
	}
	for i := range got {
		if got[i].Start != want[i].Start || got[i].End != want[i].End || got[i].Source != want[i].Source {
			return false
		}
	}
	return true
}
