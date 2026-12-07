package offlinecorrection_test

import (
	"reflect"
	"strings"
	"testing"
	"time"

	"offlinecorrection"
)

// base is a fixed UTC alignment origin used by every synthetic scenario.
var base = time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)

// ts returns base plus n seconds.
func ts(n int) time.Time { return base.Add(time.Duration(n) * time.Second) }

// secs returns n seconds as a duration.
func secs(n int) time.Duration { return time.Duration(n) * time.Second }

func mustCorrect(t *testing.T, in offlinecorrection.Input) *offlinecorrection.Result {
	t.Helper()
	res, err := offlinecorrection.Correct(in)
	if err != nil {
		t.Fatalf("Correct returned unexpected error: %v", err)
	}
	return res
}

func findWindow(t *testing.T, r *offlinecorrection.Result, idx int64) offlinecorrection.WindowResult {
	t.Helper()
	for _, w := range r.Windows {
		if w.Index == idx {
			return w
		}
	}
	got := make([]int64, 0, len(r.Windows))
	for _, w := range r.Windows {
		got = append(got, w.Index)
	}
	t.Fatalf("window index %d not present; available indices %v", idx, got)
	return offlinecorrection.WindowResult{}
}

func planSeconds(t *testing.T, ticks []offlinecorrection.PlannedTick) []int {
	t.Helper()
	out := make([]int, 0, len(ticks))
	for _, tk := range ticks {
		out = append(out, int(tk.At.Sub(base)/time.Second))
	}
	return out
}

func findSample(t *testing.T, r *offlinecorrection.Result, kind offlinecorrection.SampleKind, id string) offlinecorrection.Sample {
	t.Helper()
	for _, s := range r.Samples {
		if s.Kind == kind && s.RequestID == id {
			return s
		}
	}
	t.Fatalf("sample kind=%s id=%q not found", kind, id)
	return offlinecorrection.Sample{}
}

// TestNormalScenarioPreservesMeasured covers the happy path: a client whose
// real requests all land on planned ticks produces no corrections and every
// measured latency is preserved and windowed by planned time.
func TestNormalScenarioPreservesMeasured(t *testing.T) {
	in := offlinecorrection.Input{
		Config: offlinecorrection.Config{
			WindowSize:  10 * time.Second,
			WindowBase:  base,
			Horizon:     ts(40),
			LatencyBins: []time.Duration{time.Second, 5 * time.Second},
		},
		Schedules: []offlinecorrection.ClientSchedule{{
			ClientID: "c1",
			Origin:   base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}},
		}},
		Requests: []offlinecorrection.Request{
			{ID: "r0", ClientID: "c1", Start: ts(0), End: ts(1)},
			{ID: "r1", ClientID: "c1", Start: ts(5), End: ts(6)},
			{ID: "r2", ClientID: "c1", Start: ts(10), End: ts(12)},
			{ID: "r3", ClientID: "c1", Start: ts(30), End: ts(31)},
		},
	}
	res := mustCorrect(t, in)

	if len(res.Corrections) != 0 {
		t.Fatalf("expected no corrections in normal scenario, got %+v", res.Corrections)
	}
	if res.Stats.MeasuredSamples != 4 || res.Stats.CorrectionSamples != 0 {
		t.Fatalf("unexpected stats: %+v", res.Stats)
	}

	wantPlan := []int{0, 5, 10, 15, 20, 25, 30, 35, 40}
	if got := planSeconds(t, res.Plans["c1"]); !reflect.DeepEqual(got, wantPlan) {
		t.Fatalf("plan mismatch:\n got %v\nwant %v", got, wantPlan)
	}

	if len(res.Windows) != 4 {
		t.Fatalf("expected contiguous windows 0..3, got %d windows", len(res.Windows))
	}
	w0 := findWindow(t, res, 0)
	if w0.Total != 2 || w0.MeasuredCount != 2 || w0.CorrectionCount != 0 {
		t.Fatalf("W0 counts wrong: %+v", w0)
	}
	if w0.Sum != 2*time.Second || w0.Min != time.Second || w0.Max != time.Second {
		t.Fatalf("W0 stats wrong: sum=%s min=%s max=%s", w0.Sum, w0.Min, w0.Max)
	}
	w1 := findWindow(t, res, 1)
	if w1.Total != 1 || w1.MeasuredCount != 1 || w1.Sum != 2*time.Second {
		t.Fatalf("W1 wrong: %+v", w1)
	}
	w3 := findWindow(t, res, 3)
	if w3.Total != 1 || w3.Sum != time.Second {
		t.Fatalf("W3 wrong: %+v", w3)
	}

	// Latency histogram with edges [1s, 5s]: values 1,1,2,1 -> 3 in <=1s,
	// 1 in (1s,5s].
	if res.Overall.Total != 4 {
		t.Fatalf("overall histogram total = %d, want 4", res.Overall.Total)
	}
	if got := res.Overall.Bins[0].Count; got != 3 {
		t.Fatalf("bucket <=1s count = %d, want 3", got)
	}
	if got := res.Overall.Bins[1].Count; got != 1 {
		t.Fatalf("bucket (1s,5s] count = %d, want 1", got)
	}
	if len(res.Diagnostics) != 0 {
		t.Fatalf("expected no diagnostics for exact matches, got %+v", res.Diagnostics)
	}

	for _, s := range res.Samples {
		if s.Kind != offlinecorrection.SampleMeasured {
			t.Fatalf("normal scenario must only contain measured samples, got %+v", s)
		}
	}
}

// TestBlockedRequestAddsTraceableCorrections is the canonical correction
// scenario: one request stalls for 25s; the four planned ticks strictly inside
// its occupation each receive a delay-to-unblock correction, while the blocking
// request's own 25s measured latency is preserved.
func TestBlockedRequestAddsTraceableCorrections(t *testing.T) {
	in := offlinecorrection.Input{
		Config: offlinecorrection.Config{
			WindowSize:  10 * time.Second,
			WindowBase:  base,
			Horizon:     ts(40),
			LatencyBins: []time.Duration{secs(5), secs(10), secs(20)},
		},
		Schedules: []offlinecorrection.ClientSchedule{{
			ClientID: "c1",
			Origin:   base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}},
		}},
		Requests: []offlinecorrection.Request{
			{ID: "BLOCK-1", ClientID: "c1", Start: ts(0), End: ts(25)},
			{ID: "REQ-AFTER", ClientID: "c1", Start: ts(30), End: ts(31)},
		},
	}
	res := mustCorrect(t, in)

	want := []struct {
		atSec  int
		delay  time.Duration
		winIdx int64
		seqID  string
	}{
		{5, secs(20), 0, "CORR-c1-0001"},
		{10, secs(15), 1, "CORR-c1-0002"},
		{15, secs(10), 1, "CORR-c1-0003"},
		{20, secs(5), 2, "CORR-c1-0004"},
	}
	if len(res.Corrections) != len(want) {
		t.Fatalf("corrections = %d, want %d: %+v", len(res.Corrections), len(want), res.Corrections)
	}
	for i, w := range want {
		c := res.Corrections[i]
		if c.ID != w.seqID {
			t.Errorf("correction[%d].ID = %q, want %q", i, c.ID, w.seqID)
		}
		if !c.PlannedAt.Equal(ts(w.atSec)) {
			t.Errorf("correction[%d].PlannedAt = %s, want %s", i, c.PlannedAt, ts(w.atSec))
		}
		if c.Delay != w.delay {
			t.Errorf("correction[%d].Delay = %s, want %s", i, c.Delay, w.delay)
		}
		if c.WindowIndex != w.winIdx {
			t.Errorf("correction[%d].WindowIndex = %d, want %d", i, c.WindowIndex, w.winIdx)
		}
		if c.BlockingRequestID != "BLOCK-1" {
			t.Errorf("correction[%d].BlockingRequestID = %q, want BLOCK-1", i, c.BlockingRequestID)
		}
		if !c.BlockingEnd.Equal(ts(25)) || !c.BlockingStart.Equal(ts(0)) {
			t.Errorf("correction[%d] blocking interval = [%s,%s), want [0,25]", i, c.BlockingStart, c.BlockingEnd)
		}
		if c.WindowStart != c.WindowStart.Add(0) || !c.WindowEnd.Equal(c.WindowStart.Add(10*time.Second)) {
			t.Errorf("correction[%d] window bounds inconsistent: %s..%s", i, c.WindowStart, c.WindowEnd)
		}
	}

	// Traceability helpers.
	linked := res.CorrectionsForRequest("BLOCK-1")
	if len(linked) != 4 {
		t.Fatalf("CorrectionsForRequest(BLOCK-1) = %d, want 4", len(linked))
	}
	if got := res.CorrectionsForRequest("MISSING"); got != nil {
		t.Fatalf("unknown request should return nil, got %+v", got)
	}
	if c, ok := res.CorrectionByID("CORR-c1-0002"); !ok || c.Delay != secs(15) {
		t.Fatalf("CorrectionByID lookup wrong: %+v ok=%v", c, ok)
	}
	if _, ok := res.CorrectionByID("NOPE"); ok {
		t.Fatal("CorrectionByID should report absent")
	}

	// The blocking request's measured value is preserved unchanged and sits in
	// the window of its own planned initiation (T+0 -> W0), not in any
	// correction window.
	blockSample := findSample(t, res, offlinecorrection.SampleMeasured, "BLOCK-1")
	if blockSample.Value != secs(25) || blockSample.WindowIndex != 0 || !blockSample.PlannedAt.Equal(base) {
		t.Fatalf("blocker measured sample wrong: %+v", blockSample)
	}
	afterSample := findSample(t, res, offlinecorrection.SampleMeasured, "REQ-AFTER")
	if afterSample.Value != time.Second || afterSample.WindowIndex != 3 {
		t.Fatalf("post-block measured sample wrong: %+v", afterSample)
	}

	// Window aggregation by planned time.
	w0 := findWindow(t, res, 0)
	if w0.Total != 2 || w0.MeasuredCount != 1 || w0.CorrectionCount != 1 {
		t.Fatalf("W0 counts wrong: %+v", w0)
	}
	if w0.Sum != secs(45) || w0.Min != secs(20) || w0.Max != secs(25) {
		t.Fatalf("W0 stats wrong: sum=%s min=%s max=%s", w0.Sum, w0.Min, w0.Max)
	}
	if !reflect.DeepEqual(w0.BlockingRequestIDs, []string{"BLOCK-1"}) {
		t.Fatalf("W0 blocking ids = %v", w0.BlockingRequestIDs)
	}
	w1 := findWindow(t, res, 1)
	if w1.Total != 2 || w1.CorrectionCount != 2 || w1.Sum != secs(25) || w1.Min != secs(10) || w1.Max != secs(15) {
		t.Fatalf("W1 wrong: %+v", w1)
	}
	if got := w1.CorrectionIDs; !reflect.DeepEqual(got, []string{"CORR-c1-0002", "CORR-c1-0003"}) {
		t.Fatalf("W1 correction ids = %v", got)
	}
	w2 := findWindow(t, res, 2)
	if w2.Total != 1 || w2.CorrectionCount != 1 || w2.Sum != secs(5) {
		t.Fatalf("W2 wrong: %+v", w2)
	}
	w3 := findWindow(t, res, 3)
	if w3.Total != 1 || w3.MeasuredCount != 1 || w3.Sum != time.Second {
		t.Fatalf("W3 wrong: %+v", w3)
	}
	if len(res.Windows) != 4 {
		t.Fatalf("expected 4 contiguous windows, got %d", len(res.Windows))
	}

	// Overall latency distribution edges [5s,10s,20s] over values
	// {25(measured),1(measured),20,15,10,5(corrections)} -> counts [2,1,2,1].
	gotCounts := []int64{
		res.Overall.Bins[0].Count,
		res.Overall.Bins[1].Count,
		res.Overall.Bins[2].Count,
		res.Overall.Bins[3].Count,
	}
	if wantCounts := []int64{2, 1, 2, 1}; !reflect.DeepEqual(gotCounts, wantCounts) {
		t.Fatalf("overall latency counts = %v, want %v", gotCounts, wantCounts)
	}
	if res.Overall.Total != 6 {
		t.Fatalf("overall total = %d, want 6", res.Overall.Total)
	}
}

// TestLongStallSpanningTwoWindows is the required boundary scenario: a single
// stuck request's real occupation [T+8, T+14) crosses the T+10 window
// boundary and therefore spans exactly two 10s windows. The missed tick at
// T+9 lies in W0 while the unblock happens in W1; the correction must be
// assigned to W0 by its original planned time. Bucketing by unblock time
// would wrongly move every correction into W1.
func TestLongStallSpanningTwoWindowsBucketsByPlannedTime(t *testing.T) {
	in := offlinecorrection.Input{
		Config: offlinecorrection.Config{
			WindowSize:  10 * time.Second,
			WindowBase:  base,
			Horizon:     ts(20),
			LatencyBins: offlinecorrection.DefaultLatencyBins(),
		},
		Schedules: []offlinecorrection.ClientSchedule{{
			ClientID: "c",
			Origin:   base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}},
		}},
		Requests: []offlinecorrection.Request{
			{ID: "LONG-BLOCK", ClientID: "c", Start: ts(8), End: ts(14)},
			{ID: "RESUME-AT-END", ClientID: "c", Start: ts(14), End: ts(15)},
		},
	}
	res := mustCorrect(t, in)

	// Missed ticks strictly inside (8,14): 9,10,11,12,13 with delays
	// 5,4,3,2,1 seconds.
	wantDelay := map[int]time.Duration{
		9: secs(5), 10: secs(4), 11: secs(3), 12: secs(2), 13: secs(1),
	}
	if len(res.Corrections) != len(wantDelay) {
		t.Fatalf("corrections = %d, want %d: %+v", len(res.Corrections), len(wantDelay), res.Corrections)
	}
	byPlanned := make(map[int]offlinecorrection.Correction)
	for _, c := range res.Corrections {
		sec := int(c.PlannedAt.Sub(base) / time.Second)
		byPlanned[sec] = c
		if c.BlockingRequestID != "LONG-BLOCK" {
			t.Errorf("correction at %ds traces to %q, want LONG-BLOCK", sec, c.BlockingRequestID)
		}
	}
	for sec, delay := range wantDelay {
		c, ok := byPlanned[sec]
		if !ok {
			t.Errorf("missing correction for planned tick T+%d", sec)
			continue
		}
		if c.Delay != delay {
			t.Errorf("correction T+%d delay = %s, want %s", sec, c.Delay, delay)
		}
	}

	// The discriminating assertion: T+9 is before the W0/W1 boundary at T+10
	// but the unblock at T+14 is inside W1.
	c9 := byPlanned[9]
	if c9.WindowIndex != 0 {
		t.Fatalf("correction at planned T+9 window = %d, want 0 (planned-time bucketing)", c9.WindowIndex)
	}
	if w := res.WindowFor(ts(9)); w == nil || w.Index != 0 {
		t.Fatalf("WindowFor(T+9) = %v, want W0", w)
	}
	if w := res.WindowFor(ts(14)); w == nil || w.Index != 1 {
		t.Fatalf("WindowFor(unblock T+14) = %v, want W1", w)
	}
	if w := res.WindowFor(ts(10)); w == nil || w.Index != 1 {
		t.Fatalf("window boundary T+10 must belong to W1 [10,20), got %v", w)
	}

	w0 := findWindow(t, res, 0)
	if w0.CorrectionCount != 1 || w0.MeasuredCount != 1 || w0.Total != 2 {
		t.Fatalf("W0 should hold the blocker measured sample (planned T+8) and the T+9 correction; got %+v", w0)
	}
	if w0.Sum != secs(6)+secs(5) {
		t.Fatalf("W0 sum = %s, want 11s (blocker 6s + correction 5s)", w0.Sum)
	}
	w1 := findWindow(t, res, 1)
	// Four corrections at T+10..13 plus the RESUME-AT-END measured 1s sample.
	if w1.CorrectionCount != 4 || w1.MeasuredCount != 1 || w1.Total != 5 {
		t.Fatalf("W1 counts wrong: %+v", w1)
	}
	if w1.Sum != secs(4)+secs(3)+secs(2)+secs(1)+time.Second {
		t.Fatalf("W1 sum = %s, want 11s", w1.Sum)
	}
	if len(res.Windows) != 2 {
		t.Fatalf("the scenario must populate exactly the two spanned windows, got %d", len(res.Windows))
	}

	// The blocker's own measured latency is preserved as 6s in W0.
	b := findSample(t, res, offlinecorrection.SampleMeasured, "LONG-BLOCK")
	if b.Value != secs(6) || b.WindowIndex != 0 {
		t.Fatalf("blocker measured sample wrong: %+v", b)
	}
}

// TestIntervalChangeDoesNotResetOrigin verifies that a schedule interval
// change at logical T+25s only changes subsequent spacing: the cumulative
// origin is never reset and no tick is inserted at the change boundary.
func TestIntervalChangeDoesNotResetOrigin(t *testing.T) {
	sched := offlinecorrection.ClientSchedule{
		ClientID: "c",
		Origin:   base,
		Segments: []offlinecorrection.IntervalSegment{
			{Start: 0, Interval: 10 * time.Second},
			{Start: 25 * time.Second, Interval: 3 * time.Second},
		},
	}
	ticks, err := offlinecorrection.ReconstructPlan(sched, ts(44))
	if err != nil {
		t.Fatal(err)
	}
	wantPlan := []int{0, 10, 20, 30, 33, 36, 39, 42}
	if got := planSeconds(t, ticks); !reflect.DeepEqual(got, wantPlan) {
		t.Fatalf("interval-change plan mismatch:\n got %v\nwant %v", got, wantPlan)
	}

	in := offlinecorrection.Input{
		Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(44)},
		Schedules: []offlinecorrection.ClientSchedule{sched},
		Requests: []offlinecorrection.Request{
			// Blocker starts at the T+20 tick (old 10s cadence) and unblocks
			// at T+34, crossing the interval change at logical T+25.
			{ID: "B", ClientID: "c", Start: ts(20), End: ts(34)},
		},
	}
	res := mustCorrect(t, in)
	if len(res.Corrections) != 2 {
		t.Fatalf("expected corrections at T+30 (delay 4) and T+33 (delay 1), got %+v", res.Corrections)
	}
	want := []struct {
		at, delay int
		idx       int64
	}{
		{30, 4, 3},
		{33, 1, 3},
	}
	for i, w := range want {
		c := res.Corrections[i]
		if int(c.PlannedAt.Sub(base)/time.Second) != w.at || int(c.Delay/time.Second) != w.delay || c.WindowIndex != w.idx {
			t.Errorf("correction[%d] = at=%s delay=%s win=%d; want at=%d delay=%ds win=%d",
				i, c.PlannedAt, c.Delay, c.WindowIndex, w.at, w.delay, w.idx)
		}
	}
	for _, c := range res.Corrections {
		if c.PlannedAt.Equal(ts(25)) {
			t.Fatal("interval change boundary T+25 must not create a planned tick")
		}
	}
	// Blocker measured 14s stays in W2 (planned T+20).
	b := findSample(t, res, offlinecorrection.SampleMeasured, "B")
	if b.Value != secs(14) || b.WindowIndex != 2 {
		t.Fatalf("blocker sample wrong: %+v", b)
	}
	w3 := findWindow(t, res, 3)
	if w3.CorrectionCount != 2 || w3.Sum != secs(5) {
		t.Fatalf("W3 wrong: %+v", w3)
	}
}

// TestPauseSpanningTwoWindows verifies deliberate pauses suppress the ticks
// inside [Start,End), span two windows, and that pause end adopts the input
// agreed new origin (defaulting to End).
func TestPauseSpanningTwoWindows(t *testing.T) {
	t.Run("default-new-origin-equals-pause-end", func(t *testing.T) {
		sched := offlinecorrection.ClientSchedule{
			ClientID: "c",
			Origin:   base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}},
			// [T+12, T+25) spans W1=[10,20) and W2=[20,30).
			Pauses: []offlinecorrection.Pause{{Start: ts(12), End: ts(25)}},
		}
		in := offlinecorrection.Input{
			Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(34)},
			Schedules: []offlinecorrection.ClientSchedule{sched},
			Requests: []offlinecorrection.Request{
				{ID: "r0", ClientID: "c", Start: ts(0), End: ts(1)},
				{ID: "r1", ClientID: "c", Start: ts(5), End: ts(6)},
				{ID: "r2", ClientID: "c", Start: ts(10), End: ts(11)},
				{ID: "r3", ClientID: "c", Start: ts(25), End: ts(26)}, // first tick of new leg at pause End
				{ID: "r4", ClientID: "c", Start: ts(30), End: ts(31)},
			},
		}
		res := mustCorrect(t, in)

		wantPlan := []int{0, 5, 10, 25, 30}
		if got := planSeconds(t, res.Plans["c"]); !reflect.DeepEqual(got, wantPlan) {
			t.Fatalf("pause plan mismatch:\n got %v\nwant %v", got, wantPlan)
		}
		if len(res.Corrections) != 0 {
			t.Fatalf("a deliberate pause must not create occupation corrections: %+v", res.Corrections)
		}
		if res.Stats.Pauses != 1 || res.Stats.PauseSuppressedTicks != 2 {
			t.Fatalf("pause stats wrong: %+v (suppressed candidates T+15,T+20)", res.Stats)
		}
		w0 := findWindow(t, res, 0)
		if w0.MeasuredCount != 2 || w0.Sum != 2*time.Second {
			t.Fatalf("W0 wrong: %+v", w0)
		}
		w1 := findWindow(t, res, 1)
		if w1.MeasuredCount != 1 || w1.Sum != time.Second {
			t.Fatalf("W1 (pause start window) should only hold r2: %+v", w1)
		}
		w2 := findWindow(t, res, 2)
		if w2.MeasuredCount != 1 || !w2.Start.Equal(ts(20)) || !w2.End.Equal(ts(30)) {
			t.Fatalf("W2 should hold resume sample r3 at T+25: %+v", w2)
		}
		w3 := findWindow(t, res, 3)
		if w3.MeasuredCount != 1 || w3.Sum != time.Second {
			t.Fatalf("W3 should hold r4 at T+30: %+v", w3)
		}
	})

	t.Run("explicit-agreed-new-origin", func(t *testing.T) {
		sched := offlinecorrection.ClientSchedule{
			ClientID: "c",
			Origin:   base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}},
			Pauses: []offlinecorrection.Pause{{
				Start: ts(12), End: ts(25), NewOrigin: ts(27), Reason: "agreed-resume-point",
			}},
		}
		in := offlinecorrection.Input{
			Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(34)},
			Schedules: []offlinecorrection.ClientSchedule{sched},
			Requests: []offlinecorrection.Request{
				{ID: "r0", ClientID: "c", Start: ts(0), End: ts(1)},
				{ID: "r1", ClientID: "c", Start: ts(5), End: ts(6)},
				{ID: "r2", ClientID: "c", Start: ts(10), End: ts(11)},
				{ID: "r3", ClientID: "c", Start: ts(27), End: ts(28)}, // explicit new origin
				{ID: "r4", ClientID: "c", Start: ts(32), End: ts(33)},
			},
		}
		res := mustCorrect(t, in)
		wantPlan := []int{0, 5, 10, 27, 32}
		if got := planSeconds(t, res.Plans["c"]); !reflect.DeepEqual(got, wantPlan) {
			t.Fatalf("explicit-origin plan mismatch:\n got %v\nwant %v", got, wantPlan)
		}
		if len(res.Corrections) != 0 {
			t.Fatalf("unexpected corrections: %+v", res.Corrections)
		}
		w2 := findWindow(t, res, 2)
		if w2.MeasuredCount != 1 || w2.Total != 1 {
			t.Fatalf("W2 should hold only r3 at T+27: %+v", w2)
		}
		w3 := findWindow(t, res, 3)
		if w3.MeasuredCount != 1 {
			t.Fatalf("W3 should hold r4 at T+32: %+v", w3)
		}
	})
}

// TestPauseStartsAtOriginBoundary locks the half-open boundary convention:
// when a pause starts exactly at the client Origin, the origin tick itself is
// suppressed (the pause covers its inclusive Start), together with the other
// old-leg candidates inside [Start,End); the new leg starts at End.
func TestPauseStartsAtOriginBoundary(t *testing.T) {
	sched := offlinecorrection.ClientSchedule{
		ClientID: "c",
		Origin:   base,
		Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}},
		Pauses:   []offlinecorrection.Pause{{Start: base, End: ts(10)}}, // NewOrigin defaults to T+10
	}
	in := offlinecorrection.Input{
		Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(30)},
		Schedules: []offlinecorrection.ClientSchedule{sched},
		Requests: []offlinecorrection.Request{
			{ID: "resume-r", ClientID: "c", Start: ts(10), End: ts(11)},
		},
	}
	res := mustCorrect(t, in)
	wantPlan := []int{10, 15, 20, 25, 30}
	if got := planSeconds(t, res.Plans["c"]); !reflect.DeepEqual(got, wantPlan) {
		t.Fatalf("origin-boundary plan mismatch:\n got %v\nwant %v", got, wantPlan)
	}
	// Old-leg candidates at T+0 and T+5 fall inside [T+0,T+10); T+10 is the
	// exclusive End and becomes the first tick of the new leg.
	if res.Stats.PauseSuppressedTicks != 2 {
		t.Fatalf("suppressed = %d, want 2 (T+0 and T+5)", res.Stats.PauseSuppressedTicks)
	}
	if len(res.Corrections) != 0 {
		t.Fatalf("pause-only input must yield no corrections: %+v", res.Corrections)
	}
	w1 := findWindow(t, res, 1)
	if w1.MeasuredCount != 1 || w1.Sum != time.Second {
		t.Fatalf("resume request at T+10 must be window W1: %+v", w1)
	}
}

// TestBlockOverlappingPauseInterleaving is the interleaving case: one stuck
// request's occupation overlaps a deliberate pause. Planned moments inside
// the pause are suppressed without samples; planned moments before the pause
// and after the resume anchor but still inside the blocker's occupation each
// get corrections traced to the same blocker.
func TestBlockOverlappingPauseInterleaving(t *testing.T) {
	sched := offlinecorrection.ClientSchedule{
		ClientID: "c",
		Origin:   base,
		Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 2 * time.Second}},
		// Pause [T+10,T+16); default new origin = T+16.
		Pauses: []offlinecorrection.Pause{{Start: ts(10), End: ts(16)}},
	}
	in := offlinecorrection.Input{
		Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(20)},
		Schedules: []offlinecorrection.ClientSchedule{sched},
		Requests: []offlinecorrection.Request{
			// Blocker occupies [T+6, T+20), overlapping the pause.
			{ID: "X-BLOCK", ClientID: "c", Start: ts(6), End: ts(20)},
		},
	}
	res := mustCorrect(t, in)

	wantPlan := []int{0, 2, 4, 6, 8, 16, 18, 20}
	if got := planSeconds(t, res.Plans["c"]); !reflect.DeepEqual(got, wantPlan) {
		t.Fatalf("interleaving plan mismatch:\n got %v\nwant %v", got, wantPlan)
	}
	if res.Stats.PauseSuppressedTicks != 3 {
		t.Fatalf("suppressed = %d, want 3 (T+10,T+12,T+14)", res.Stats.PauseSuppressedTicks)
	}

	wantCorr := []struct {
		at    int
		delay int
		leg   int
	}{
		{8, 12, 0}, // T+8 before pause, blocked until T+20
		{16, 4, 1}, // first tick of resume leg at pause End, still occupied
		{18, 2, 1}, // next resume-leg tick
	}
	if len(res.Corrections) != len(wantCorr) {
		t.Fatalf("corrections = %d, want %d: %+v", len(res.Corrections), len(wantCorr), res.Corrections)
	}
	for i, w := range wantCorr {
		c := res.Corrections[i]
		if int(c.PlannedAt.Sub(base)/time.Second) != w.at || int(c.Delay/time.Second) != w.delay || c.Leg != w.leg {
			t.Errorf("corr[%d] = at=%d delay=%d leg=%d; want at=%d delay=%d leg=%d",
				i, int(c.PlannedAt.Sub(base)/time.Second), int(c.Delay/time.Second), c.Leg, w.at, w.delay, w.leg)
		}
		if c.BlockingRequestID != "X-BLOCK" {
			t.Errorf("corr[%d] not traced to X-BLOCK: %q", i, c.BlockingRequestID)
		}
	}
	for _, c := range res.Corrections {
		at := int(c.PlannedAt.Sub(base) / time.Second)
		if at == 10 || at == 12 || at == 14 {
			t.Errorf("pause-suppressed tick T+%d must not produce a correction", at)
		}
		if at == 20 {
			t.Error("tick exactly at blocker End must not produce a zero-delay correction")
		}
	}

	w0 := findWindow(t, res, 0)
	if w0.MeasuredCount != 1 || w0.CorrectionCount != 1 {
		t.Fatalf("W0 should hold blocker measured (T+6,14s) + correction T+8; got %+v", w0)
	}
	if w0.Sum != secs(14)+secs(12) {
		t.Fatalf("W0 sum = %s, want 26s", w0.Sum)
	}
	w1 := findWindow(t, res, 1)
	if w1.CorrectionCount != 2 || w1.MeasuredCount != 0 || w1.Sum != secs(6) {
		t.Fatalf("W1 should hold only resume-leg corrections T+16/T+18; got %+v", w1)
	}
	if !reflect.DeepEqual(w1.BlockingRequestIDs, []string{"X-BLOCK"}) {
		t.Fatalf("W1 trace ids = %v", w1.BlockingRequestIDs)
	}
}

// TestMultipleClientsIndependentAggregation exercises two clients with
// different origins and intervals in one run: corrections stay linked to
// their own client/blocker and windows aggregate across clients.
func TestMultipleClientsIndependentAggregation(t *testing.T) {
	in := offlinecorrection.Input{
		Config: offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(20)},
		Schedules: []offlinecorrection.ClientSchedule{
			{ClientID: "A", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}}},
			{ClientID: "B", Origin: ts(1), Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 3 * time.Second}}},
		},
		Requests: []offlinecorrection.Request{
			{ID: "A-BLK", ClientID: "A", Start: ts(0), End: ts(12)},
			{ID: "A-OK", ClientID: "A", Start: ts(15), End: ts(16)},
			{ID: "B-OK1", ClientID: "B", Start: ts(1), End: ts(2)},
			{ID: "B-BLK", ClientID: "B", Start: ts(4), End: ts(11)},
		},
	}
	res := mustCorrect(t, in)

	if len(res.Corrections) != 4 {
		t.Fatalf("total corrections = %d, want 4: %+v", len(res.Corrections), res.Corrections)
	}
	a := res.CorrectionsForRequest("A-BLK")
	if len(a) != 2 {
		t.Fatalf("A-BLK corrections = %d, want 2", len(a))
	}
	if got := []int{int(a[0].Delay / time.Second), int(a[1].Delay / time.Second)}; !reflect.DeepEqual(got, []int{7, 2}) {
		t.Fatalf("A delays = %v, want [7 2]", got)
	}
	b := res.CorrectionsForRequest("B-BLK")
	if len(b) != 2 {
		t.Fatalf("B-BLK corrections = %d, want 2", len(b))
	}
	if got := []int{int(b[0].Delay / time.Second), int(b[1].Delay / time.Second)}; !reflect.DeepEqual(got, []int{4, 1}) {
		t.Fatalf("B delays = %v, want [4 1]", got)
	}
	for _, c := range res.Corrections {
		wantClient := map[string]string{"A-BLK": "A", "B-BLK": "B"}[c.BlockingRequestID]
		if c.ClientID != wantClient {
			t.Errorf("correction %s client = %q, want %q", c.ID, c.ClientID, wantClient)
		}
	}
	if len(res.Plans) != 2 {
		t.Fatalf("plans map should have 2 clients, got %d", len(res.Plans))
	}

	w0 := findWindow(t, res, 0)
	// W0: A-BLK measured 12s (T+0), A corr 7s (T+5), B-OK1 1s (T+1),
	// B-BLK measured 7s (T+4), B corr 4s (T+7).
	if w0.Total != 5 || w0.MeasuredCount != 3 || w0.CorrectionCount != 2 {
		t.Fatalf("W0 counts wrong: %+v", w0)
	}
	if w0.Sum != secs(12)+secs(7)+time.Second+secs(7)+secs(4) {
		t.Fatalf("W0 sum = %s", w0.Sum)
	}
	if ids := w0.BlockingRequestIDs; !reflect.DeepEqual(ids, []string{"A-BLK", "B-BLK"}) {
		t.Fatalf("W0 blocking ids = %v, want [A-BLK B-BLK]", ids)
	}
	w1 := findWindow(t, res, 1)
	// W1: A corr 2s (T+10), A-OK measured 1s (T+15), B corr 1s (T+10).
	if w1.Total != 3 || w1.MeasuredCount != 1 || w1.CorrectionCount != 2 {
		t.Fatalf("W1 counts wrong: %+v", w1)
	}
	if w1.Sum != secs(2)+time.Second+time.Second {
		t.Fatalf("W1 sum = %s", w1.Sum)
	}
}

// TestWindowAlignmentAndNegativeIndex checks floor alignment for times before
// the window base and exact boundary alignment.
func TestWindowAlignmentAndNegativeIndex(t *testing.T) {
	base6 := time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC)
	in := offlinecorrection.Input{
		Config: offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base6, Horizon: base6},
		Schedules: []offlinecorrection.ClientSchedule{{
			ClientID: "c", Origin: base6,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}},
		}},
		Requests: []offlinecorrection.Request{{
			ID: "r-pre", ClientID: "c",
			Start:     base6.Add(-time.Second),
			End:       base6,
			PlannedAt: base6.Add(-time.Second),
		}},
	}
	res := mustCorrect(t, in)
	if len(res.Windows) != 1 || res.Windows[0].Index != -1 {
		t.Fatalf("expected single window index -1, got %+v", res.Windows)
	}
	w := res.Windows[0]
	if !w.Start.Equal(base6.Add(-10*time.Second)) || !w.End.Equal(base6) {
		t.Fatalf("negative window bounds wrong: %s..%s", w.Start, w.End)
	}
	if got := res.WindowFor(base6.Add(-5 * time.Second)); got == nil || got.Index != -1 {
		t.Fatalf("WindowFor(base-5s) = %v, want index -1", got)
	}
	if got := res.WindowFor(base6); got != nil {
		t.Fatalf("base itself belongs to empty W0 outside the occupied range; WindowFor should return nil, got %+v", got)
	}
	if s := findSample(t, res, offlinecorrection.SampleMeasured, "r-pre"); s.WindowIndex != -1 || s.Value != time.Second {
		t.Fatalf("pre-base sample wrong: %+v", s)
	}
}

// TestNoRequestsStillReturnsValidResult ensures a schedule-only input is a
// valid empty histogram rather than an error.
func TestNoRequestsStillReturnsValidResult(t *testing.T) {
	in := offlinecorrection.Input{
		Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(10)},
		Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 2 * time.Second}}}},
	}
	res := mustCorrect(t, in)
	if len(res.Windows) != 0 || len(res.Corrections) != 0 || res.Stats.MeasuredSamples != 0 {
		t.Fatalf("empty-run result wrong: %+v", res)
	}
	if res.Overall.Total != 0 {
		t.Fatalf("overall total should be 0, got %d", res.Overall.Total)
	}
	if len(res.Plans["c"]) != 6 { // 0,2,4,6,8,10 inclusive
		t.Fatalf("plan ticks = %d, want 6", len(res.Plans["c"]))
	}
}

// TestDeterministic runs the same rich input twice and requires identical
// results, including generated correction IDs and ordering.
func TestDeterministic(t *testing.T) {
	rich := func() offlinecorrection.Input {
		return offlinecorrection.Input{
			Config: offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(40)},
			Schedules: []offlinecorrection.ClientSchedule{
				{
					ClientID: "c1", Origin: base,
					Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}, {Start: 20 * time.Second, Interval: 2 * time.Second}},
					Pauses:   []offlinecorrection.Pause{{Start: ts(22), End: ts(26)}},
				},
				{ClientID: "c2", Origin: ts(2), Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 4 * time.Second}}},
			},
			Requests: []offlinecorrection.Request{
				{ID: "b1", ClientID: "c1", Start: ts(0), End: ts(18)},
				{ID: "b2", ClientID: "c1", Start: ts(27), End: ts(33)},
				{ID: "ok1", ClientID: "c2", Start: ts(2), End: ts(3)},
				{ID: "b3", ClientID: "c2", Start: ts(6), End: ts(17)},
			},
		}
	}
	r1 := mustCorrect(t, rich())
	r2 := mustCorrect(t, rich())
	if !reflect.DeepEqual(r1, r2) {
		t.Fatal("two runs of the same input produced different results")
	}
	// Sanity: the rich scenario actually produced corrections on both clients.
	if r1.Stats.CorrectionSamples == 0 || r1.Stats.CorrectionSamples != len(r1.Corrections) {
		t.Fatalf("rich scenario should yield corrections, stats=%+v", r1.Stats)
	}
}

// TestCorrectValidation is table-driven coverage of malformed inputs and
// defensive checks.
func TestCorrectValidation(t *testing.T) {
	goodSched := func() offlinecorrection.ClientSchedule {
		return offlinecorrection.ClientSchedule{
			ClientID: "c", Origin: base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}},
		}
	}
	tests := []struct {
		name string
		in   offlinecorrection.Input
		want string
	}{
		{
			name: "zero window size",
			in:   offlinecorrection.Input{Config: offlinecorrection.Config{WindowSize: 0}, Schedules: []offlinecorrection.ClientSchedule{goodSched()}},
			want: "WindowSize",
		},
		{
			name: "no schedules",
			in:   offlinecorrection.Input{Config: offlinecorrection.Config{WindowSize: time.Second}},
			want: "at least one ClientSchedule",
		},
		{
			name: "empty client id",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}}}},
			},
			want: "empty ClientID",
		},
		{
			name: "zero origin",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}}}},
			},
			want: "Origin is zero",
		},
		{
			name: "no segments",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base}},
			},
			want: "at least one IntervalSegment",
		},
		{
			name: "first segment start not zero",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: time.Second, Interval: time.Second}}}},
			},
			want: "first segment Start must be 0",
		},
		{
			name: "non positive interval",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 0}}}},
			},
			want: "non-positive Interval",
		},
		{
			name: "segment starts not increasing",
			in: offlinecorrection.Input{
				Config: offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{
					{Start: 0, Interval: time.Second},
					{Start: 2 * time.Second, Interval: time.Second},
					{Start: time.Second, Interval: time.Second},
				}}},
			},
			want: "strictly increasing",
		},
		{
			name: "duplicate client id",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{goodSched(), goodSched()},
			},
			want: "duplicate ClientID",
		},
		{
			name: "request unknown client",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{goodSched()},
				Requests:  []offlinecorrection.Request{{ID: "r", ClientID: "ghost", Start: base, End: base.Add(time.Second)}},
			},
			want: `unknown ClientID "ghost"`,
		},
		{
			name: "duplicate request id",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{goodSched()},
				Requests: []offlinecorrection.Request{
					{ID: "r", ClientID: "c", Start: ts(0), End: ts(1)},
					{ID: "r", ClientID: "c", Start: ts(2), End: ts(3)},
				},
			},
			want: `duplicate Request.ID "r"`,
		},
		{
			name: "request end before start",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{goodSched()},
				Requests:  []offlinecorrection.Request{{ID: "r", ClientID: "c", Start: ts(5), End: ts(4)}},
			},
			want: "ends",
		},
		{
			name: "overlapping requests",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{goodSched()},
				Requests: []offlinecorrection.Request{
					{ID: "r1", ClientID: "c", Start: ts(0), End: ts(10)},
					{ID: "r2", ClientID: "c", Start: ts(5), End: ts(6)},
				},
			},
			want: "overlapping real intervals",
		},
		{
			name: "pause reversed",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}}, Pauses: []offlinecorrection.Pause{{Start: ts(5), End: ts(4)}}}},
			},
			want: "empty or reversed",
		},
		{
			name: "pause new origin before end",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}}, Pauses: []offlinecorrection.Pause{{Start: ts(1), End: ts(5), NewOrigin: ts(4)}}}},
			},
			want: "NewOrigin is",
		},
		{
			name: "overlapping pauses",
			in: offlinecorrection.Input{
				Config: offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}}, Pauses: []offlinecorrection.Pause{
					{Start: ts(1), End: ts(5)},
					{Start: ts(4), End: ts(6)},
				}}},
			},
			want: "pauses overlap",
		},
		{
			name: "origin inside pause",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: ts(3), Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}}, Pauses: []offlinecorrection.Pause{{Start: ts(2), End: ts(5)}}}},
			},
			want: "Origin",
		},
		{
			name: "new origin inside another pause",
			in: offlinecorrection.Input{
				Config: offlinecorrection.Config{WindowSize: time.Second},
				Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}}, Pauses: []offlinecorrection.Pause{
					{Start: ts(1), End: ts(5), NewOrigin: ts(7)},
					{Start: ts(6), End: ts(9)},
				}}},
			},
			want: "NewOrigin",
		},
		{
			name: "duplicate latency edges",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second, LatencyBins: []time.Duration{time.Second, time.Second}},
				Schedules: []offlinecorrection.ClientSchedule{goodSched()},
			},
			want: "strictly increasing",
		},
		{
			name: "negative latency edge",
			in: offlinecorrection.Input{
				Config:    offlinecorrection.Config{WindowSize: time.Second, LatencyBins: []time.Duration{-time.Second}},
				Schedules: []offlinecorrection.ClientSchedule{goodSched()},
			},
			want: "positive",
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			_, err := offlinecorrection.Correct(tc.in)
			if err == nil {
				t.Fatalf("expected error containing %q, got nil", tc.want)
			}
			if !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("error %q does not contain %q", err.Error(), tc.want)
			}
		})
	}
}

// TestExplicitPlannedAtWindowing verifies that an input-provided original
// planned time is honored even when it differs from the real Start.
func TestExplicitPlannedAtWindowing(t *testing.T) {
	in := offlinecorrection.Input{
		Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(30)},
		Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}}}},
		Requests: []offlinecorrection.Request{
			// Real send drifted to T+12, but the original planned slot was T+0.
			{ID: "drifted", ClientID: "c", Start: ts(12), End: ts(13), PlannedAt: base},
		},
	}
	res := mustCorrect(t, in)
	s := findSample(t, res, offlinecorrection.SampleMeasured, "drifted")
	if s.WindowIndex != 0 || !s.PlannedAt.Equal(base) {
		t.Fatalf("explicit PlannedAt not honored: %+v", s)
	}
	w0 := findWindow(t, res, 0)
	if w0.MeasuredCount != 1 {
		t.Fatalf("drifted sample should be in W0 by explicit planned time: %+v", w0)
	}
	if len(res.Diagnostics) != 0 {
		t.Fatalf("explicit PlannedAt must not produce diagnostics: %+v", res.Diagnostics)
	}
}

// TestNearestPlannedTickDiagnostic exercises the fallback resolution path.
func TestNearestPlannedTickDiagnostic(t *testing.T) {
	in := offlinecorrection.Input{
		Config:    offlinecorrection.Config{WindowSize: 10 * time.Second, WindowBase: base, Horizon: ts(30)},
		Schedules: []offlinecorrection.ClientSchedule{{ClientID: "c", Origin: base, Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}}}},
		Requests: []offlinecorrection.Request{
			// Start T+6 is closest to planned tick T+5 (distance 1s).
			{ID: "fuzzy", ClientID: "c", Start: ts(6), End: ts(7)},
		},
	}
	res := mustCorrect(t, in)
	if len(res.Diagnostics) != 1 || res.Diagnostics[0].Code != offlinecorrection.DiagPlannedNearestMatch {
		t.Fatalf("expected one nearest-match diagnostic, got %+v", res.Diagnostics)
	}
	s := findSample(t, res, offlinecorrection.SampleMeasured, "fuzzy")
	if !s.PlannedAt.Equal(ts(5)) {
		t.Fatalf("expected nearest planned T+5, got %s", s.PlannedAt)
	}
}
