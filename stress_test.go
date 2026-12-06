package readahead

import (
	"testing"
	"time"
)

func twelveEventInput(cache int, gaps []time.Duration) Input {
	pages := make(map[PageID]PageLocation, 12)
	trace := make([]TouchEvent, 12)
	for i := 0; i < 12; i++ {
		id := PageID("p" + itoa(i))
		pages[id] = PageLocation{Layer: "image-layer", Offset: int64(i)}
		gap := time.Duration(0)
		if i < len(gaps) {
			gap = gaps[i]
		}
		trace[i] = TouchEvent{Page: id, ComputationGap: gap}
	}
	return Input{
		Pages: pages,
		Trace: trace,
		Config: Config{
			FixedLatency:     ms(1),
			PerPageLatency:   ms(1),
			MaxResidentPages: cache,
		},
	}
}

func TestTwelveConsecutivePagesAllResidentFindsBundle(t *testing.T) {
	in := twelveEventInput(12, nil)
	start := time.Now()
	r := mustSolve(t, in)
	elapsed := time.Since(start)
	t.Logf("12-event all-cache solve elapsed=%v blocking=%v reads=%d evictions=%d",
		elapsed, r.TotalBlocking, len(r.Reads), len(r.Evictions))
	if elapsed > 5*time.Second {
		t.Fatalf("solver too slow: %v", elapsed)
	}
	if r.TotalBlocking != ms(13) {
		t.Fatalf("TotalBlocking=%v want 13ms (fixed 1 + 12 pages): %s", r.TotalBlocking, dumpResult(r))
	}
	if len(r.Reads) != 1 || r.Reads[0].PageCount != 12 {
		t.Fatalf("expected one 12-page segment: %s", dumpResult(r))
	}
}

func TestTwelveEventsSmallCacheWithGapsRemainsValid(t *testing.T) {
	gaps := []time.Duration{0, ms(1), 0, ms(2), 0, ms(1), 0, ms(3), 0, ms(1), 0}
	in := twelveEventInput(3, gaps)
	start := time.Now()
	r := mustSolve(t, in)
	elapsed := time.Since(start)
	t.Logf("12-event cache=3 solve elapsed=%v blocking=%v reads=%d waits=%d evictions=%d",
		elapsed, r.TotalBlocking, len(r.Reads), len(r.Waits), len(r.Evictions))
	if elapsed > 5*time.Second {
		t.Fatalf("solver too slow: %v", elapsed)
	}
	if r.EventCount != 12 {
		t.Fatalf("event count=%d", r.EventCount)
	}
}

func TestTwelveCrossLayerEvents(t *testing.T) {
	pages := make(map[PageID]PageLocation, 12)
	trace := make([]TouchEvent, 12)
	for i := 0; i < 12; i++ {
		id := PageID("p" + itoa(i))
		pages[id] = PageLocation{Layer: Layer("layer-" + itoa(i)), Offset: 0}
		trace[i] = TouchEvent{Page: id, ComputationGap: ms(int64(i % 3))}
	}
	in := Input{Pages: pages, Trace: trace, Config: Config{
		FixedLatency: ms(2), PerPageLatency: ms(1), MaxResidentPages: 12,
	}}
	start := time.Now()
	r := mustSolve(t, in)
	elapsed := time.Since(start)
	t.Logf("12 cross-layer solve elapsed=%v blocking=%v reads=%d", elapsed, r.TotalBlocking, len(r.Reads))
	if elapsed > 5*time.Second {
		t.Fatalf("solver too slow: %v", elapsed)
	}
}

func BenchmarkSolveTwelveConsecutive(b *testing.B) {
	in := twelveEventInput(12, nil)
	b.ReportAllocs()
	for i := 0; i < b.N; i++ {
		if _, err := Solve(in); err != nil {
			b.Fatal(err)
		}
	}
}
