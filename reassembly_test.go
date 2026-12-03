package reassembly

import (
	"bytes"
	"fmt"
	"math/rand"
	"sync"
	"testing"
)

func mustNew(t *testing.T, capacity int) *Receiver {
	t.Helper()
	r, err := New(capacity)
	if err != nil {
		t.Fatalf("New(%d): %v", capacity, err)
	}
	return r
}

func push(t *testing.T, r *Receiver, f Fragment) Result {
	t.Helper()
	return r.Push(f)
}

func reasons(res Result) []DiscardReason {
	out := make([]DiscardReason, len(res.Discarded))
	for i, d := range res.Discarded {
		out[i] = d.Reason
	}
	return out
}

func TestNewRejectsNonPositiveCapacity(t *testing.T) {
	for _, c := range []int{0, -1, -100} {
		if _, err := New(c); err != ErrInvalidCapacity {
			t.Fatalf("New(%d) error = %v, want ErrInvalidCapacity", c, err)
		}
	}
}

func TestOutOfOrderCompletion(t *testing.T) {
	r := mustNew(t, 64)
	want := []byte("0123456789abcdef")

	res := push(t, r, Fragment{Channel: 7, Frame: 3, Offset: 8, Data: want[8:14]})
	if len(res.Completed) != 0 {
		t.Fatalf("premature completion: %+v", res)
	}
	res = push(t, r, Fragment{Channel: 7, Frame: 3, Offset: 14, Data: want[14:], Final: true})
	if len(res.Completed) != 0 {
		t.Fatalf("premature completion: %+v", res)
	}
	res = push(t, r, Fragment{Channel: 7, Frame: 3, Offset: 0, Data: want[:8]})
	if len(res.Completed) != 1 {
		t.Fatalf("Completed = %+v, want 1", res.Completed)
	}
	got := res.Completed[0]
	if got.Channel != 7 || got.Frame != 3 || got.Total != uint64(len(want)) {
		t.Fatalf("completed identity/total = %+v", got)
	}
	if !bytes.Equal(got.Data, want) {
		t.Fatalf("completed data = %q, want %q", got.Data, want)
	}
	if r.Usage() != 0 || r.IncompleteFrames() != 0 {
		t.Fatalf("usage/frames after completion = %d/%d, want 0/0", r.Usage(), r.IncompleteFrames())
	}
}

func TestOverlappingBytesStoredOnce(t *testing.T) {
	r := mustNew(t, 8)
	want := []byte("abcdefgh")

	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: want[0:5]})
	if r.Usage() != 5 || len(res.Reclaimed) != 0 {
		t.Fatalf("usage = %d, want 5", r.Usage())
	}
	// Overlaps bytes 2..4, adds 5..7.
	res = push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 2, Data: want[2:8], Final: true})
	if len(res.Completed) != 1 {
		t.Fatalf("Completed = %+v", res.Completed)
	}
	if r.Usage() != 0 {
		t.Fatalf("usage = %d, want 0", r.Usage())
	}
	if !bytes.Equal(res.Completed[0].Data, want) {
		t.Fatalf("data = %q", res.Completed[0].Data)
	}
	// A frame that receives many overlapping duplicates must stay at 8 bytes
	// of pinned storage, not grow with the fragment stream.
	r2 := mustNew(t, 8)
	for i := 0; i < 50; i++ {
		res := push(t, r2, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: want[0:4]})
		if len(res.Discarded) != 0 {
			t.Fatalf("duplicates caused %v", reasons(res))
		}
		if r2.Usage() != 4 {
			t.Fatalf("iteration %d: usage = %d, want 4", i, r2.Usage())
		}
	}
}

func TestContradictoryOverlapDiscardsOnlyThatFrame(t *testing.T) {
	r := mustNew(t, 16)
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("AAAA")})
	if len(res.Discarded) != 0 {
		t.Fatalf("unexpected %v", reasons(res))
	}
	res = push(t, r, Fragment{Channel: 1, Frame: 2, Offset: 0, Data: []byte("good")})
	if len(res.Discarded) != 0 {
		t.Fatalf("unexpected %v", reasons(res))
	}
	// Bytes 1..2 of frame 1 already hold 'A'; sending 'B' there is a
	// contradiction.
	res = push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 1, Data: []byte("BBBB")})
	if len(res.Discarded) != 1 {
		t.Fatalf("Discarded = %+v, want one", res.Discarded)
	}
	d := res.Discarded[0]
	if d.Channel != 1 || d.Frame != 1 || d.Reason != DiscardContradictoryOverlap || d.BytesFreed != 4 {
		t.Fatalf("discard = %+v", d)
	}
	if r.ChannelUsage(1) != 4 || r.IncompleteFrames() != 1 {
		t.Fatalf("channel usage/frames = %d/%d, want 4/1 (frame 2 intact)",
			r.ChannelUsage(1), r.IncompleteFrames())
	}
	// Frame 2 still completes normally.
	res = push(t, r, Fragment{Channel: 1, Frame: 2, Offset: 4, Data: []byte("done"), Final: true})
	if len(res.Completed) != 1 || !bytes.Equal(res.Completed[0].Data, []byte("gooddone")) {
		t.Fatalf("frame 2 completion = %+v", res.Completed)
	}
}

func TestTotalValidatesEarlierFragments(t *testing.T) {
	t.Run("earlier fragment beyond total", func(t *testing.T) {
		r := mustNew(t, 16)
		push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("01234567")})
		res := push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("0123"), Final: true})
		if len(res.Discarded) != 1 || res.Discarded[0].Reason != DiscardEarlierOutOfBounds {
			t.Fatalf("Discarded = %+v", res.Discarded)
		}
		if res.Discarded[0].BytesFreed != 8 {
			t.Fatalf("BytesFreed = %d, want 8", res.Discarded[0].BytesFreed)
		}
		if r.Usage() != 0 {
			t.Fatalf("usage = %d, want 0", r.Usage())
		}
	})

	t.Run("earlier fragment inside newly declared total", func(t *testing.T) {
		r := mustNew(t, 16)
		want := []byte("abcdefgh")
		push(t, r, Fragment{Channel: 2, Frame: 2, Offset: 4, Data: want[4:6]})
		push(t, r, Fragment{Channel: 2, Frame: 2, Offset: 6, Data: want[6:], Final: true})
		res := push(t, r, Fragment{Channel: 2, Frame: 2, Offset: 0, Data: want[0:4]})
		if len(res.Discarded) != 0 {
			t.Fatalf("Discarded = %+v", res.Discarded)
		}
		if len(res.Completed) != 1 || !bytes.Equal(res.Completed[0].Data, want) {
			t.Fatalf("Completed = %+v", res.Completed)
		}
	})
}

func TestFragmentOutsideKnownTotalDiscarded(t *testing.T) {
	r := mustNew(t, 16)
	// Declare a total of 6 using an empty Final.
	res := push(t, r, Fragment{Channel: 9, Frame: 4, Offset: 6, Final: true})
	if len(res.Discarded) != 0 {
		t.Fatalf("unexpected %v", reasons(res))
	}
	res = push(t, r, Fragment{Channel: 9, Frame: 4, Offset: 7, Data: []byte("x")})
	if len(res.Discarded) != 1 || res.Discarded[0].Reason != DiscardOutOfBounds {
		t.Fatalf("Discarded = %+v", res.Discarded)
	}
	if r.IncompleteFrames() != 0 {
		t.Fatalf("frames = %d, want 0", r.IncompleteFrames())
	}
}

func TestTotalConflictDiscards(t *testing.T) {
	r := mustNew(t, 16)
	push(t, r, Fragment{Channel: 3, Frame: 5, Offset: 0, Data: []byte("ab")})
	res := push(t, r, Fragment{Channel: 3, Frame: 5, Offset: 4, Data: []byte("cd"), Final: true})
	if len(res.Discarded) != 0 {
		t.Fatalf("unexpected %v", reasons(res))
	}
	if got := r.Usage(); got != 4 {
		t.Fatalf("usage = %d, want 4", got)
	}
	res = push(t, r, Fragment{Channel: 3, Frame: 5, Offset: 0, Data: []byte("ab"), Final: true})
	if len(res.Discarded) != 1 || res.Discarded[0].Reason != DiscardTotalConflict {
		t.Fatalf("Discarded = %+v", res.Discarded)
	}
}

func TestTotalExceedingCapacityDiscarded(t *testing.T) {
	r := mustNew(t, 8)
	push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("1234")})
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 4, Data: []byte("567890"), Final: true})
	if len(res.Discarded) != 1 || res.Discarded[0].Reason != DiscardTotalExceedsCapacity {
		t.Fatalf("Discarded = %+v", res.Discarded)
	}
	if res.Discarded[0].BytesFreed != 4 {
		t.Fatalf("BytesFreed = %d, want 4", res.Discarded[0].BytesFreed)
	}
	if r.Usage() != 0 {
		t.Fatalf("usage = %d", r.Usage())
	}
}

func TestSingleFrameCannotLeakOthersBudget(t *testing.T) {
	r := mustNew(t, 4)
	push(t, r, Fragment{Channel: 1, Frame: 10, Offset: 0, Data: []byte("abc")})
	keep := push(t, r, Fragment{Channel: 2, Frame: 20, Offset: 0, Data: []byte("z")})
	if len(keep.Discarded) != 0 {
		t.Fatalf("unexpected %v", reasons(keep))
	}
	if r.Usage() != 4 {
		t.Fatalf("usage = %d, want 4", r.Usage())
	}
	res := push(t, r, Fragment{Channel: 1, Frame: 10, Offset: 3, Data: []byte("de")})
	if len(res.Discarded) != 1 || res.Discarded[0].Reason != DiscardCannotFit {
		t.Fatalf("Discarded = %+v", res.Discarded)
	}
	if len(res.Reclaimed) != 0 {
		t.Fatalf("Reclaimed = %+v, want none; the oversized frame must not evict others", res.Reclaimed)
	}
	if r.IncompleteFrames() != 1 || r.ChannelUsage(2) != 1 {
		t.Fatalf("frames/usage = %d/%d, want 1/1", r.IncompleteFrames(), r.ChannelUsage(2))
	}
}

func TestReclaimLargestChannelOldestFrame(t *testing.T) {
	// Capacity 8. Channel 1 holds 3 bytes in two frames; channel 2 holds 4
	// bytes in one older frame. Channel 1 has the larger total, so its
	// stalest frame must go even though channel 2's frame is older.
	r := mustNew(t, 8)
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("aa")})
	if len(res.Reclaimed) != 0 {
		t.Fatalf("unexpected %+v", res.Reclaimed)
	}
	res = push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("bbbb")})
	if len(res.Reclaimed) != 0 {
		t.Fatalf("unexpected %+v", res.Reclaimed)
	}
	res = push(t, r, Fragment{Channel: 1, Frame: 2, Offset: 0, Data: []byte("c")})
	if len(res.Reclaimed) != 0 {
		t.Fatalf("unexpected %+v", res.Reclaimed)
	}
	if r.Usage() != 7 {
		t.Fatalf("usage = %d, want 7", r.Usage())
	}
	// Adding 2 more bytes to channel 2 needs one byte reclaimed. Channel 1
	// (3 bytes) beats channel 2 (4? no, 4 is larger)... choose correctly:
	// channel 2 now has 4 bytes; channel 1 has 3.
	res = push(t, r, Fragment{Channel: 2, Frame: 2, Offset: 0, Data: []byte("dd")})
	if len(res.Reclaimed) != 1 {
		t.Fatalf("Reclaimed = %+v, want 1", res.Reclaimed)
	}
	ev := res.Reclaimed[0]
	if ev.Channel != 2 || ev.Frame != 1 || ev.BytesFreed != 4 {
		t.Fatalf("reclaim = %+v, want channel 2 frame 1", ev)
	}
	if r.Usage() != 5 {
		t.Fatalf("usage = %d, want 5", r.Usage())
	}
}

func TestReclaimFallsBackWhenExtendingFrameIsOnlyCandidate(t *testing.T) {
	r := mustNew(t, 5)
	push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("abc")})
	push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("de")})
	if r.Usage() != 5 {
		t.Fatalf("usage = %d, want 5", r.Usage())
	}
	// Channel 1 is the most occupied channel, but its only frame is the one
	// being extended, so the falling-through choice is channel 2.
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 3, Data: []byte("x")})
	if len(res.Reclaimed) != 1 {
		t.Fatalf("Reclaimed = %+v, want 1", res.Reclaimed)
	}
	if ev := res.Reclaimed[0]; ev.Channel != 2 || ev.Frame != 1 || ev.BytesFreed != 2 {
		t.Fatalf("reclaim = %+v, want channel 2 frame 1", ev)
	}
	if r.Usage() != 4 || r.ChannelUsage(1) != 4 || r.ChannelUsage(2) != 0 {
		t.Fatalf("usage = %d/%d/%d, want 4/4/0", r.Usage(), r.ChannelUsage(1), r.ChannelUsage(2))
	}
}

func TestReclaimTieBreaksByChannelThenFrame(t *testing.T) {
	t.Run("channel number", func(t *testing.T) {
		r := mustNew(t, 5)
		push(t, r, Fragment{Channel: 4, Frame: 9, Offset: 0, Data: []byte("aa")})
		push(t, r, Fragment{Channel: 2, Frame: 9, Offset: 0, Data: []byte("bb")})
		res := push(t, r, Fragment{Channel: 2, Frame: 10, Offset: 0, Data: []byte("cc")})
		if len(res.Reclaimed) != 1 {
			t.Fatalf("Reclaimed = %+v", res.Reclaimed)
		}
		if ev := res.Reclaimed[0]; ev.Channel != 2 || ev.Frame != 9 {
			t.Fatalf("reclaim = %+v, want channel 2 (smaller tied channel) frame 9", ev)
		}
	})

	t.Run("frame number", func(t *testing.T) {
		// White-box check of the documented final tie-break: two frames in
		// the same channel with equal staleness are broken by frame number.
		// Push cannot produce equal staleness because every Push advances the
		// clock, so exercise the selector directly.
		r := mustNew(t, 4)
		a := &frameState{channel: 1, frame: 5, used: 2, lastGrowth: 10}
		b := &frameState{channel: 1, frame: 2, used: 2, lastGrowth: 10}
		r.frames[frameKey{1, 5}] = a
		r.frames[frameKey{1, 2}] = b
		if v := r.pickVictim(nil); v != b {
			t.Fatalf("victim = frame %d, want frame 2", v.frame)
		}
	})
}

func TestReclaimedFrameRequiresRestart(t *testing.T) {
	r := mustNew(t, 4)
	push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("abcd")})
	res := push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("e")})
	if len(res.Reclaimed) != 1 || res.Reclaimed[0].Channel != 1 {
		t.Fatalf("Reclaimed = %+v", res.Reclaimed)
	}
	if r.Usage() != 1 {
		t.Fatalf("usage = %d, want 1", r.Usage())
	}

	// Without a Restart marker the reclaimed frame is inert: no bytes are
	// pinned and the fragment is ignored rather than rebuilt.
	res = push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("abcd")})
	if res.Ignored != 1 || len(res.Discarded) != 0 || len(res.Reclaimed) != 0 {
		t.Fatalf("push without restart = %+v, want Ignored=1", res)
	}
	if r.Usage() != 1 || r.IncompleteFrames() != 1 {
		t.Fatalf("usage/frames = %d/%d, want 1/1", r.Usage(), r.IncompleteFrames())
	}

	// An explicit restart permits rebuilding; the new frame can complete.
	res = push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("ab"), Restart: true})
	if res.Ignored != 0 || r.Usage() != 3 {
		t.Fatalf("restart push = %+v usage=%d", res, r.Usage())
	}
	res = push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 2, Data: []byte("cd"), Final: true})
	if len(res.Completed) != 1 || !bytes.Equal(res.Completed[0].Data, []byte("abcd")) {
		t.Fatalf("Completed = %+v", res.Completed)
	}
}

func TestCompletedFrameClosedUntilRestart(t *testing.T) {
	r := mustNew(t, 8)
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("done"), Final: true})
	if len(res.Completed) != 1 {
		t.Fatalf("Completed = %+v", res.Completed)
	}
	res = push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("done"), Final: true})
	if res.Ignored != 1 || len(res.Completed) != 0 {
		t.Fatalf("re-push of completed frame = %+v", res)
	}
	res = push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("xx"), Restart: true})
	if len(res.Completed) != 0 || r.Usage() != 2 {
		t.Fatalf("restart on completed = %+v usage=%d", res, r.Usage())
	}
}

func TestRestartOnActiveFrameStartsNewGeneration(t *testing.T) {
	r := mustNew(t, 8)
	push(t, r, Fragment{Channel: 5, Frame: 2, Offset: 0, Data: []byte("old!")})
	res := push(t, r, Fragment{Channel: 5, Frame: 2, Offset: 0, Data: []byte("new"), Restart: true})
	if len(res.Discarded) != 1 || res.Discarded[0].Reason != DiscardRestarted {
		t.Fatalf("Discarded = %+v", res.Discarded)
	}
	if res.Discarded[0].BytesFreed != 4 {
		t.Fatalf("BytesFreed = %d, want 4", res.Discarded[0].BytesFreed)
	}
	if r.Usage() != 3 {
		t.Fatalf("usage = %d, want 3", r.Usage())
	}
	res = push(t, r, Fragment{Channel: 5, Frame: 2, Offset: 3, Data: []byte("!"), Final: true})
	if len(res.Completed) != 1 || !bytes.Equal(res.Completed[0].Data, []byte("new!")) {
		t.Fatalf("Completed = %+v", res.Completed)
	}
}

func TestDuplicatesDoNotExtendLifetime(t *testing.T) {
	r := mustNew(t, 5)
	old := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("aa")})
	_ = old
	fresh := push(t, r, Fragment{Channel: 1, Frame: 2, Offset: 0, Data: []byte("bb")})
	_ = fresh

	// Hammer frame 1 with duplicates. They must neither pin extra bytes nor
	// refresh its last-growth time.
	for i := 0; i < 100; i++ {
		res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("aa")})
		if len(res.Discarded) != 0 || len(res.Reclaimed) != 0 {
			t.Fatalf("duplicate %d produced %+v", i, res)
		}
	}
	if r.Usage() != 4 {
		t.Fatalf("usage = %d, want 4", r.Usage())
	}

	// Frame 2 grows, consuming the spare byte, then frame 3 needs space.
	push(t, r, Fragment{Channel: 1, Frame: 2, Offset: 2, Data: []byte("b")})
	res := push(t, r, Fragment{Channel: 1, Frame: 3, Offset: 0, Data: []byte("c")})
	if len(res.Reclaimed) != 1 {
		t.Fatalf("Reclaimed = %+v, want 1", res.Reclaimed)
	}
	if ev := res.Reclaimed[0]; ev.Frame != 1 {
		t.Fatalf("reclaim = %+v, want frame 1 (stalest; duplicates must not rekindle it)", ev)
	}
}

func TestDuplicateFloodCannotForceOutOthers(t *testing.T) {
	// Replaying the same fragment hundreds of times must not pin bytes and
	// therefore must never reclaim a neighbour frame.
	r := mustNew(t, 8)
	push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("abcd")})
	push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("ef")})
	for i := 0; i < 500; i++ {
		res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 2, Data: []byte("cd")})
		if len(res.Reclaimed) != 0 || len(res.Discarded) != 0 {
			t.Fatalf("replay %d caused %+v", i, res)
		}
		if r.Usage() != 6 {
			t.Fatalf("replay %d: usage = %d, want 6", i, r.Usage())
		}
	}
	if r.ChannelUsage(2) != 2 || r.IncompleteFrames() != 2 {
		t.Fatalf("neighbour damaged: ch2=%d frames=%d", r.ChannelUsage(2), r.IncompleteFrames())
	}
}

func TestNoopFragmentsIgnored(t *testing.T) {
	r := mustNew(t, 4)
	for i := 0; i < 10; i++ {
		res := push(t, r, Fragment{Channel: 1, Frame: 1})
		if res.Ignored != 1 || len(res.Discarded) != 0 || len(res.Reclaimed) != 0 {
			t.Fatalf("empty fragment = %+v", res)
		}
	}
	if r.IncompleteFrames() != 0 || r.Usage() != 0 {
		t.Fatalf("frames/usage = %d/%d, want 0/0", r.IncompleteFrames(), r.Usage())
	}
	// Empty Final is meaningful: it declares the total.
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Final: true})
	if len(res.Completed) != 1 || res.Completed[0].Total != 0 {
		t.Fatalf("empty final = %+v", res)
	}
}

func TestOffsetOverflowDiscarded(t *testing.T) {
	r := mustNew(t, 8)
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: ^uint64(0), Data: []byte{1}})
	if len(res.Discarded) != 1 || res.Discarded[0].Reason != DiscardOutOfBounds {
		t.Fatalf("Discarded = %+v", res.Discarded)
	}
	if r.IncompleteFrames() != 0 || r.Usage() != 0 {
		t.Fatalf("frames/usage = %d/%d", r.IncompleteFrames(), r.Usage())
	}
}

func TestInterleavedChannelsStayIndependent(t *testing.T) {
	// Capacity is large enough that neither frame is ever evicted.
	r := mustNew(t, 32)
	wantA, wantB := []byte("alpha-42"), []byte("beta-17")
	steps := []Fragment{
		{Channel: 1, Frame: 1, Offset: 5, Data: wantA[5:]},
		{Channel: 2, Frame: 7, Offset: 0, Data: wantB[0:4]},
		{Channel: 1, Frame: 1, Offset: 0, Data: wantA[0:5]},
		{Channel: 2, Frame: 7, Offset: 4, Data: wantB[4:], Final: true},
		{Channel: 1, Frame: 1, Offset: 0, Data: wantA, Final: true},
	}
	var completed []CompletedFrame
	for i, f := range steps {
		res := push(t, r, f)
		if len(res.Discarded) != 0 || len(res.Reclaimed) != 0 {
			t.Fatalf("step %d: %+v", i, res)
		}
		completed = append(completed, res.Completed...)
	}
	if len(completed) != 2 {
		t.Fatalf("completions = %+v", completed)
	}
	if completed[0].Channel != 2 || !bytes.Equal(completed[0].Data, wantB) {
		t.Fatalf("first completion = %+v, want channel 2 beta-17", completed[0])
	}
	if completed[1].Channel != 1 || !bytes.Equal(completed[1].Data, wantA) {
		t.Fatalf("second completion = %+v, want channel 1 alpha-42", completed[1])
	}
	if r.Usage() != 0 || r.IncompleteFrames() != 0 {
		t.Fatalf("leftover usage/frames = %d/%d", r.Usage(), r.IncompleteFrames())
	}
}

func TestReclaimsMultipleVictimsUntilFit(t *testing.T) {
	r := mustNew(t, 9)
	// Channel 1: two frames totalling 6 bytes; channel 2: one frame of 3.
	push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("aaa")})
	push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("bbb")})
	push(t, r, Fragment{Channel: 1, Frame: 2, Offset: 0, Data: []byte("ccc")})
	if r.Usage() != 9 {
		t.Fatalf("usage = %d, want 9", r.Usage())
	}
	// A 3-byte insertion on channel 2 needs 3 bytes back. Channel 1 is the
	// most occupied channel (6 bytes) and its stalest frame is frame 1.
	res := push(t, r, Fragment{Channel: 2, Frame: 2, Offset: 0, Data: []byte("ddd")})
	if len(res.Reclaimed) != 1 || res.Reclaimed[0].Frame != 1 || res.Reclaimed[0].Channel != 1 {
		t.Fatalf("Reclaimed = %+v, want channel 1 frame 1 once", res.Reclaimed)
	}
	if r.Usage() != 9 {
		t.Fatalf("usage = %d, want 9", r.Usage())
	}

	// One eviction is not always enough: three 2-byte frames fill 6 of the 8
	// bytes, and a 6-byte frame needs 4 more bytes, i.e. two whole victims.
	r2 := mustNew(t, 8)
	push(t, r2, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("aa")})
	push(t, r2, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("bb")})
	push(t, r2, Fragment{Channel: 3, Frame: 1, Offset: 0, Data: []byte("cc")})
	res = push(t, r2, Fragment{Channel: 4, Frame: 1, Offset: 0, Data: []byte("dddddd")})
	if len(res.Reclaimed) != 2 {
		t.Fatalf("Reclaimed = %+v, want 2", res.Reclaimed)
	}
	// All channels tie at 2 bytes, so the two smallest channel numbers go.
	if ev := res.Reclaimed[0]; ev.Channel != 1 || ev.Frame != 1 || ev.BytesFreed != 2 {
		t.Fatalf("first reclaim = %+v, want channel 1 frame 1", ev)
	}
	if ev := res.Reclaimed[1]; ev.Channel != 2 || ev.Frame != 1 || ev.BytesFreed != 2 {
		t.Fatalf("second reclaim = %+v, want channel 2 frame 1", ev)
	}
	if r2.Usage() != 8 || r2.ChannelUsage(4) != 6 || r2.ChannelUsage(3) != 2 {
		t.Fatalf("usage = %d ch3=%d ch4=%d, want 8/2/6", r2.Usage(), r2.ChannelUsage(3), r2.ChannelUsage(4))
	}
}

func TestCapacityBoundaryExactFit(t *testing.T) {
	r := mustNew(t, 6)
	push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 0, Data: []byte("abc")})
	push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("de")})
	if r.Usage() != 5 {
		t.Fatalf("usage = %d, want 5", r.Usage())
	}
	// The sixth byte lands exactly on the budget: no reclaim.
	res := push(t, r, Fragment{Channel: 1, Frame: 1, Offset: 3, Data: []byte("x")})
	if len(res.Reclaimed) != 0 || r.Usage() != 6 {
		t.Fatalf("exact fit: reclaimed=%+v usage=%d, want none/6", res.Reclaimed, r.Usage())
	}
	// Duplicates add nothing, so the budget stays pinned at 6.
	res = push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 0, Data: []byte("de")})
	if len(res.Reclaimed) != 0 || len(res.Discarded) != 0 || r.Usage() != 6 {
		t.Fatalf("duplicate at full budget: %+v usage=%d", res, r.Usage())
	}
	// One more new byte must reclaim; channel 1 and 2 now tie at 4 and 2,
	// so channel 1 (larger) is the source and its stalest frame goes.
	res = push(t, r, Fragment{Channel: 2, Frame: 1, Offset: 2, Data: []byte("f")})
	if len(res.Reclaimed) != 1 {
		t.Fatalf("Reclaimed = %+v, want 1", res.Reclaimed)
	}
	if ev := res.Reclaimed[0]; ev.Channel != 1 || ev.Frame != 1 {
		t.Fatalf("reclaim = %+v, want channel 1 frame 1", ev)
	}
	if r.Usage() > r.Capacity() {
		t.Fatalf("usage %d exceeds capacity %d", r.Usage(), r.Capacity())
	}
}

func TestConcurrentPushes(t *testing.T) {
	r := mustNew(t, 1000)
	const channels = 8
	const perChannel = 5
	const size = 20
	var wg sync.WaitGroup
	for ch := uint32(1); ch <= channels; ch++ {
		for fr := uint32(1); fr <= perChannel; fr++ {
			wg.Add(1)
			go func(ch, fr uint32) {
				defer wg.Done()
				payload := []byte(fmt.Sprintf("%02d-%02d-%015d", ch, fr, fr))
				for off := 0; off < size; off += 5 {
					hi := off + 5
					if hi > size {
						hi = size
					}
					res := r.Push(Fragment{
						Channel: ch, Frame: fr, Offset: uint64(off),
						Data: payload[off:hi], Final: hi == size,
					})
					if len(res.Discarded) != 0 || len(res.Reclaimed) != 0 {
						t.Errorf("unexpected events: %+v", res)
					}
				}
			}(ch, fr)
		}
	}
	wg.Wait()
	if r.Usage() != 0 || r.IncompleteFrames() != 0 {
		t.Fatalf("usage/frames = %d/%d, want 0/0", r.Usage(), r.IncompleteFrames())
	}
}

// TestRandomizedReassembly feeds every frame through randomized, duplicate
// heavy, out-of-order fragments and checks byte-exact reassembly, bounded
// memory and empty state afterwards.
func TestRandomizedReassembly(t *testing.T) {
	for seed := int64(0); seed < 20; seed++ {
		rng := rand.New(rand.NewSource(seed))
		r := mustNew(t, 512)
		type target struct {
			channel uint32
			frame   uint32
			payload []byte
			frags   []Fragment
		}
		var targets []target
		for i := 0; i < 12; i++ {
			n := rng.Intn(40) + 1
			payload := make([]byte, n)
			for j := range payload {
				payload[j] = byte('a' + (i*7+j)%26)
			}
			ch := uint32(rng.Intn(4) + 1)
			fr := uint32(i + 1)
			var frags []Fragment
			pos := 0
			for pos < n {
				size := rng.Intn(8) + 1
				if pos+size > n {
					size = n - pos
				}
				start := rng.Intn(pos + 1)
				// Slice a window that includes [pos,pos+size) and possibly
				// rewinds, always with correct bytes.
				lo := start
				hi := pos + size
				frags = append(frags, Fragment{
					Channel: ch, Frame: fr, Offset: uint64(lo),
					Data: payload[lo:hi], Final: hi == n,
				})
				pos += size
			}
			// Duplicates of earlier fragments.
			dups := len(frags) / 2
			for k := 0; k < dups; k++ {
				frags = append(frags, frags[rng.Intn(len(frags))])
			}
			rng.Shuffle(len(frags), func(a, b int) { frags[a], frags[b] = frags[b], frags[a] })
			targets = append(targets, target{channel: ch, frame: fr, payload: payload, frags: frags})
		}
		// Interleave fragments from different frames deterministically.
		order := make([]int, len(targets))
		for i := range order {
			order[i] = i
		}
		rng.Shuffle(len(order), func(a, b int) { order[a], order[b] = order[b], order[a] })
		completed := make(map[[2]uint32][]byte)
		for _, idx := range order {
			for _, f := range targets[idx].frags {
				res := r.Push(f)
				if len(res.Discarded) != 0 || len(res.Reclaimed) != 0 {
					t.Fatalf("seed %d: unexpected events %+v", seed, res)
				}
				for _, c := range res.Completed {
					k := [2]uint32{c.Channel, c.Frame}
					if _, ok := completed[k]; ok {
						t.Fatalf("seed %d: duplicate completion %v", seed, k)
					}
					completed[k] = c.Data
				}
				if r.Usage() > r.Capacity() {
					t.Fatalf("seed %d: usage %d > capacity %d", seed, r.Usage(), r.Capacity())
				}
			}
		}
		for _, tg := range targets {
			k := [2]uint32{tg.channel, tg.frame}
			got, ok := completed[k]
			if !ok {
				t.Fatalf("seed %d: frame %v not completed", seed, k)
			}
			if !bytes.Equal(got, tg.payload) {
				t.Fatalf("seed %d: frame %v payload mismatch", seed, k)
			}
		}
		if r.Usage() != 0 || r.IncompleteFrames() != 0 {
			t.Fatalf("seed %d: leftover usage/frames %d/%d", seed, r.Usage(), r.IncompleteFrames())
		}
	}
}

// TestRandomizedContradictions verifies that contradicting frames are dropped
// whole while unrelated frames survive.
func TestRandomizedContradictions(t *testing.T) {
	r := mustNew(t, 256)
	rng := rand.New(rand.NewSource(99))
	good := []byte("keep-me-please")
	res := r.Push(Fragment{Channel: 1, Frame: 1, Offset: 0, Data: good[:7]})
	if len(res.Discarded) != 0 {
		t.Fatalf("unexpected %+v", res.Discarded)
	}
	ref := []byte("ZZZZZZZZZ")
	for i := 0; i < 30; i++ {
		off := rng.Intn(6)
		bad := []byte{byte('A' + i%20)} // never 'Z', so always contradicts ref
		// Deliberately different bytes at an overlapping position.
		if off == 0 {
			bad = []byte("XXXXX")
		}
		res := r.Push(Fragment{Channel: 1, Frame: 2, Offset: uint64(off), Data: bad})
		if len(res.Discarded) != 0 || len(res.Reclaimed) != 0 {
			t.Fatalf("iteration %d: %+v", i, res)
		}
		res = r.Push(Fragment{Channel: 1, Frame: 2, Offset: uint64(off), Data: ref[off : off+len(bad)]})
		if len(res.Discarded) != 1 || res.Discarded[0].Frame != 2 ||
			res.Discarded[0].Reason != DiscardContradictoryOverlap {
			t.Fatalf("iteration %d: %+v", i, res.Discarded)
		}
		if r.Usage() != 7 {
			t.Fatalf("iteration %d: usage = %d, want good frame intact at 7", i, r.Usage())
		}
	}
	res = r.Push(Fragment{Channel: 1, Frame: 1, Offset: 7, Data: good[7:], Final: true})
	if len(res.Completed) != 1 || !bytes.Equal(res.Completed[0].Data, good) {
		t.Fatalf("good frame completion = %+v", res.Completed)
	}
}
