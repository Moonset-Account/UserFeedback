package readahead

import (
	"math/rand"
	"testing"
	"time"
)

func TestMultipleReadAheadsSerializeInOneGap(t *testing.T) {
	pages := map[PageID]PageLocation{
		"p0": {Layer: "A", Offset: 0},
		"p1": {Layer: "B", Offset: 0},
		"p2": {Layer: "C", Offset: 0},
	}
	cfg := Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 8}
	in := pageInput(pages, []TouchEvent{
		{Page: "p0", ComputationGap: ms(100)},
		{Page: "p1", ComputationGap: 0},
		{Page: "p2"},
	}, cfg)

	r := mustSolve(t, in)
	if r.TotalBlocking != ms(11) {
		t.Fatalf("TotalBlocking=%v want 11ms: %s", r.TotalBlocking, dumpResult(r))
	}
	want := []struct {
		page  PageID
		start time.Duration
		end   time.Duration
		kind  string
	}{
		{"p0", 0, ms(11), "on-demand"},
		{"p1", ms(11), ms(22), "read-ahead"},
		{"p2", ms(22), ms(33), "read-ahead"},
	}
	if len(r.Reads) != len(want) {
		t.Fatalf("reads=%+v want %d", r.Reads, len(want))
	}
	for i, w := range want {
		got := r.Reads[i]
		if got.Start != w.start || got.End != w.end || got.Kind != w.kind {
			t.Fatalf("read %d (%s) timing/kind=%v..%v %s; want %v..%v %s",
				i, w.page, got.Start, got.End, got.Kind, w.start, w.end, w.kind)
		}
	}
	if len(r.Waits) != 1 || r.Waits[0].EventIndex != 0 || r.Waits[0].Duration != ms(11) {
		t.Fatalf("expected only event 0 wait 11ms, got %+v", r.Waits)
	}
	if r.FinishTime != ms(111) {
		t.Fatalf("FinishTime=%v want 111ms", r.FinishTime)
	}
}

func TestDeterministicRandomSyntheticPlansAreValidAndBound(t *testing.T) {
	for seed := int64(0); seed < 24; seed++ {
		rng := rand.New(rand.NewSource(seed))
		n := 1 + rng.Intn(6)
		uniquePages := 1 + rng.Intn(5)
		pages := make(map[PageID]PageLocation, uniquePages)
		for k := 0; k < uniquePages; k++ {
			id := PageID("seed-page-" + itoa(k))
			pages[id] = PageLocation{
				Layer:  Layer("layer-" + itoa(rng.Intn(4))),
				Offset: int64(rng.Intn(7)),
			}
		}

		trace := make([]TouchEvent, n)
		for i := 0; i < n; i++ {
			id := PageID("seed-page-" + itoa(rng.Intn(uniquePages)))
			trace[i] = TouchEvent{
				Page:           id,
				ComputationGap: ms(int64(rng.Intn(25))),
			}
		}

		cfg := Config{
			FixedLatency:     ms(int64(1 + rng.Intn(4))),
			PerPageLatency:   ms(int64(rng.Intn(3))),
			MaxResidentPages: 1 + rng.Intn(4),
		}
		in := Input{Pages: pages, Trace: trace, Config: cfg}

		r := mustSolve(t, in)

		// A trivial feasible plan fetches every event page as a singleton and
		// evicts before the next singleton. Its blocking is n singleton costs.
		singletonCost := cfg.FixedLatency + cfg.PerPageLatency
		upper := time.Duration(n) * singletonCost
		if r.TotalBlocking > upper {
			t.Fatalf("seed=%d blocking=%v exceeds naive upper bound %v: %s",
				seed, r.TotalBlocking, upper, dumpResult(r))
		}
		if r.TotalBlocking < 0 {
			t.Fatalf("seed=%d negative blocking", seed)
		}
	}
}
