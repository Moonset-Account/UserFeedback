package subtitleaudit_test

import (
	"strings"
	"testing"

	sa "subtitleaudit"
)

// TestValidationAdditionalBranches exercises the remaining required-input
// and malformed-script guards.
func TestValidationAdditionalBranches(t *testing.T) {
	opts := testOptions()
	goodA := mkScript("甲", mkCue(1, "甲台词", 0, 10))
	goodB := mkScript("乙", mkCue(1, "乙台词", 0, 10))
	goodF := mkScript("终", mkCue(1, "终台词", 0, 10))

	if _, err := sa.Review(sa.ReviewRequest{ProofA: goodA, ProofB: nil, Final: goodF, Options: opts}); err == nil {
		t.Error("nil proofB must error")
	}
	badFinal := mkScript("坏终", mkCue(1, "坏", 20, 10))
	if _, err := sa.Review(sa.ReviewRequest{ProofA: goodA, ProofB: goodB, Final: badFinal, Options: opts}); err == nil {
		t.Error("invalid final must error")
	}
	badProofB := mkScript("坏乙", mkCue(1, "坏", 20, 10))
	if _, err := sa.Review(sa.ReviewRequest{ProofA: goodA, ProofB: badProofB, Final: goodF, Options: opts}); err == nil {
		t.Error("invalid proofB must error")
	}
	badMaster := mkScript("坏总", mkCue(1, "坏", 20, 10))
	if _, err := sa.Review(sa.ReviewRequest{Master: badMaster, ProofA: goodA, ProofB: goodB, Final: goodF, Options: opts}); err == nil {
		t.Error("invalid master must error")
	}

	var nilTrack *sa.FrameTrack
	if got := nilTrack.At(0); got != sa.FrameEmpty {
		t.Errorf("nil FrameTrack.At = %d, want FrameEmpty", got)
	}
}

// TestTrackSizeGuard verifies that an oversized frame timeline omits the
// expanded track but keeps interval/cue consensus available.
func TestTrackSizeGuard(t *testing.T) {
	opts := testOptions()
	opts.MaxTrackFrames = 4 // timeline spans 72 frames in the bundle below
	a := mkScript("甲", mkCue(1, "一", 0, 24), mkCue(2, "二", 24, 48), mkCue(3, "三", 48, 72))
	b := mkScript("乙", mkCue(1, "乙", 0, 72))
	f := mkScript("终", mkCue(1, "一", 0, 24), mkCue(2, "二", 24, 48), mkCue(3, "三", 48, 72))
	rep, err := sa.Review(sa.ReviewRequest{ProofA: a, ProofB: b, Final: f, Options: opts})
	requireNoErr(t, err)
	r := rep.Result
	if r.Track != nil {
		t.Fatal("Track should be nil when timeline exceeds MaxTrackFrames")
	}
	if !r.TrackSkipped {
		t.Error("TrackSkipped should be true")
	}
	if len(r.ConsensusRuns) != 1 || r.ConsensusRuns[0].Source != sa.SourceA {
		t.Fatalf("interval consensus must still be available: %+v", r.ConsensusRuns)
	}
}

// TestMasterCorroboratesSplitRun verifies the master audit can match a
// Best 1:2 block against two adjacent master cues.
func TestMasterCorroboratesSplitRun(t *testing.T) {
	opts := testOptions()
	proofA := mkScript("校样甲", mkCue(11, "你好", 0, 12), mkCue(12, "世界", 12, 24))
	proofB := mkScript("校样乙", mkCue(21, "无关", 0, 24))
	final := mkScript("最终放映稿", mkCue(1, "你好世界", 0, 24))
	master := mkScript("总稿", mkCue(1, "你好", 0, 12), mkCue(2, "世界", 12, 24))
	rep, err := sa.Review(sa.ReviewRequest{Master: master, ProofA: proofA, ProofB: proofB, Final: final, Options: opts})
	requireNoErr(t, err)
	audit := rep.Master
	if audit == nil || !audit.AllCorroborated || audit.Corroborated != 1 {
		t.Fatalf("master audit = %+v", audit)
	}
	check := audit.Checks[0]
	if !check.Corroborated || check.Shape != "1:2" || check.MasterStart != 0 || check.MasterEnd != 2 {
		t.Fatalf("split master check unexpected: %+v", check)
	}
}

// TestSourceSkipRequiredAndPriced covers source-side gap handling: without
// skips the leading extra proof cue makes alignment impossible; with skips
// enabled the skip is taken and its fixed cost enters the optimum.
func TestSourceSkipRequiredAndPriced(t *testing.T) {
	a := mkScript("校样甲",
		mkCue(1, "前言铺垫", 0, 5),
		mkCue(2, "目标台词", 5, 20),
	)
	b := mkScript("校样乙", mkCue(9, "完全不同的乙稿", 0, 20))
	f := mkScript("最终放映稿", mkCue(1, "目标台词", 5, 20))

	strict := testOptions()
	_, err := sa.Review(sa.ReviewRequest{ProofA: a, ProofB: b, Final: f, Options: strict})
	requireErrIs(t, err, sa.ErrNoAlignment)

	skipOpts := testOptions()
	skipOpts.AllowSourceSkips = true
	skipOpts.SourceSkipCost = 7
	rep, err := sa.Review(sa.ReviewRequest{ProofA: a, ProofB: b, Final: f, Options: skipOpts})
	requireNoErr(t, err)
	r := rep.Result
	if r.OptimalCost != 7 {
		t.Fatalf("OptimalCost = %d, want 7 (one priced skip)", r.OptimalCost)
	}
	best := r.Best
	if len(best.Skips) != 1 || best.Skips[0].Source != sa.SourceA || best.Skips[0].Index != 0 || best.Skips[0].Cost != 7 {
		t.Fatalf("skip event unexpected: %+v", best.Skips)
	}
	if len(best.Blocks) != 1 || best.Blocks[0].Source != sa.SourceA || best.Blocks[0].Shape != "1:1" {
		t.Fatalf("block unexpected: %+v", best.Blocks)
	}
}

// TestCustomNormalizer is a smoke test that a caller-supplied normalizer is
// honored (here: identity, which makes whitespace-sensitive text fail).
func TestCustomNormalizer(t *testing.T) {
	opts := testOptions()
	opts.NormalizeText = func(s string) string { return s }
	a := mkScript("甲", mkCue(1, "你好世界", 0, 10))
	b := mkScript("乙", mkCue(2, "乙", 0, 10))
	f := mkScript("终", mkCue(1, "你好 世界", 0, 10)) // extra space: identity normalizer rejects
	_, err := sa.Review(sa.ReviewRequest{ProofA: a, ProofB: b, Final: f, Options: opts})
	requireErrIs(t, err, sa.ErrNoAlignment)

	// A caller normalizer that strips every ASCII space makes the same pair
	// correspond, proving the hook is honored.
	stripSpaces := func(s string) string { return strings.ReplaceAll(s, " ", "") }
	opts.NormalizeText = stripSpaces
	rep, err := sa.Review(sa.ReviewRequest{ProofA: a, ProofB: b, Final: f, Options: opts})
	requireNoErr(t, err)
	if rep.Result.Best.Blocks[0].Source != sa.SourceA {
		t.Fatalf("whitespace-stripping normalizer should match")
	}
}
