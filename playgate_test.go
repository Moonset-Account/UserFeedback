package playgate

import (
	"errors"
	"testing"
	"time"
)

const (
	ms   = time.Millisecond
	cut  = 100 * ms
	gen0 = uint64(1) // old key generation
	gen1 = uint64(2) // new key generation
)

func testGate(t *testing.T) *Gate {
	t.Helper()
	// Standard tests start playback at 90ms so 10ms frames line up with the
	// 100ms cut point without an initial watermark gap.
	g, err := NewGate([]TrackID{TrackVoice, TrackSign}, 90*ms)
	if err != nil {
		t.Fatalf("NewGate: %v", err)
	}
	return g
}

// mkFrame builds a 10ms frame starting at start.
func mkFrame(track TrackID, seq uint64, gen uint64, start time.Duration) Frame {
	return Frame{Track: track, Seq: seq, Gen: gen, Start: start, End: start + 10*ms}
}

func plan() SwitchPlan {
	return SwitchPlan{SwitchID: "sw-1", Cut: cut, NewGen: gen1}
}

func commitBoth(t *testing.T, g *Gate) {
	t.Helper()
	for _, track := range []TrackID{TrackVoice, TrackSign} {
		res, err := g.OnCommitment(Commitment{Track: track, Plan: plan()})
		if err != nil {
			t.Fatalf("OnCommitment(%s): %v", track, err)
		}
		if res != ControlApplied {
			t.Fatalf("OnCommitment(%s) = %v, want applied", track, res)
		}
	}
	if got := g.State(); got != StateCommitted {
		t.Fatalf("state after both commitments = %v, want committed", got)
	}
}

func mustPush(t *testing.T, g *Gate, f Frame, want PushVerdict) {
	t.Helper()
	res, err := g.Push(f)
	if err != nil {
		t.Fatalf("Push %+v: unexpected error %v", f, err)
	}
	if res.Verdict != want {
		t.Fatalf("Push %+v verdict = %v (reason %v), want %v", f, res.Verdict, res.Reason, want)
	}
}

func seqs(frames []*Frame) []uint64 {
	out := make([]uint64, 0, len(frames))
	for _, f := range frames {
		out = append(out, f.Seq)
	}
	return out
}

func assertSeqs(t *testing.T, got []*Frame, want []uint64) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("released %d frames %v, want %v", len(got), seqs(got), want)
	}
	for i := range want {
		if got[i].Seq != want[i] {
			t.Fatalf("frame %d = seq %d, want %d (full: %v)", i, got[i].Seq, want[i], seqs(got))
		}
	}
}

// 1. Before any plan exists, frames play normally from the start watermark.
func TestDrainWithoutPlan(t *testing.T) {
	g, err := NewGate([]TrackID{TrackVoice, TrackSign}, 0)
	if err != nil {
		t.Fatalf("NewGate: %v", err)
	}
	mustPush(t, g, mkFrame(TrackVoice, 1, gen0, 0), VerdictQueued)
	mustPush(t, g, mkFrame(TrackVoice, 2, gen0, 10*ms), VerdictQueued)

	got, err := g.Drain(TrackVoice)
	if err != nil {
		t.Fatalf("Drain: %v", err)
	}
	assertSeqs(t, got, []uint64{1, 2})
	wm, _ := g.Watermark(TrackVoice)
	if wm != 20*ms {
		t.Fatalf("watermark = %v, want 20ms", wm)
	}
}

// 2. Pending state: complete pre-cut frames play; frames at/after cut wait.
func TestPendingPlaysOnlyPreCut(t *testing.T) {
	g := testGate(t)
	// Establish the plan with a single commitment but keep the second track open.
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: plan()}); err != nil {
		t.Fatalf("commit: %v", err)
	}
	if g.State() != StatePending {
		t.Fatalf("state = %v, want pending", g.State())
	}

	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)   // [90,100) complete
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, 100*ms), VerdictQueued) // at cut, new gen
	mustPush(t, g, mkFrame(TrackVoice, 11, gen0, 110*ms), VerdictQueued) // post-cut old gen

	got, _ := g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{9})
	wm, _ := g.Watermark(TrackVoice)
	if wm != cut {
		t.Fatalf("watermark = %v, want cut %v", wm, cut)
	}
	// The post-cut frames stay queued: the decision has not arrived.
	if n, _ := g.Queued(TrackVoice); n != 2 {
		t.Fatalf("queued = %d, want 2", n)
	}
}

// 3. A frame whose half-open interval straddles the cut is discarded whole.
func TestSpanningFrameDiscarded(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	span := Frame{Track: TrackVoice, Seq: 99, Gen: gen0, Start: 95 * ms, End: 105 * ms}
	res, err := g.Push(span)
	if err != nil {
		t.Fatalf("Push span: %v", err)
	}
	if res.Verdict != VerdictDropped || res.Reason != DropSpansCut {
		t.Fatalf("span result = %+v, want dropped/spans-cut", res)
	}
	if n, _ := g.Queued(TrackVoice); n != 0 {
		t.Fatalf("queued = %d, want 0", n)
	}
	// A frame ending exactly at the cut does not straddle and is admitted.
	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)
}

// 4. Endpoints: a frame ending exactly at the cut plays; one starting exactly
// at the cut belongs to the new generation.
func TestCutPointEndpoints(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)   // [90,100)
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, 100*ms), VerdictQueued) // [100,110)
	mustPush(t, g, mkFrame(TrackVoice, 11, gen1, 110*ms), VerdictQueued)

	got, _ := g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{9, 10, 11})
	if g.State() != StateLocked {
		t.Fatalf("state = %v, want locked after new-gen frame", g.State())
	}
}

// 5. After both commitments, each track drains independently by media time.
func TestIndependentTrackDrain(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	// Advance both tracks to the cut with their last old-generation frame.
	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g, mkFrame(TrackSign, 9, gen0, 90*ms), VerdictQueued)
	// Voice gets one new-gen frame; sign gets two.
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)
	mustPush(t, g, mkFrame(TrackSign, 10, gen1, cut), VerdictQueued)
	mustPush(t, g, mkFrame(TrackSign, 11, gen1, cut+10*ms), VerdictQueued)

	voice, _ := g.Drain(TrackVoice)
	assertSeqs(t, voice, []uint64{9, 10})
	sign, _ := g.Drain(TrackSign)
	assertSeqs(t, sign, []uint64{9, 10, 11})

	wmV, _ := g.Watermark(TrackVoice)
	wmS, _ := g.Watermark(TrackSign)
	if wmV != 110*ms || wmS != 120*ms {
		t.Fatalf("watermarks voice=%v sign=%v", wmV, wmS)
	}
}

// 6. Old-generation frames at/after the cut are refused once committed; they
// can never reappear via retransmission.
func TestOldGenAfterCutRefusedAndNoReappearance(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	old := mkFrame(TrackVoice, 50, gen0, cut)
	res, err := g.Push(old)
	if err != nil {
		t.Fatalf("Push old: %v", err)
	}
	if res.Verdict != VerdictDropped || res.Reason != DropWrongGeneration {
		t.Fatalf("old post-cut result = %+v, want dropped/wrong-generation", res)
	}
	// Retransmission of the same frame is refused again, not resurrected.
	res2, _ := g.Push(old)
	if res2.Verdict != VerdictDropped {
		t.Fatalf("retransmitted old frame verdict = %v, want dropped", res2.Verdict)
	}
	got, _ := g.Drain(TrackVoice)
	if len(got) != 0 {
		t.Fatalf("old frame reappeared: %v", seqs(got))
	}
}

// 7. New-generation frames before the cut are refused, even while pending.
func TestNewGenBeforeCutRefused(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	// [90,100) is entirely before the cut but already carries the new gen.
	res, err := g.Push(mkFrame(TrackVoice, 9, gen1, 90*ms))
	if err != nil {
		t.Fatalf("Push: %v", err)
	}
	if res.Verdict != VerdictDropped || res.Reason != DropWrongGeneration {
		t.Fatalf("early new-gen result = %+v", res)
	}
}

// 7b. The pre-cut new-gen invariant also holds before commitments complete.
func TestNewGenBeforeCutRefusedWhilePending(t *testing.T) {
	g := testGate(t)
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: plan()}); err != nil {
		t.Fatalf("commit: %v", err)
	}
	if g.State() != StatePending {
		t.Fatalf("state = %v, want pending", g.State())
	}
	res, err := g.Push(mkFrame(TrackSign, 9, gen1, 90*ms))
	if err != nil {
		t.Fatalf("Push: %v", err)
	}
	if res.Verdict != VerdictDropped || res.Reason != DropWrongGeneration {
		t.Fatalf("pending early new-gen result = %+v", res)
	}
	if n, _ := g.Queued(TrackSign); n != 0 {
		t.Fatalf("queued = %d, want 0", n)
	}
}

// 8. Cancel before any new-gen frame plays: post-cut old-gen frames play,
// queued new-gen frames are purged.
func TestCancelBeforePlayback(t *testing.T) {
	g := testGate(t)
	// Establish the plan through one track while still pending, so post-cut
	// frames of either generation are retained awaiting the decision.
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: plan()}); err != nil {
		t.Fatalf("commit: %v", err)
	}

	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)
	mustPush(t, g, mkFrame(TrackVoice, 11, gen0, cut+10*ms), VerdictQueued)

	// Completing the commitment set must not by itself release anything.
	if _, err := g.OnCommitment(Commitment{Track: TrackSign, Plan: plan()}); err != nil {
		t.Fatalf("commit: %v", err)
	}
	res, err := g.OnCancel(Cancel{SwitchID: "sw-1"})
	if err != nil || res != ControlApplied {
		t.Fatalf("OnCancel = (%v, %v), want applied", res, err)
	}
	if g.State() != StateCanceled {
		t.Fatalf("state = %v, want canceled", g.State())
	}
	// New-gen post-cut frame was purged; remaining queue = seq 9 and 11.
	if n, _ := g.Queued(TrackVoice); n != 2 {
		t.Fatalf("queued after cancel = %d, want 2", n)
	}
	// A new-gen frame arriving after cancel is refused.
	mustPush(t, g, mkFrame(TrackVoice, 12, gen1, cut+20*ms), VerdictDropped)

	got, _ := g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{9})
	// Watermark is now at the cut; fill the contiguous slot so the retained
	// old-generation post-cut frame can play through.
	mustPush(t, g, mkFrame(TrackVoice, 12, gen0, cut), VerdictQueued)
	got, _ = g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{12, 11})
}

// 9. Cancel while pending: frames held for the decision now flow as old gen.
func TestCancelWhilePendingReleasesHeldFrames(t *testing.T) {
	g := testGate(t)
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: plan()}); err != nil {
		t.Fatalf("commit: %v", err)
	}
	// Pending: pre-cut frame flows, post-cut old-gen frame is retained.
	mustPush(t, g, mkFrame(TrackSign, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g, mkFrame(TrackSign, 10, gen0, cut), VerdictQueued)
	if _, err := g.OnCancel(Cancel{SwitchID: "sw-1"}); err != nil {
		t.Fatalf("cancel: %v", err)
	}
	if g.State() != StateCanceled {
		t.Fatalf("state = %v, want canceled", g.State())
	}
	got, _ := g.Drain(TrackSign)
	assertSeqs(t, got, []uint64{9, 10})
}

// 10. Core irreversible rule: one track goes audible, a late cancel must not
// affect the other track, which still follows the original commitment.
func TestCancelAfterOneTrackPlayedIgnored(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	// Voice plays the first new-generation frame -> gate locks.
	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)
	if _, err := g.Drain(TrackVoice); err != nil {
		t.Fatalf("drain voice: %v", err)
	}
	if g.State() != StateLocked {
		t.Fatalf("state = %v, want locked", g.State())
	}

	res, err := g.OnCancel(Cancel{SwitchID: "sw-1"})
	if err != nil || res != ControlRedundant {
		t.Fatalf("late OnCancel = (%v, %v), want redundant/nil", res, err)
	}
	if g.State() != StateLocked {
		t.Fatalf("state changed to %v after late cancel", g.State())
	}

	// The other track still rotates: new gen plays, old gen is refused.
	mustPush(t, g, mkFrame(TrackSign, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g, mkFrame(TrackSign, 10, gen1, cut), VerdictQueued)
	mustPush(t, g, mkFrame(TrackSign, 11, gen0, cut+10*ms), VerdictDropped)
	got, _ := g.Drain(TrackSign)
	assertSeqs(t, got, []uint64{9, 10})
}

// 11. Retransmitted control messages are idempotent and never resurrect frames.
func TestRetransmittedControlMessages(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	// Retransmitted commitment.
	res, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: plan()})
	if err != nil || res != ControlRedundant {
		t.Fatalf("retransmitted commit = (%v, %v)", res, err)
	}

	// Cancel, then retransmit cancel and a commitment of the dead rotation.
	if _, err := g.OnCancel(Cancel{SwitchID: "sw-1"}); err != nil {
		t.Fatalf("cancel: %v", err)
	}
	if res, err := g.OnCancel(Cancel{SwitchID: "sw-1"}); err != nil || res != ControlRedundant {
		t.Fatalf("retransmitted cancel = (%v, %v)", res, err)
	}
	if res, err := g.OnCommitment(Commitment{Track: TrackSign, Plan: plan()}); err != nil || res != ControlRedundant {
		t.Fatalf("commit after cancel = (%v, %v)", res, err)
	}
	if g.State() != StateCanceled {
		t.Fatalf("state = %v, want canceled", g.State())
	}

	// Late commitment arriving after lock is also harmless.
	g2 := testGate(t)
	commitBoth(t, g2)
	mustPush(t, g2, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)
	_, _ = g2.Drain(TrackVoice) // locks g2
	if res, err := g2.OnCommitment(Commitment{Track: TrackVoice, Plan: plan()}); err != nil || res != ControlRedundant {
		t.Fatalf("commit after lock = (%v, %v)", res, err)
	}
}

// 12. A watermark gap blocks release until the missing frame arrives; then the
// backlog drains in order.
func TestGapAndOutOfOrderDelivery(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	// Pre-cut frame moves the watermark to the cut once drained.
	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)
	if _, err := g.Drain(TrackVoice); err != nil {
		t.Fatal(err)
	}
	// Deliver the second new-gen frame first: a gap at the cut blocks release.
	mustPush(t, g, mkFrame(TrackVoice, 11, gen1, cut+10*ms), VerdictQueued)
	got, _ := g.Drain(TrackVoice)
	if len(got) != 0 {
		t.Fatalf("released across gap: %v", seqs(got))
	}
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)
	got, _ = g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{10, 11})
}

// 13. Duplicate and stale frames are refused and cannot replay old media.
func TestDuplicateAndStale(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	f := mkFrame(TrackVoice, 9, gen0, 90*ms)
	mustPush(t, g, f, VerdictQueued)
	mustPush(t, g, f, VerdictDropped) // identical interval -> duplicate
	got, _ := g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{9})

	// Watermark moved to 100ms; a late frame starting earlier is stale.
	late := mkFrame(TrackVoice, 1, gen0, 0)
	res, err := g.Push(late)
	if err != nil {
		t.Fatalf("Push late: %v", err)
	}
	if res.Verdict != VerdictDropped || res.Reason != DropStale {
		t.Fatalf("late frame = %+v, want stale", res)
	}
}

// 14. SetWatermark advances externally, purges stale queued frames, and rejects
// backward movement.
func TestSetWatermark(t *testing.T) {
	g := testGate(t)
	commitBoth(t, g)

	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)
	mustPush(t, g, mkFrame(TrackVoice, 11, gen1, cut+10*ms), VerdictQueued)

	if err := g.SetWatermark(TrackVoice, cut+10*ms); err != nil {
		t.Fatalf("SetWatermark: %v", err)
	}
	if n, _ := g.Queued(TrackVoice); n != 1 {
		t.Fatalf("queued = %d, want 1 after purge", n)
	}
	if err := g.SetWatermark(TrackVoice, cut); !errors.Is(err, ErrWatermarkBackwards) {
		t.Fatalf("backward SetWatermark err = %v, want ErrWatermarkBackwards", err)
	}
	got, _ := g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{11})
}

// 15. Malformed control input produces explicit errors and leaves state intact.
func TestControlValidation(t *testing.T) {
	g := testGate(t)

	if _, err := g.OnCommitment(Commitment{Track: TrackID("other"), Plan: plan()}); !errors.Is(err, ErrUnknownTrack) {
		t.Fatalf("unknown track err = %v", err)
	}
	badGen := plan()
	badGen.NewGen = 0
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: badGen}); !errors.Is(err, ErrBadGeneration) {
		t.Fatalf("bad gen err = %v", err)
	}
	badCut := plan()
	badCut.Cut = 0
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: badCut}); !errors.Is(err, ErrBadCut) {
		t.Fatalf("bad cut err = %v", err)
	}
	// Cancel without an established plan / wrong switch id.
	if _, err := g.OnCancel(Cancel{SwitchID: "sw-1"}); !errors.Is(err, ErrUnknownSwitch) {
		t.Fatalf("cancel without plan err = %v", err)
	}
	commitBoth(t, g)
	if _, err := g.OnCancel(Cancel{SwitchID: "other"}); !errors.Is(err, ErrUnknownSwitch) {
		t.Fatalf("wrong switch cancel err = %v", err)
	}
	// Conflicting plan.
	conflict := plan()
	conflict.Cut = 200 * ms
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: conflict}); !errors.Is(err, ErrConflict) {
		t.Fatalf("conflict err = %v", err)
	}
	// Invalid frame interval.
	if _, err := g.Push(Frame{Track: TrackVoice, Gen: gen0, Start: 10 * ms, End: 10 * ms}); !errors.Is(err, ErrBadInterval) {
		t.Fatalf("bad interval err = %v", err)
	}
	if g.State() != StateCommitted {
		t.Fatalf("state = %v, want committed (validation must not mutate)", g.State())
	}
}

// 16. End-to-end interleaving of the two tracks with cancel window timing.
func TestEndToEndInterleaving(t *testing.T) {
	g := testGate(t)

	// Pre-cut media flows while only one commitment exists.
	if _, err := g.OnCommitment(Commitment{Track: TrackVoice, Plan: plan()}); err != nil {
		t.Fatal(err)
	}
	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g, mkFrame(TrackSign, 9, gen0, 90*ms), VerdictQueued)
	// A frame straddling the cut is refused on arrival even while pending.
	mustPush(t, g, Frame{Track: TrackVoice, Seq: 99, Gen: gen0, Start: 95 * ms, End: 105 * ms}, VerdictDropped)
	all, err := g.DrainAll()
	if err != nil {
		t.Fatal(err)
	}
	assertSeqs(t, all[TrackVoice], []uint64{9})
	assertSeqs(t, all[TrackSign], []uint64{9})

	// Both tracks now commit.
	if _, err := g.OnCommitment(Commitment{Track: TrackSign, Plan: plan()}); err != nil {
		t.Fatal(err)
	}
	if g.State() != StateCommitted {
		t.Fatalf("state = %v", g.State())
	}

	// Sign gets its new-gen frame first and locks the rotation (its pre-cut
	// frame was already released by the DrainAll above).
	mustPush(t, g, mkFrame(TrackSign, 10, gen1, cut), VerdictQueued)
	sign, _ := g.Drain(TrackSign)
	assertSeqs(t, sign, []uint64{10})
	if g.State() != StateLocked {
		t.Fatalf("state = %v, want locked", g.State())
	}

	// Cancel is now dead; voice still rotates.
	if res, err := g.OnCancel(Cancel{SwitchID: "sw-1"}); err != nil || res != ControlRedundant {
		t.Fatalf("cancel after lock = (%v, %v)", res, err)
	}
	mustPush(t, g, mkFrame(TrackVoice, 10, gen0, cut), VerdictDropped) // old gen refused
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)
	voice, _ := g.Drain(TrackVoice)
	assertSeqs(t, voice, []uint64{10})

	stats := g.Stats()
	if stats.State != StateLocked {
		t.Fatalf("stats state = %v", stats.State)
	}
	if stats.Tracks[TrackVoice].Played != 2 || stats.Tracks[TrackSign].Played != 2 {
		t.Fatalf("played counts = %+v", stats.Tracks)
	}
	if stats.Tracks[TrackVoice].Dropped[DropSpansCut] != 1 {
		t.Fatalf("span drop count = %d, want 1", stats.Tracks[TrackVoice].Dropped[DropSpansCut])
	}
	if stats.Tracks[TrackVoice].Dropped[DropWrongGeneration] != 1 {
		t.Fatalf("wrong-gen drop count = %d, want 1", stats.Tracks[TrackVoice].Dropped[DropWrongGeneration])
	}
}
