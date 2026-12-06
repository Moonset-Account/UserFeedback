package readahead

import (
	"testing"
	"time"
)

func TestSinglePageBlocksForOneSegmentCost(t *testing.T) {
	in := pageInput(
		map[PageID]PageLocation{"p0": {Layer: "layer-a", Offset: 0}},
		[]TouchEvent{{Page: "p0"}},
		Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 4},
	)

	r := mustSolve(t, in)
	if r.TotalBlocking != ms(11) {
		t.Fatalf("TotalBlocking=%v, want 11ms; %s", r.TotalBlocking, dumpResult(r))
	}
	if len(r.Reads) != 1 {
		t.Fatalf("ReadCount=%d, want 1: %s", len(r.Reads), dumpResult(r))
	}
	read := r.Reads[0]
	if read.Start != 0 || read.End != ms(11) || read.PageCount != 1 || read.Kind != "on-demand" {
		t.Fatalf("unexpected read: %+v", read)
	}
	w, ok := waitForEvent(r, 0)
	if !ok || w.Start != 0 || w.End != ms(11) || w.Duration != ms(11) {
		t.Fatalf("unexpected wait: ok=%v wait=%+v", ok, w)
	}
	if r.FinishTime != ms(11) {
		t.Fatalf("FinishTime=%v, want 11ms", r.FinishTime)
	}
}

func TestContiguousGapBundleTradeoff(t *testing.T) {
	pages := map[PageID]PageLocation{
		"a": {Layer: "L", Offset: 0},
		"b": {Layer: "L", Offset: 2}, // offset 1 is an untouched gap page
	}
	cfg := Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 4}

	t.Run("long gap prefetches second singleton", func(t *testing.T) {
		in := pageInput(pages, []TouchEvent{
			{Page: "a", ComputationGap: ms(100)},
			{Page: "b"},
		}, cfg)
		r := mustSolve(t, in)
		if r.TotalBlocking != ms(11) {
			t.Fatalf("TotalBlocking=%v want 11ms: %s", r.TotalBlocking, dumpResult(r))
		}
		if len(r.Reads) != 2 {
			t.Fatalf("ReadCount=%d want 2: %s", len(r.Reads), dumpResult(r))
		}
		if r.Reads[0].PageCount != 1 || r.Reads[0].End != ms(11) {
			t.Fatalf("first read should fetch a in 11ms: %+v", r.Reads[0])
		}
		second := r.Reads[1]
		if second.PageCount != 1 || second.Start != ms(11) || second.End != ms(22) || second.Kind != "read-ahead" {
			t.Fatalf("second read should prefetch b [2,2] at 11..22: %+v", second)
		}
		if _, ok := waitForEvent(r, 1); ok {
			t.Fatalf("second event should hit: %s", dumpResult(r))
		}
	})

	t.Run("gap exactly covers prefetch duration", func(t *testing.T) {
		in := pageInput(pages, []TouchEvent{
			{Page: "a", ComputationGap: ms(11)},
			{Page: "b"},
		}, cfg)
		r := mustSolve(t, in)
		if r.TotalBlocking != ms(11) {
			t.Fatalf("TotalBlocking=%v want 11ms: %s", r.TotalBlocking, dumpResult(r))
		}
		w, ok := waitForEvent(r, 1)
		if ok {
			t.Fatalf("read completing exactly at arrival should be a hit, got wait %+v", w)
		}
		if r.Reads[1].End != ms(22) {
			t.Fatalf("prefetch end=%v want 22ms", r.Reads[1].End)
		}
	})

	t.Run("gap one tick short leaves residual wait", func(t *testing.T) {
		in := pageInput(pages, []TouchEvent{
			{Page: "a", ComputationGap: ms(10)},
			{Page: "b"},
		}, cfg)
		r := mustSolve(t, in)
		if r.TotalBlocking != ms(12) {
			t.Fatalf("TotalBlocking=%v want 12ms: %s", r.TotalBlocking, dumpResult(r))
		}
		w, ok := waitForEvent(r, 1)
		if !ok || w.Start != ms(21) || w.End != ms(22) || w.Duration != ms(1) {
			t.Fatalf("unexpected second wait: ok=%v wait=%+v result=%s", ok, w, dumpResult(r))
		}
	})

	t.Run("zero gap bundles gap pages", func(t *testing.T) {
		in := pageInput(pages, []TouchEvent{
			{Page: "a", ComputationGap: 0},
			{Page: "b"},
		}, cfg)
		r := mustSolve(t, in)
		if r.TotalBlocking != ms(13) {
			t.Fatalf("TotalBlocking=%v want 13ms for [0,2] count=3: %s", r.TotalBlocking, dumpResult(r))
		}
		if len(r.Reads) != 1 || r.Reads[0].StartOffset != 0 || r.Reads[0].EndOffset != 2 || r.Reads[0].PageCount != 3 {
			t.Fatalf("expected one [0,2] segment: %s", dumpResult(r))
		}
		w, ok := waitForEvent(r, 0)
		if !ok || w.End != ms(13) {
			t.Fatalf("first wait should end at 13ms: %+v", w)
		}
		if _, ok := waitForEvent(r, 1); ok {
			t.Fatalf("second event should be served by bundle")
		}
	})
}

func TestCrossLayerPrefetchOverlapReturnsActualWaitBounds(t *testing.T) {
	pages := map[PageID]PageLocation{
		"p0": {Layer: "A", Offset: 0},
		"p1": {Layer: "B", Offset: 0},
		"p2": {Layer: "C", Offset: 0},
	}
	cfg := Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 8}
	in := pageInput(pages, []TouchEvent{
		{Page: "p0", ComputationGap: ms(5)},
		{Page: "p1", ComputationGap: ms(100)},
		{Page: "p2"},
	}, cfg)

	r := mustSolve(t, in)
	wantBlocking := ms(17)
	if r.TotalBlocking != wantBlocking {
		t.Fatalf("TotalBlocking=%v want %v: %s", r.TotalBlocking, wantBlocking, dumpResult(r))
	}

	wantWaits := []WaitInterval{
		{EventIndex: 0, Page: "p0", Start: 0, End: ms(11), Duration: ms(11), Reason: "miss"},
		{EventIndex: 1, Page: "p1", Start: ms(16), End: ms(22), Duration: ms(6), Reason: "miss"},
	}
	if len(r.Waits) != len(wantWaits) {
		t.Fatalf("Waits=%+v want %+v", r.Waits, wantWaits)
	}
	for i, want := range wantWaits {
		if r.Waits[i] != want {
			t.Fatalf("wait %d=%+v want %+v", i, r.Waits[i], want)
		}
	}

	wantReads := []struct {
		page  PageID
		start time.Duration
		end   time.Duration
		kind  string
	}{
		{"p0", 0, ms(11), "on-demand"},
		{"p1", ms(11), ms(22), "read-ahead"},
		{"p2", ms(22), ms(33), "read-ahead"},
	}
	if len(r.Reads) != len(wantReads) {
		t.Fatalf("Reads=%+v want %d reads", r.Reads, len(wantReads))
	}
	for i, want := range wantReads {
		got := r.Reads[i]
		if got.Start != want.start || got.End != want.end || got.Kind != want.kind {
			t.Fatalf("read %d=%+v want start=%v end=%v kind=%s", i, got, want.start, want.end, want.kind)
		}
	}
	if r.FinishTime != ms(122) {
		t.Fatalf("FinishTime=%v want 122ms (last nominal arrival after 100ms gap)", r.FinishTime)
	}
}

func TestCacheCapacityOneDrivesEvictionAndRefetch(t *testing.T) {
	pages := map[PageID]PageLocation{
		"p0": {Layer: "L", Offset: 0},
		"p1": {Layer: "L", Offset: 1},
	}
	cfg := Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 1}
	in := pageInput(pages, []TouchEvent{
		{Page: "p0"},
		{Page: "p1"},
		{Page: "p0"},
	}, cfg)

	r := mustSolve(t, in)
	if r.TotalBlocking != ms(33) {
		t.Fatalf("TotalBlocking=%v want 33ms: %s", r.TotalBlocking, dumpResult(r))
	}
	if len(r.Reads) != 3 {
		t.Fatalf("ReadCount=%d want 3", len(r.Reads))
	}
	for i, wantStart := range []time.Duration{0, ms(11), ms(22)} {
		if r.Reads[i].Start != wantStart || r.Reads[i].End != wantStart+ms(11) {
			t.Fatalf("read %d timing=%v..%v want %v..%v", i, r.Reads[i].Start, r.Reads[i].End, wantStart, wantStart+ms(11))
		}
	}
	if len(r.Evictions) != 2 {
		t.Fatalf("Evictions=%+v want two records", r.Evictions)
	}
	if r.Evictions[0].At != ms(22) || r.Evictions[0].Pages[0] != (PageLocation{Layer: "L", Offset: 0}) {
		t.Fatalf("first eviction unexpected: %+v", r.Evictions[0])
	}
	if r.Evictions[1].At != ms(33) || r.Evictions[1].Pages[0] != (PageLocation{Layer: "L", Offset: 1}) {
		t.Fatalf("second eviction unexpected: %+v", r.Evictions[1])
	}
}

func TestCapacityTwoBundleAndVictimChoice(t *testing.T) {
	pages := map[PageID]PageLocation{
		"p0": {Layer: "L", Offset: 0},
		"p1": {Layer: "L", Offset: 1},
		"p2": {Layer: "L", Offset: 2},
	}
	cfg := Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 2}
	in := pageInput(pages, []TouchEvent{
		{Page: "p0", ComputationGap: 0},
		{Page: "p1", ComputationGap: 0},
		{Page: "p2"},
	}, cfg)

	r := mustSolve(t, in)
	if r.TotalBlocking != ms(23) {
		t.Fatalf("TotalBlocking=%v want 23ms: %s", r.TotalBlocking, dumpResult(r))
	}
	if len(r.Reads) != 2 {
		t.Fatalf("ReadCount=%d want 2: %s", len(r.Reads), dumpResult(r))
	}
	if r.Reads[0].StartOffset != 0 || r.Reads[0].EndOffset != 1 || r.Reads[0].End != ms(12) {
		t.Fatalf("first read should be [0,1] cost12: %+v", r.Reads[0])
	}
	if r.Reads[1].StartOffset != 2 || r.Reads[1].EndOffset != 2 || r.Reads[1].Start != ms(12) || r.Reads[1].End != ms(23) {
		t.Fatalf("second read should be [2,2] at 12..23: %+v", r.Reads[1])
	}
	if len(r.Evictions) != 1 || r.Evictions[0].At != ms(23) || r.Evictions[0].Count != 1 {
		t.Fatalf("expected one one-page eviction at 23ms: %+v", r.Evictions)
	}
}

func TestCapacityThreeAllowsFullContiguousBundle(t *testing.T) {
	pages := map[PageID]PageLocation{
		"p0": {Layer: "L", Offset: 0},
		"p1": {Layer: "L", Offset: 2},
		"p2": {Layer: "L", Offset: 4},
	}
	cfg := Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 5}
	in := pageInput(pages, []TouchEvent{
		{Page: "p0", ComputationGap: 0},
		{Page: "p1", ComputationGap: 0},
		{Page: "p2"},
	}, cfg)
	r := mustSolve(t, in)
	if r.TotalBlocking != ms(15) { // fixed 10 + five pages * 1
		t.Fatalf("TotalBlocking=%v want 15ms: %s", r.TotalBlocking, dumpResult(r))
	}
	if len(r.Reads) != 1 || r.Reads[0].PageCount != 5 {
		t.Fatalf("expected one five-page segment [0,4]: %s", dumpResult(r))
	}
	if len(r.Evictions) != 0 {
		t.Fatalf("unexpected evictions: %+v", r.Evictions)
	}
}
