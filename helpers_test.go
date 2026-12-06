package readahead

import (
	"fmt"
	"testing"
	"time"
)

func ms(n int64) time.Duration { return time.Duration(n) * time.Millisecond }

func mustSolve(t *testing.T, in Input) *Result {
	t.Helper()
	result, err := Solve(in)
	if err != nil {
		t.Fatalf("Solve returned error: %v", err)
	}
	if result == nil {
		t.Fatal("Solve returned nil result")
	}
	assertValidPlan(t, in, result)
	return result
}

func waitForEvent(r *Result, event int) (WaitInterval, bool) {
	for _, w := range r.Waits {
		if w.EventIndex == event {
			return w, true
		}
	}
	return WaitInterval{}, false
}

type timelineOp struct {
	at    time.Duration
	loc   PageLocation
	add   bool
	order int
}

func snapshotCache(in Input, ops []timelineOp, target time.Duration) cacheSet {
	cache := initialCacheSet(in)
	for _, op := range ops {
		if op.at > target {
			break
		}
		if op.add {
			cache[op.loc] = struct{}{}
		} else {
			delete(cache, op.loc)
		}
	}
	return cache
}

// assertValidPlan independently replays the returned reads and evictions and
// checks channel order, costs, cache capacity, wait boundaries, and totals.
func assertValidPlan(t *testing.T, in Input, r *Result) {
	t.Helper()

	var blocking time.Duration
	waitByEvent := make(map[int]WaitInterval)
	for _, w := range r.Waits {
		blocking += w.Duration
		if w.Duration != w.End-w.Start {
			t.Fatalf("wait event %d has inconsistent duration", w.EventIndex)
		}
		if _, exists := waitByEvent[w.EventIndex]; exists {
			t.Fatalf("duplicate wait for event %d", w.EventIndex)
		}
		waitByEvent[w.EventIndex] = w
	}
	if r.TotalBlocking != blocking {
		t.Fatalf("TotalBlocking=%v but sum(waits)=%v", r.TotalBlocking, blocking)
	}

	var previousEnd time.Duration
	for i, rd := range r.Reads {
		if rd.Sequence != i+1 {
			t.Fatalf("read %d has sequence %d", i, rd.Sequence)
		}
		if rd.Start < previousEnd {
			t.Fatalf("read %d starts at %v before previous channel end %v", rd.Sequence, rd.Start, previousEnd)
		}
		previousEnd = rd.End

		expectedCount := int(rd.EndOffset - rd.StartOffset + 1)
		if rd.PageCount != expectedCount || expectedCount <= 0 {
			t.Fatalf("read %d has bad page count %d", rd.Sequence, rd.PageCount)
		}
		expectedCost := in.Config.FixedLatency +
			time.Duration(rd.PageCount)*in.Config.PerPageLatency
		if rd.Duration != expectedCost || rd.Cost != expectedCost || rd.End-rd.Start != expectedCost {
			t.Fatalf("read %d cost/duration mismatch: duration=%v cost=%v want %v",
				rd.Sequence, rd.Duration, rd.Cost, expectedCost)
		}
		if rd.Kind != "on-demand" && rd.Kind != "read-ahead" {
			t.Fatalf("read %d has unknown kind %q", rd.Sequence, rd.Kind)
		}
	}

	var ops []timelineOp
	for _, rd := range r.Reads {
		seg := Segment{
			Layer:       rd.Layer,
			StartOffset: rd.StartOffset,
			EndOffset:   rd.EndOffset,
			PageCount:   rd.PageCount,
		}
		for _, loc := range seg.coordinates() {
			ops = append(ops, timelineOp{at: rd.End, loc: loc, add: true, order: 0})
		}
	}
	for _, ev := range r.Evictions {
		if ev.Count != len(ev.Pages) {
			t.Fatalf("eviction at %v has count %d but %d pages", ev.At, ev.Count, len(ev.Pages))
		}
		for _, loc := range ev.Pages {
			ops = append(ops, timelineOp{at: ev.At, loc: loc, add: false, order: 1})
		}
	}
	sortTimelineOps(ops)

	// Capacity after all operations at each timestamp. Adds are ordered before
	// removals at the same timestamp, matching insertion then victim selection.
	cache := initialCacheSet(in)
	byTime := make(map[time.Duration][]timelineOp)
	var times []time.Duration
	for _, op := range ops {
		if _, ok := byTime[op.at]; !ok {
			times = append(times, op.at)
		}
		byTime[op.at] = append(byTime[op.at], op)
	}
	sortDurations(times)
	for _, at := range times {
		for _, op := range byTime[at] {
			if op.add {
				cache[op.loc] = struct{}{}
			} else {
				delete(cache, op.loc)
			}
		}
		if len(cache) > in.Config.MaxResidentPages {
			t.Fatalf("cache has %d pages at %v, limit %d", len(cache), at, in.Config.MaxResidentPages)
		}
	}

	if len(in.Trace) == 0 {
		if r.FinishTime != 0 {
			t.Fatalf("empty trace FinishTime=%v want 0", r.FinishTime)
		}
		return
	}

	touchAt := make([]time.Duration, len(in.Trace))
	for i, event := range in.Trace {
		loc := in.Pages[event.Page]
		if i > 0 {
			touchAt[i] = touchAt[i-1] + in.Trace[i-1].ComputationGap
		}
		w, missed := waitByEvent[i]
		if missed {
			if w.Start != touchAt[i] {
				t.Fatalf("event %d wait start=%v but nominal arrival=%v", i, w.Start, touchAt[i])
			}
			if w.End < w.Start {
				t.Fatalf("event %d wait ends before it starts", i)
			}
			if cacheHas(snapshotCache(in, ops, w.Start), loc) && w.Duration > 0 {
				t.Fatalf("event %d page %s is resident at wait start", i, event.Page)
			}
			if !cacheHas(snapshotCache(in, ops, w.End), loc) {
				t.Fatalf("event %d page %s is absent at wait end %v", i, event.Page, w.End)
			}
			touchAt[i] = w.End
		} else if !cacheHas(snapshotCache(in, ops, touchAt[i]), loc) {
			t.Fatalf("event %d has no wait but page %s is not resident at %v", i, event.Page, touchAt[i])
		}
	}
	if r.FinishTime != touchAt[len(in.Trace)-1] {
		t.Fatalf("FinishTime=%v but last touch ends at %v", r.FinishTime, touchAt[len(touchAt)-1])
	}
}

func sortTimelineOps(ops []timelineOp) {
	for i := 1; i < len(ops); i++ {
		for j := i; j > 0; j-- {
			if ops[j-1].at < ops[j].at ||
				(ops[j-1].at == ops[j].at && ops[j-1].order <= ops[j].order) {
				break
			}
			ops[j-1], ops[j] = ops[j], ops[j-1]
		}
	}
}

func sortDurations(values []time.Duration) {
	for i := 1; i < len(values); i++ {
		for j := i; j > 0 && values[j-1] > values[j]; j-- {
			values[j-1], values[j] = values[j], values[j-1]
		}
	}
}

func sampleConfig() Config {
	return Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 8}
}

func pageInput(pages map[PageID]PageLocation, trace []TouchEvent, cfg Config) Input {
	return Input{Pages: pages, Trace: trace, Config: cfg}
}

func dumpResult(r *Result) string {
	return fmt.Sprintf("blocking=%v reads=%d waits=%+v evictions=%+v",
		r.TotalBlocking, len(r.Reads), r.Waits, r.Evictions)
}
