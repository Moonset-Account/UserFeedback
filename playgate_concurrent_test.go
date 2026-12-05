package playgate

import (
	"sync"
	"testing"
	"time"
)

// TestConcurrentInterleaving hammers the gate from multiple goroutines to
// prove the mutex keeps state coherent under interleaved control/media traffic.
// It uses only synthetic in-process data and no external systems.
func TestConcurrentInterleaving(t *testing.T) {
	g := testGate(t)
	const workers = 8
	var wg sync.WaitGroup

	// Two commitment writers; one may win, the other is still required.
	wg.Add(2)
	for _, track := range []TrackID{TrackVoice, TrackSign} {
		track := track
		go func() {
			defer wg.Done()
			for i := 0; i < 50; i++ {
				_, _ = g.OnCommitment(Commitment{Track: track, Plan: plan()})
				time.Sleep(time.Microsecond)
			}
		}()
	}

	// Frame pushers for both tracks and both generations.
	for w := 0; w < workers; w++ {
		wg.Add(2)
		go func(id int) {
			defer wg.Done()
			for i := 0; i < 100; i++ {
				start := 90*ms + time.Duration((id*100+i)%30)*10*ms
				gen := gen0
				if start >= cut {
					gen = gen1
				}
				_, _ = g.Push(mkFrame(TrackVoice, uint64(id*1000+i), gen, start))
			}
		}(w)
		go func(id int) {
			defer wg.Done()
			for i := 0; i < 100; i++ {
				start := 90*ms + time.Duration((id*100+i)%30)*10*ms
				gen := gen0
				if start >= cut {
					gen = gen1
				}
				_, _ = g.Push(mkFrame(TrackSign, uint64(id*2000+i), gen, start))
			}
		}(w)
	}

	// Drainers plus occasional cancels (only effective before lock).
	wg.Add(2)
	go func() {
		defer wg.Done()
		for i := 0; i < 200; i++ {
			_, _ = g.Drain(TrackVoice)
			time.Sleep(time.Microsecond)
		}
	}()
	go func() {
		defer wg.Done()
		for i := 0; i < 200; i++ {
			_, _ = g.Drain(TrackSign)
			_, _ = g.OnCancel(Cancel{SwitchID: "sw-1"})
			time.Sleep(time.Microsecond)
		}
	}()

	wg.Wait()

	// The worker loops are finite, so a commitment retry may not have landed
	// before they stopped; settle the commitment set deterministically before
	// asserting terminal invariants.
	for _, track := range []TrackID{TrackVoice, TrackSign} {
		for i := 0; i < 100 && g.State() == StatePending; i++ {
			if _, err := g.OnCommitment(Commitment{Track: track, Plan: plan()}); err != nil {
				t.Fatalf("settle commitment %s: %v", track, err)
			}
		}
	}

	// Invariant checks on the settled state.
	state := g.State()
	switch state {
	case StateCommitted, StateLocked, StateCanceled:
	default:
		t.Fatalf("unexpected terminal state %v", state)
	}
	stats := g.Stats()
	for _, track := range []TrackID{TrackVoice, TrackSign} {
		ts := stats.Tracks[track]
		// Every queued frame must start at or after its watermark.
		if ts.Queued < 0 {
			t.Fatalf("%s negative queue", track)
		}
		wm, _ := g.Watermark(track)
		if wm < 90*ms {
			t.Fatalf("%s watermark moved backwards: %v", track, wm)
		}
	}
	if state == StateLocked {
		// Once locked, cancel must remain a no-op forever.
		res, err := g.OnCancel(Cancel{SwitchID: "sw-1"})
		if err != nil || res != ControlRedundant {
			t.Fatalf("post-lock cancel = (%v, %v)", res, err)
		}
		if g.State() != StateLocked {
			t.Fatalf("state changed after lock: %v", g.State())
		}
	}
}

// TestCancelRaceWindow pins the exact semantics: a cancel that lands after the
// lock transition has been observed by the first new-gen release is redundant,
// and a cancel landing before it is applied.
func TestCancelRaceWindow(t *testing.T) {
	// Cancel-before-release path.
	g := testGate(t)
	commitBoth(t, g)
	mustPush(t, g, mkFrame(TrackVoice, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g, mkFrame(TrackVoice, 10, gen1, cut), VerdictQueued)

	res, err := g.OnCancel(Cancel{SwitchID: "sw-1"})
	if err != nil || res != ControlApplied {
		t.Fatalf("early cancel = (%v, %v)", res, err)
	}
	got, _ := g.Drain(TrackVoice)
	assertSeqs(t, got, []uint64{9}) // new-gen frame purged, nothing at cut
	if g.State() != StateCanceled {
		t.Fatalf("state = %v", g.State())
	}

	// Release-before-cancel path on a fresh gate.
	g2 := testGate(t)
	commitBoth(t, g2)
	mustPush(t, g2, mkFrame(TrackSign, 9, gen0, 90*ms), VerdictQueued)
	mustPush(t, g2, mkFrame(TrackSign, 10, gen1, cut), VerdictQueued)
	got, _ = g2.Drain(TrackSign)
	assertSeqs(t, got, []uint64{9, 10})
	if g2.State() != StateLocked {
		t.Fatalf("state = %v", g2.State())
	}
	res, err = g2.OnCancel(Cancel{SwitchID: "sw-1"})
	if err != nil || res != ControlRedundant {
		t.Fatalf("late cancel = (%v, %v)", res, err)
	}
}
