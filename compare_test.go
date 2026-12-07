package disccompare_test

import (
	"errors"
	"reflect"
	"testing"

	disccompare "disccompare"
)

func s(l, r int64) disccompare.Sample {
	return disccompare.Sample{Left: l, Right: r}
}

func mustCompare(t *testing.T, a, b disccompare.Reading, opts ...disccompare.Options) *disccompare.Report {
	t.Helper()
	var (
		rep *disccompare.Report
		err error
	)
	if len(opts) == 0 {
		rep, err = disccompare.Compare(a, b)
	} else {
		rep, err = disccompare.CompareWithOptions(a, b, opts[0])
	}
	if err != nil {
		t.Fatalf("Compare returned error: %v", err)
	}
	return rep
}

func evaluationByDelta(t *testing.T, rep *disccompare.Report, delta int) disccompare.Evaluation {
	t.Helper()
	for _, ev := range rep.Evaluations {
		if ev.Delta == delta {
			return ev
		}
	}
	t.Fatalf("evaluation for delta %d not found in %d evaluations", delta, len(rep.Evaluations))
	return disccompare.Evaluation{}
}

func TestBasicGlobalOffsetAndCrossTrackInterval(t *testing.T) {
	a := disccompare.Reading{
		ID:          "drive-A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 1},
		Tracks: []disccompare.Track{
			{
				ID:      "track-1",
				Samples: []disccompare.Sample{s(1, 10), s(2, 20), s(0, 0), s(4, 40)},
			},
			{
				ID:      "track-2",
				Samples: []disccompare.Sample{s(5, 50), s(6, 60), s(7, 70)},
			},
		},
	}

	// Delta 2 aligns A flat positions 2..6 with B flat positions 0..4.
	// The run crosses A's track boundary at flat 4 and B's at flat 2.
	b := disccompare.Reading{
		ID:          "drive-B",
		OffsetRange: disccompare.OffsetRange{Min: 2, Max: 3},
		Tracks: []disccompare.Track{
			{ID: "track-1", Samples: []disccompare.Sample{s(0, 0), s(4, 40)}},
			{ID: "track-2", Samples: []disccompare.Sample{s(5, 50), s(6, 60), s(7, 70)}},
		},
	}

	rep := mustCompare(t, a, b)

	wantRange := disccompare.Interval{Start: 1, End: 4}
	if got := rep.FeasibleDeltaRange; got != wantRange {
		t.Fatalf("feasible delta range = %+v, want half-open %+v", got, wantRange)
	}
	if got := disccompare.CompatibleDeltas(rep); !reflect.DeepEqual(got, []int{2}) {
		t.Fatalf("compatible deltas = %v, want [2]", got)
	}
	if len(rep.Evaluations) != 3 {
		t.Fatalf("evaluations = %d, want 3: %+v", len(rep.Evaluations), rep.Evaluations)
	}

	ev := evaluationByDelta(t, rep, 2)
	if ev.Status != disccompare.StatusCompatible {
		t.Fatalf("delta 2 status = %q, want compatible", ev.Status)
	}
	if ev.OffsetA != 0 || ev.OffsetB != 2 {
		t.Fatalf("representative placement = A%d B%d, want A0 B2", ev.OffsetA, ev.OffsetB)
	}
	if ev.ComparableSamples != 5 || ev.MatchedSamples != 5 {
		t.Fatalf("counts comparable=%d matched=%d, want 5/5", ev.ComparableSamples, ev.MatchedSamples)
	}
	if len(ev.MatchIntervals) != 1 {
		t.Fatalf("match intervals = %d, want 1: %+v", len(ev.MatchIntervals), ev.MatchIntervals)
	}
	mi := ev.MatchIntervals[0]
	if mi.Disc != (disccompare.Interval{Start: 2, End: 7}) {
		t.Fatalf("disc interval = %+v, want [2,7)", mi.Disc)
	}
	if mi.A.Flat != (disccompare.Interval{Start: 2, End: 7}) {
		t.Fatalf("A flat interval = %+v, want [2,7)", mi.A.Flat)
	}
	if mi.B.Flat != (disccompare.Interval{Start: 0, End: 5}) {
		t.Fatalf("B flat interval = %+v, want [0,5)", mi.B.Flat)
	}

	wantAParts := []disccompare.TrackSpan{
		{TrackIndex: 0, TrackID: "track-1", Local: disccompare.Interval{Start: 2, End: 4}},
		{TrackIndex: 1, TrackID: "track-2", Local: disccompare.Interval{Start: 0, End: 3}},
	}
	if !reflect.DeepEqual(mi.A.Parts, wantAParts) {
		t.Fatalf("A parts = %+v, want %+v", mi.A.Parts, wantAParts)
	}
	wantBParts := []disccompare.TrackSpan{
		{TrackIndex: 0, TrackID: "track-1", Local: disccompare.Interval{Start: 0, End: 2}},
		{TrackIndex: 1, TrackID: "track-2", Local: disccompare.Interval{Start: 0, End: 3}},
	}
	if !reflect.DeepEqual(mi.B.Parts, wantBParts) {
		t.Fatalf("B parts = %+v, want %+v", mi.B.Parts, wantBParts)
	}

	// The first matched pair is a real silence reading and must count.
	if mi.A.Parts[0].Local.Start != 2 {
		t.Fatalf("silence position not represented as expected")
	}

	// Deltas 1 and 3 are the nearby shifts and must be rejected with evidence.
	for _, delta := range []int{1, 3} {
		bad := evaluationByDelta(t, rep, delta)
		if bad.Status != disccompare.StatusContradiction {
			t.Fatalf("delta %d status = %q, want contradiction", delta, bad.Status)
		}
		if bad.ConflictCount == 0 {
			t.Fatalf("delta %d has no contradiction evidence", delta)
		}
		if len(bad.Conflicts) != 1 {
			t.Fatalf("delta %d retained conflicts = %d, want first only", delta, len(bad.Conflicts))
		}
	}
	if len(rep.Contradictions) != 2 {
		t.Fatalf("report contradictions = %d, want 2", len(rep.Contradictions))
	}
	if rep.Contradictions[0].Delta != 1 || rep.Contradictions[1].Delta != 3 {
		t.Fatalf("contradiction deltas = [%d,%d], want [1,3]",
			rep.Contradictions[0].Delta, rep.Contradictions[1].Delta)
	}
}

func TestOffsetSignAndDiscCoordinates(t *testing.T) {
	a := disccompare.Reading{
		ID:          "A",
		OffsetRange: disccompare.OffsetRange{Min: 10, Max: 12},
		Tracks: []disccompare.Track{{
			ID:      "disc-track",
			Samples: []disccompare.Sample{s(9, 9), s(8, 8), s(7, 7)},
		}},
	}
	b := disccompare.Reading{
		ID:          "B",
		OffsetRange: disccompare.OffsetRange{Min: 12, Max: 14},
		Tracks: []disccompare.Track{{
			ID:      "disc-track",
			Samples: []disccompare.Sample{s(7, 7)},
		}},
	}

	rep := mustCompare(t, a, b)
	if got := disccompare.CompatibleDeltas(rep); !reflect.DeepEqual(got, []int{2}) {
		t.Fatalf("compatible deltas = %v, want [2]", got)
	}
	ev := rep.Compatible[0]
	if ev.OffsetA != 10 || ev.OffsetB != 12 {
		t.Fatalf("representative placement = %d/%d, want min feasible 10/12", ev.OffsetA, ev.OffsetB)
	}
	if ev.OffsetARange != (disccompare.Interval{Start: 10, End: 13}) {
		t.Fatalf("feasible OffsetA range = %+v, want [10,13)", ev.OffsetARange)
	}
	mi := ev.MatchIntervals[0]
	if mi.Disc != (disccompare.Interval{Start: 12, End: 13}) {
		t.Fatalf("disc interval = %+v, want [12,13)", mi.Disc)
	}
	if got := mi.DiscIntervalForOffsetA(12); got != (disccompare.Interval{Start: 14, End: 15}) {
		t.Fatalf("disc interval for OffsetA=12 = %+v, want [14,15)", got)
	}
	if mi.A.Flat != (disccompare.Interval{Start: 2, End: 3}) ||
		mi.B.Flat != (disccompare.Interval{Start: 0, End: 1}) {
		t.Fatalf("source intervals A=%+v B=%+v", mi.A.Flat, mi.B.Flat)
	}
}

func TestAllPeriodicSilenceDeltasAreCompatible(t *testing.T) {
	zeros := []disccompare.Sample{s(0, 0), s(0, 0), s(0, 0), s(0, 0), s(0, 0), s(0, 0)}
	a := disccompare.Reading{
		ID:          "A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 2},
		Tracks:      []disccompare.Track{{ID: "t", Samples: zeros}},
	}
	b := disccompare.Reading{
		ID:          "B",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 2},
		Tracks:      []disccompare.Track{{ID: "t", Samples: zeros[:4]}},
	}

	rep := mustCompare(t, a, b)
	wantDeltas := []int{-2, -1, 0, 1, 2}
	if got := disccompare.CompatibleDeltas(rep); !reflect.DeepEqual(got, wantDeltas) {
		t.Fatalf("compatible deltas = %v, want %v", got, wantDeltas)
	}

	wantLengths := map[int]int{-2: 2, -1: 3, 0: 4, 1: 4, 2: 4}
	for _, ev := range rep.Compatible {
		if ev.MatchedSamples != wantLengths[ev.Delta] {
			t.Fatalf("delta %d matched = %d, want %d", ev.Delta, ev.MatchedSamples, wantLengths[ev.Delta])
		}
		if len(ev.MatchIntervals) != 1 || ev.MatchIntervals[0].A.Flat.Length() != wantLengths[ev.Delta] {
			t.Fatalf("delta %d intervals = %+v", ev.Delta, ev.MatchIntervals)
		}
	}
}

func TestSilenceAndChannelPairingAreSignificant(t *testing.T) {
	// (0,0) is a real reading and must match.
	silentA := disccompare.Reading{
		ID:          "silent-A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks: []disccompare.Track{{
			ID:      "t",
			Samples: []disccompare.Sample{s(0, 0), s(0, 0), s(1, 1)},
		}},
	}
	silentB := silentA
	rep := mustCompare(t, silentA, silentB)
	if len(rep.Compatible) != 1 || rep.Compatible[0].MatchedSamples != 3 {
		t.Fatalf("silence comparison = %+v", rep.Compatible)
	}

	// Swapping L/R changes the paired sample even though the same integer
	// channel values are present.
	swapped := disccompare.Reading{
		ID:          "swapped",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks: []disccompare.Track{{
			ID:      "t",
			Samples: []disccompare.Sample{s(9, 1), s(8, 2)},
		}},
	}
	original := disccompare.Reading{
		ID:          "original",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks: []disccompare.Track{{
			ID:      "t",
			Samples: []disccompare.Sample{s(1, 9), s(2, 8)},
		}},
	}
	rep = mustCompare(t, original, swapped)
	if len(rep.Compatible) != 0 {
		t.Fatalf("channel-swapped reading should not be compatible: %+v", rep.Compatible)
	}
	ev := evaluationByDelta(t, rep, 0)
	if ev.ConflictCount != 2 {
		t.Fatalf("conflict count = %d, want 2", ev.ConflictCount)
	}
	if ev.Conflicts[0].AValue != s(1, 9) || ev.Conflicts[0].BValue != s(9, 1) {
		t.Fatalf("unexpected conflict values: A=%+v B=%+v", ev.Conflicts[0].AValue, ev.Conflicts[0].BValue)
	}

	interleaved, err := disccompare.InterleavedToStereo([]int64{1, 2, 3, 4})
	if err != nil {
		t.Fatal(err)
	}
	if want := []disccompare.Sample{s(1, 2), s(3, 4)}; !reflect.DeepEqual(interleaved, want) {
		t.Fatalf("InterleavedToStereo = %+v, want %+v", interleaved, want)
	}
	if _, err := disccompare.InterleavedToStereo([]int64{1, 2, 3}); err == nil {
		t.Fatal("odd interleaved data should fail")
	}
}

func TestUnreadableIntervalsSplitEvidence(t *testing.T) {
	seq := []disccompare.Sample{
		s(1, 101), s(2, 102), s(3, 103), s(4, 104),
		s(5, 105), s(6, 106), s(7, 107), s(8, 108),
	}
	a := disccompare.Reading{
		ID:          "A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks: []disccompare.Track{{
			ID:      "t",
			Samples: seq,
			// Unsorted/overlapping intervals normalize to [2,5).
			Unreadable: []disccompare.Interval{{Start: 3, End: 5}, {Start: 2, End: 4}},
		}},
	}
	b := disccompare.Reading{
		ID:          "B",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks: []disccompare.Track{{
			ID:         "t",
			Samples:    seq,
			Unreadable: []disccompare.Interval{{Start: 6, End: 7}},
		}},
	}

	rep := mustCompare(t, a, b)
	if len(rep.Compatible) != 1 {
		t.Fatalf("expected one compatible delta, report=%+v", rep)
	}
	ev := rep.Compatible[0]
	if ev.ComparableSamples != 4 || ev.MatchedSamples != 4 {
		t.Fatalf("counts=%d/%d, want 4/4", ev.ComparableSamples, ev.MatchedSamples)
	}
	want := []disccompare.Interval{{Start: 0, End: 2}, {Start: 5, End: 6}, {Start: 7, End: 8}}
	got := make([]disccompare.Interval, 0, len(ev.MatchIntervals))
	for _, mi := range ev.MatchIntervals {
		got = append(got, mi.A.Flat)
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("match intervals = %+v, want %+v", got, want)
	}
}

func TestNoOverlapAndNoImplicitZeroPadding(t *testing.T) {
	a := disccompare.Reading{
		ID:          "A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks:      []disccompare.Track{{ID: "t", Samples: []disccompare.Sample{s(1, 1), s(2, 2)}}},
	}
	b := disccompare.Reading{
		ID:          "B",
		OffsetRange: disccompare.OffsetRange{Min: 5, Max: 5},
		Tracks:      []disccompare.Track{{ID: "t", Samples: []disccompare.Sample{s(1, 1)}}},
	}

	rep := mustCompare(t, a, b)
	if rep.FeasibleDeltaRange != (disccompare.Interval{Start: 5, End: 6}) {
		t.Fatalf("range = %+v", rep.FeasibleDeltaRange)
	}
	if len(rep.Evaluations) != 0 || len(rep.Compatible) != 0 {
		t.Fatalf("non-overlapping shift must not be evidence-compatible: %+v", rep)
	}

	// A one-sample overlap at d=1 compares only A[1] with B[0]; positions
	// outside the actual slices are not zero-padded into the result.
	a2 := disccompare.Reading{
		ID:          "A2",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks:      []disccompare.Track{{ID: "t", Samples: []disccompare.Sample{s(1, 1), s(2, 2)}}},
	}
	b2 := disccompare.Reading{
		ID:          "B2",
		OffsetRange: disccompare.OffsetRange{Min: 1, Max: 1},
		Tracks:      []disccompare.Track{{ID: "t", Samples: []disccompare.Sample{s(2, 2), s(3, 3)}}},
	}
	rep2 := mustCompare(t, a2, b2)
	if got := disccompare.CompatibleDeltas(rep2); !reflect.DeepEqual(got, []int{1}) {
		t.Fatalf("deltas = %v, want [1]", got)
	}
	ev := rep2.Compatible[0]
	if ev.MatchedSamples != 1 || len(ev.MatchIntervals) != 1 {
		t.Fatalf("expected one actual overlapping match, got %+v", ev)
	}
	mi := ev.MatchIntervals[0]
	if mi.A.Flat != (disccompare.Interval{Start: 1, End: 2}) ||
		mi.B.Flat != (disccompare.Interval{Start: 0, End: 1}) ||
		mi.Disc != (disccompare.Interval{Start: 1, End: 2}) {
		t.Fatalf("unexpected aligned interval %+v", mi)
	}
}

func TestGlobalDeltaContradictionLocatesTwoReadSegments(t *testing.T) {
	// The same concatenated read is used for both devices. d=0 is the global
	// alignment supported by the whole disc. At d=1 the repeated X motif near
	// the track boundary gives a short local match, but an earlier pair
	// contradicts the shared one-offset hypothesis.
	sequence := []disccompare.Sample{
		s(1, 10), s(2, 20), s(3, 30), s(4, 40),
		s(7, 70), s(7, 70), s(7, 70),
		s(8, 80), s(9, 90), s(10, 100),
	}
	a := disccompare.Reading{
		ID:          "drive-A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks: []disccompare.Track{
			{ID: "track-1", Samples: sequence[:5]},
			{ID: "track-2", Samples: sequence[5:]},
		},
	}
	b := disccompare.Reading{
		ID:          "drive-B",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 1},
		Tracks: []disccompare.Track{
			{ID: "track-1", Samples: sequence[:5]},
			{ID: "track-2", Samples: sequence[5:]},
		},
	}

	rep := mustCompare(t, a, b)
	if got := disccompare.CompatibleDeltas(rep); !reflect.DeepEqual(got, []int{0}) {
		t.Fatalf("global compatible deltas = %v, want [0]", got)
	}

	d1 := evaluationByDelta(t, rep, 1)
	if d1.Status != disccompare.StatusContradiction || d1.ConflictCount == 0 {
		t.Fatalf("d1 evaluation = %+v", d1)
	}
	if len(d1.MatchIntervals) != 1 {
		t.Fatalf("local motif matches = %d, want 1: %+v", len(d1.MatchIntervals), d1.MatchIntervals)
	}
	local := d1.MatchIntervals[0]
	if local.A.Flat != (disccompare.Interval{Start: 5, End: 7}) ||
		local.B.Flat != (disccompare.Interval{Start: 4, End: 6}) {
		t.Fatalf("local motif interval A=%+v B=%+v", local.A.Flat, local.B.Flat)
	}
	// In B the two-sample local run crosses the track boundary at flat 5.
	if len(local.B.Parts) != 2 ||
		local.B.Parts[0] != (disccompare.TrackSpan{TrackIndex: 0, TrackID: "track-1", Local: disccompare.Interval{Start: 4, End: 5}}) ||
		local.B.Parts[1] != (disccompare.TrackSpan{TrackIndex: 1, TrackID: "track-2", Local: disccompare.Interval{Start: 0, End: 1}}) {
		t.Fatalf("local cross-boundary B parts = %+v", local.B.Parts)
	}

	cf := d1.Conflicts[0]
	if cf.Delta != 1 || cf.AtA != 1 || cf.AtB != 0 {
		t.Fatalf("conflict position = delta%d A%d B%d", cf.Delta, cf.AtA, cf.AtB)
	}
	if cf.A != (disccompare.SampleRef{ReadingID: "drive-A", TrackIndex: 0, TrackID: "track-1", FlatIndex: 1, LocalIndex: 1}) {
		t.Fatalf("A ref = %+v", cf.A)
	}
	if cf.B != (disccompare.SampleRef{ReadingID: "drive-B", TrackIndex: 0, TrackID: "track-1", FlatIndex: 0, LocalIndex: 0}) {
		t.Fatalf("B ref = %+v", cf.B)
	}
	if cf.AValue != s(2, 20) || cf.BValue != s(1, 10) {
		t.Fatalf("conflict values = A%+v B%+v", cf.AValue, cf.BValue)
	}
	wantWindowA := sequence[1:6]
	if !reflect.DeepEqual(cf.WindowA.Samples, wantWindowA) {
		t.Fatalf("WindowA samples = %+v, want %+v", cf.WindowA.Samples, wantWindowA)
	}
	wantWindowB := sequence[0:5]
	if !reflect.DeepEqual(cf.WindowB.Samples, wantWindowB) {
		t.Fatalf("WindowB samples = %+v, want %+v", cf.WindowB.Samples, wantWindowB)
	}
	if len(cf.WindowA.Parts) != 2 || len(cf.WindowB.Parts) != 1 {
		t.Fatalf("window parts A=%+v B=%+v", cf.WindowA.Parts, cf.WindowB.Parts)
	}
	if len(rep.Contradictions) != 1 || rep.Contradictions[0].Delta != 1 {
		t.Fatalf("report contradictions = %+v", rep.Contradictions)
	}
}

func TestConflictLimitsAndAllConflicts(t *testing.T) {
	a := disccompare.Reading{
		ID:          "A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks:      []disccompare.Track{{ID: "t", Samples: []disccompare.Sample{s(1, 1), s(2, 2), s(3, 3), s(4, 4)}}},
	}
	b := disccompare.Reading{
		ID:          "B",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks:      []disccompare.Track{{ID: "t", Samples: []disccompare.Sample{s(9, 9), s(8, 8), s(7, 7), s(6, 6)}}},
	}

	rep := mustCompare(t, a, b, disccompare.Options{ConflictContext: 0, ConflictLimit: 2})
	ev := evaluationByDelta(t, rep, 0)
	if ev.ConflictCount != 4 {
		t.Fatalf("ConflictCount = %d, want 4", ev.ConflictCount)
	}
	if len(ev.Conflicts) != 2 {
		t.Fatalf("retained conflicts = %d, want 2", len(ev.Conflicts))
	}
	for _, cf := range ev.Conflicts {
		if len(cf.WindowA.Samples) != 1 || len(cf.WindowB.Samples) != 1 {
			t.Fatalf("context-zero window should contain one pair: %+v", cf)
		}
	}

	all, err := disccompare.FindConflicts(a, b, 0, 2, 0)
	if err != nil {
		t.Fatal(err)
	}
	if len(all) != 4 {
		t.Fatalf("FindConflicts returned %d, want 4", len(all))
	}
}

func TestInvalidInputs(t *testing.T) {
	badRange := disccompare.Reading{OffsetRange: disccompare.OffsetRange{Min: 2, Max: 1}}
	if _, err := disccompare.Compare(badRange, disccompare.Reading{}); !errors.Is(err, disccompare.ErrInvalidOffsetRange) {
		t.Fatalf("error = %v, want ErrInvalidOffsetRange", err)
	}
	good := disccompare.Reading{OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0}}
	if _, err := disccompare.CompareWithOptions(good, good, disccompare.Options{ConflictContext: -1}); !errors.Is(err, disccompare.ErrInvalidOptions) {
		t.Fatalf("options error = %v, want ErrInvalidOptions", err)
	}
}

func TestIntervalHelpers(t *testing.T) {
	in := disccompare.Interval{Start: 2, End: 5}
	if !in.Contains(2) || !in.Contains(4) || in.Contains(5) || in.Length() != 3 {
		t.Fatalf("interval helpers failed for %+v", in)
	}
	if got, ok := in.Intersect(disccompare.Interval{Start: 4, End: 8}); !ok || got != (disccompare.Interval{Start: 4, End: 5}) {
		t.Fatalf("intersection = %+v,%v", got, ok)
	}
	if _, ok := in.Intersect(disccompare.Interval{Start: 5, End: 9}); ok {
		t.Fatal("adjacent half-open intervals must not intersect")
	}
}
