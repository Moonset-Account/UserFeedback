package caplru_test

import (
	"math/rand"
	"reflect"
	"testing"

	"caplru"
)

// ---------------------------------------------------------------------------
// Independent oracle: a direct per-capacity whole-object LRU simulation
// written from the problem statement. It is deliberately simple and is the
// reference used to validate the boundary-discovery partition. The library
// itself never uses this path.
// ---------------------------------------------------------------------------

type oracleEntry struct {
	key  string
	size int64
}

func oracleSignature(events []caplru.Event, capacity int64) caplru.Signature {
	var lru []oracleEntry // index 0 = LRU
	sig := caplru.Signature{Order: []string{}}

	indexOf := func(key string) int {
		for i := range lru {
			if lru[i].key == key {
				return i
			}
		}
		return -1
	}

	for _, e := range events {
		idx := indexOf(e.Key)
		hit := idx >= 0

		// Hit: remove the old version first.
		if hit {
			sig.Hits++
			lru = append(lru[:idx], lru[idx+1:]...)
		} else {
			// Miss: charge origin bytes at this access's current size.
			sig.OriginBytes += e.Size
		}

		// Single object that does not fit: bypass; its old version was
		// already removed on the hit path; other residents stay.
		if e.Size > capacity {
			continue
		}

		// Evict LRU prefix until the new version fits.
		for {
			var used int64
			for _, it := range lru {
				used += it.size
			}
			if used+e.Size <= capacity {
				break
			}
			lru = lru[1:]
		}
		lru = append(lru, oracleEntry{key: e.Key, size: e.Size})
	}

	sig.Order = make([]string, len(lru))
	for i, it := range lru {
		sig.Order[i] = it.key
	}
	return sig
}

// oracleRuns computes the brute-force minimum run-length partition by
// simulating every integer capacity in the domain.
func oracleRuns(events []caplru.Event, d caplru.Domain) []caplru.Interval {
	var runs []caplru.Interval
	start := d.Lo
	prev := oracleSignature(events, d.Lo)
	for c := d.Lo + 1; c <= d.Hi; c++ {
		cur := oracleSignature(events, c)
		if !reflect.DeepEqual(prev, cur) {
			runs = append(runs, caplru.Interval{Lo: start, Hi: c - 1, Sig: prev})
			start = c
			prev = cur
		}
	}
	runs = append(runs, caplru.Interval{Lo: start, Hi: d.Hi, Sig: prev})
	return runs
}

func assertSignature(t *testing.T, got caplru.Signature, want caplru.Signature) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("signature mismatch:\n got=%+v\nwant=%+v", got, want)
	}
}

// TestCanonicalExampleFullDomain pins the exact partition of the example
// from the statement: A(3), B(7), A(3). The last A is a hit at C=6, a miss
// on [7,9], and a hit again from C=10 onward.
func TestCanonicalExampleFullDomain(t *testing.T) {
	events := []caplru.Event{
		{Key: "A", Size: 3},
		{Key: "B", Size: 7},
		{Key: "A", Size: 3},
	}

	rep, err := caplru.AnalyzeDefault(events)
	if err != nil {
		t.Fatalf("AnalyzeDefault: %v", err)
	}

	want := []caplru.Interval{
		{Lo: 1, Hi: 2, Sig: caplru.Signature{Hits: 0, OriginBytes: 13, Order: []string{}}},
		{Lo: 3, Hi: 6, Sig: caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"A"}}},
		{Lo: 7, Hi: 9, Sig: caplru.Signature{Hits: 0, OriginBytes: 13, Order: []string{"A"}}},
		{Lo: 10, Hi: caplru.MaxCapacity, Sig: caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"B", "A"}}},
	}
	if got := rep.Intervals(); !reflect.DeepEqual(got, want) {
		t.Fatalf("partition mismatch:\n got=%#v\nwant=%#v", got, want)
	}

	// Narrative from the problem statement, checked as point queries.
	cases := []struct {
		c    int64
		want caplru.Signature
	}{
		{6, caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"A"}}},
		{7, caplru.Signature{Hits: 0, OriginBytes: 13, Order: []string{"A"}}},
		{8, caplru.Signature{Hits: 0, OriginBytes: 13, Order: []string{"A"}}},
		{9, caplru.Signature{Hits: 0, OriginBytes: 13, Order: []string{"A"}}},
		{10, caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"B", "A"}}},
		{caplru.MaxCapacity, caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"B", "A"}}},
	}
	for _, tc := range cases {
		got, err := rep.Query(tc.c)
		if err != nil {
			t.Fatalf("Query(%d): %v", tc.c, err)
		}
		assertSignature(t, got, tc.want)

		direct, err := caplru.ReplayAt(events, tc.c)
		if err != nil {
			t.Fatalf("ReplayAt(%d): %v", tc.c, err)
		}
		assertSignature(t, direct.Signature, tc.want)
	}
}

// TestCanonicalExampleStepHitTransition verifies the per-access hit flag of
// the final A through the streaming Replayer at capacities 6, 7 and 10.
func TestCanonicalExampleStepHitTransition(t *testing.T) {
	events := []caplru.Event{
		{Key: "A", Size: 3},
		{Key: "B", Size: 7},
		{Key: "A", Size: 3},
	}
	wantLastHit := map[int64]bool{6: true, 7: false, 8: false, 9: false, 10: true}
	for c, want := range wantLastHit {
		rp, err := caplru.NewReplayer(c)
		if err != nil {
			t.Fatalf("NewReplayer(%d): %v", c, err)
		}
		var lastHit bool
		for _, e := range events {
			lastHit, err = rp.Step(e)
			if err != nil {
				t.Fatalf("Step %+v at C=%d: %v", e, c, err)
			}
		}
		if lastHit != want {
			t.Errorf("C=%d: last A hit = %v, want %v", c, lastHit, want)
		}
	}
}

// TestSizeEqualityBoundary checks the exact-fit boundary s == C and the
// bypass boundary s == C+1 for a single object.
func TestSizeEqualityBoundary(t *testing.T) {
	events := []caplru.Event{{Key: "A", Size: 5}}
	d := caplru.Domain{Lo: 1, Hi: 10}
	rep, err := caplru.Analyze(events, d)
	if err != nil {
		t.Fatal(err)
	}
	want := []caplru.Interval{
		{Lo: 1, Hi: 4, Sig: caplru.Signature{Hits: 0, OriginBytes: 5, Order: []string{}}},
		{Lo: 5, Hi: 10, Sig: caplru.Signature{Hits: 0, OriginBytes: 5, Order: []string{"A"}}},
	}
	if got := rep.Intervals(); !reflect.DeepEqual(got, want) {
		t.Fatalf("equality boundary partition mismatch:\n got=%#v\nwant=%#v", got, want)
	}
	for _, c := range []int64{4, 5} {
		hit, err := caplru.NewReplayer(c)
		if err != nil {
			t.Fatal(err)
		}
		h, err := hit.Step(events[0])
		if err != nil {
			t.Fatal(err)
		}
		if h {
			t.Errorf("first access at C=%d must be a miss", c)
		}
	}
}

// TestBypassClearsOldVersionAndKeepsOthers exercises the rule: an oversized
// re-access is a hit (old version exists), removes that old version and is
// bypassed; other residents are retained; a later access to the cleared key
// is therefore a miss.
func TestBypassClearsOldVersionAndKeepsOthers(t *testing.T) {
	events := []caplru.Event{
		{Key: "A", Size: 3},   // miss, resident A(3)
		{Key: "B", Size: 2},   // miss, resident B(2); used 5
		{Key: "A", Size: 100}, // hit: remove A(3); 100 > C=10 -> bypass, A cleared
		{Key: "B", Size: 2},   // hit: B retained; reinsert B(2)
		{Key: "A", Size: 1},   // miss: A was cleared; insert A(1)
	}
	d := caplru.Domain{Lo: 1, Hi: 12}

	// Explicit expectations at C=10.
	got, err := caplru.ReplayAt(events, 10)
	if err != nil {
		t.Fatal(err)
	}
	want := caplru.Signature{
		Hits:        2,         // oversized A re-access + B re-access
		OriginBytes: 3 + 2 + 1, // first A, first B, final A miss
		Order:       []string{"B", "A"},
	}
	assertSignature(t, got.Signature, want)

	// Full exhaustive comparison against the brute-force oracle over the
	// whole small domain.
	rep, err := caplru.Analyze(events, d)
	if err != nil {
		t.Fatal(err)
	}
	if gotIntervals := rep.Intervals(); !reflect.DeepEqual(gotIntervals, oracleRuns(events, d)) {
		t.Fatalf("bypass sequence partition does not match brute force:\n got=%#v\nwant=%#v", gotIntervals, oracleRuns(events, d))
	}
}

// TestChangedSizeOnHitEvictsWithFreedOldSize verifies that the old version
// is removed before the new size drives eviction (A 3 -> 8 around B 4).
func TestChangedSizeOnHitEvictsWithFreedOldSize(t *testing.T) {
	events := []caplru.Event{
		{Key: "A", Size: 3},
		{Key: "B", Size: 4},
		{Key: "A", Size: 8}, // hit; old A(3) freed first
	}
	d := caplru.Domain{Lo: 1, Hi: 16}
	rep, err := caplru.Analyze(events, d)
	if err != nil {
		t.Fatal(err)
	}
	if got := rep.Intervals(); !reflect.DeepEqual(got, oracleRuns(events, d)) {
		t.Fatalf("changed-size partition mismatch:\n got=%#v\nwant=%#v", got, oracleRuns(events, d))
	}

	s10, err := rep.Query(10)
	if err != nil {
		t.Fatal(err)
	}
	assertSignature(t, s10, caplru.Signature{Hits: 1, OriginBytes: 7, Order: []string{"A"}})
	s12, err := rep.Query(12)
	if err != nil {
		t.Fatal(err)
	}
	assertSignature(t, s12, caplru.Signature{Hits: 1, OriginBytes: 7, Order: []string{"B", "A"}})
}

// TestEmptySequence covers the degenerate input: one interval over the whole
// domain with the zero signature.
func TestEmptySequence(t *testing.T) {
	rep, err := caplru.Analyze(nil, caplru.DefaultDomain())
	if err != nil {
		t.Fatal(err)
	}
	want := []caplru.Interval{{
		Lo: caplru.DefaultDomain().Lo, Hi: caplru.MaxCapacity,
		Sig: caplru.Signature{Hits: 0, OriginBytes: 0, Order: []string{}},
	}}
	if got := rep.Intervals(); !reflect.DeepEqual(got, want) {
		t.Fatalf("empty sequence partition mismatch:\n got=%#v\nwant=%#v", got, want)
	}
	q, err := rep.Query(123456789)
	if err != nil {
		t.Fatal(err)
	}
	if q.Hits != 0 || q.OriginBytes != 0 || len(q.Order) != 0 {
		t.Fatalf("unexpected empty-sequence query: %+v", q)
	}
}

// TestRandomizedAgainstBruteForce is the main correctness campaign: many
// synthetic sequences (up to five keys, small sizes that create dense
// boundaries) are partitioned over small domains and every capacity is
// compared with the independent per-capacity oracle. The partition must
// equal the brute-force run-length partition exactly (which also proves
// minimality), and Query/ReplayAt must agree at every capacity.
func TestRandomizedAgainstBruteForce(t *testing.T) {
	keys := []string{"A", "B", "C", "D", "E"}
	sizeChoices := []int64{0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15}

	for seed := int64(1); seed <= 400; seed++ {
		rng := rand.New(rand.NewSource(seed * 7919))
		nKeys := 1 + rng.Intn(len(keys))
		nEvents := 1 + rng.Intn(40)
		events := make([]caplru.Event, nEvents)
		for i := range events {
			key := keys[rng.Intn(nKeys)]
			var size int64
			if rng.Intn(3) == 0 {
				size = sizeChoices[rng.Intn(len(sizeChoices))]
			} else {
				size = int64(rng.Intn(16))
			}
			events[i] = caplru.Event{Key: key, Size: size}
		}

		hi := int64(8 + rng.Intn(42)) // [8, 49]
		lo := int64(1)
		if seed%17 == 0 {
			lo = 1 + int64(rng.Intn(4)) // occasionally a non-1 domain start
			if lo > hi-2 {
				lo = 1
			}
		}
		d := caplru.Domain{Lo: lo, Hi: hi}

		rep, err := caplru.Analyze(events, d)
		if err != nil {
			t.Fatalf("seed %d: Analyze: %v", seed, err)
		}
		gotIntervals := rep.Intervals()
		wantIntervals := oracleRuns(events, d)
		if !reflect.DeepEqual(gotIntervals, wantIntervals) {
			t.Fatalf("seed %d sequence=%v domain=%+v\npartition mismatch:\n got=%#v\nwant=%#v",
				seed, events, d, gotIntervals, wantIntervals)
		}

		// Every point query through the report must match the oracle.
		for c := d.Lo; c <= d.Hi; c++ {
			q, err := rep.Query(c)
			if err != nil {
				t.Fatalf("seed %d Query(%d): %v", seed, c, err)
			}
			want := oracleSignature(events, c)
			if !reflect.DeepEqual(q, want) {
				t.Fatalf("seed %d Query(%d) mismatch: got=%+v want=%+v seq=%v", seed, c, q, want, events)
			}
			direct, err := caplru.ReplayAt(events, c)
			if err != nil {
				t.Fatalf("seed %d ReplayAt(%d): %v", seed, c, err)
			}
			if !reflect.DeepEqual(direct.Signature, want) {
				t.Fatalf("seed %d ReplayAt(%d) mismatch: got=%+v want=%+v", seed, c, direct, want)
			}
		}

		// Adjacent returned intervals must genuinely differ (no redundant
		// segmentation survives the merge) and cover the domain contiguously.
		for i := 1; i < len(gotIntervals); i++ {
			if gotIntervals[i-1].Hi+1 != gotIntervals[i].Lo {
				t.Fatalf("seed %d: non-contiguous intervals at %d", seed, i)
			}
			if reflect.DeepEqual(gotIntervals[i-1].Sig, gotIntervals[i].Sig) {
				t.Fatalf("seed %d: adjacent intervals %d have equal signatures; merge is not minimal", seed, i)
			}
		}
		if gotIntervals[0].Lo != d.Lo || gotIntervals[len(gotIntervals)-1].Hi != d.Hi {
			t.Fatalf("seed %d: intervals do not cover %+v", seed, d)
		}
	}
}

// TestLargeSparseDomain exercises the mandated 2^40 range with sizes in the
// same magnitude: the boundary count stays small and point queries at the
// extremes agree with direct replay.
func TestLargeSparseDomain(t *testing.T) {
	const big = caplru.MaxCapacity // 2^40
	keys := []string{"A", "B", "C", "D", "E", "F", "G", "H", "I", "J"}
	events := make([]caplru.Event, 0, 220)
	// 20 cycles over ten keys with stable per-key sizes around 2^36..10*2^36.
	for round := 0; round < 20; round++ {
		for k, key := range keys {
			events = append(events, caplru.Event{
				Key:  key,
				Size: int64(k+1) * (1 << 36),
			})
		}
	}
	// A couple of objects at the very top of the range.
	events = append(events,
		caplru.Event{Key: "A", Size: big},
		caplru.Event{Key: "K", Size: big},
		caplru.Event{Key: "B", Size: 1 << 39},
	)

	rep, err := caplru.AnalyzeDefault(events)
	if err != nil {
		t.Fatal(err)
	}
	ivs := rep.Intervals()
	if len(ivs) > 64 {
		t.Fatalf("expected a small number of boundary intervals, got %d", len(ivs))
	}
	if ivs[0].Lo != 1 || ivs[len(ivs)-1].Hi != big {
		t.Fatalf("report does not cover [1, 2^40]: first=%+v last=%+v", ivs[0], ivs[len(ivs)-1])
	}

	sample := []int64{1, 2, 1 << 36, (1 << 36) - 1, 2 * (1 << 36), (1 << 39), big - 1, big}
	for _, c := range sample {
		q, err := rep.Query(c)
		if err != nil {
			t.Fatalf("Query(%d): %v", c, err)
		}
		direct, err := caplru.ReplayAt(events, c)
		if err != nil {
			t.Fatalf("ReplayAt(%d): %v", c, err)
		}
		if !reflect.DeepEqual(q, direct.Signature) {
			t.Fatalf("large-domain mismatch at C=%d: report=%+v direct=%+v", c, q, direct.Signature)
		}
	}
}

// TestReplayerMatchesReplayAt checks the streaming stateful entry point.
func TestReplayerMatchesReplayAt(t *testing.T) {
	rng := rand.New(rand.NewSource(424242))
	keys := []string{"A", "B", "C"}
	for trial := 0; trial < 100; trial++ {
		n := 1 + rng.Intn(30)
		events := make([]caplru.Event, n)
		for i := range events {
			events[i] = caplru.Event{Key: keys[rng.Intn(3)], Size: int64(rng.Intn(20)) + 1}
		}
		c := int64(1 + rng.Intn(25))
		rp, err := caplru.NewReplayer(c)
		if err != nil {
			t.Fatal(err)
		}
		for _, e := range events {
			if _, err := rp.Step(e); err != nil {
				t.Fatal(err)
			}
		}
		got := rp.Signature()
		want, err := caplru.ReplayAt(events, c)
		if err != nil {
			t.Fatal(err)
		}
		assertSignature(t, got, want.Signature)
	}
}

func BenchmarkAnalyzeCanonical(b *testing.B) {
	events := []caplru.Event{
		{Key: "A", Size: 3},
		{Key: "B", Size: 7},
		{Key: "A", Size: 3},
	}
	for i := 0; i < b.N; i++ {
		if _, err := caplru.AnalyzeDefault(events); err != nil {
			b.Fatal(err)
		}
	}
}

// BenchmarkAnalyzeRealisticProfile matches the task's data shape: ten keys,
// a long batch, but only a small set of recurring object sizes (so the true
// boundary count is far smaller than the 2^40 range).
func BenchmarkAnalyzeRealisticProfile(b *testing.B) {
	keys := []string{"A", "B", "C", "D", "E", "F", "G", "H", "I", "J"}
	sizePool := []int64{16, 64, 256, 1024, 4096}
	events := make([]caplru.Event, 2000)
	rng := rand.New(rand.NewSource(1))
	for i := range events {
		events[i] = caplru.Event{
			Key:  keys[rng.Intn(10)],
			Size: sizePool[rng.Intn(len(sizePool))],
		}
	}
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if _, err := caplru.AnalyzeDefault(events); err != nil {
			b.Fatal(err)
		}
	}
}

// BenchmarkAnalyzeDenseModerate is a stress profile with many distinct sizes;
// it is intentionally heavier than the task's "few actual boundaries"
// premise and guards against algorithmic regressions.
func BenchmarkAnalyzeDenseModerate(b *testing.B) {
	keys := []string{"A", "B", "C", "D", "E", "F", "G", "H", "I", "J"}
	events := make([]caplru.Event, 300)
	rng := rand.New(rand.NewSource(1))
	for i := range events {
		events[i] = caplru.Event{Key: keys[rng.Intn(10)], Size: int64(rng.Intn(200)) + 1}
	}
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if _, err := caplru.AnalyzeDefault(events); err != nil {
			b.Fatal(err)
		}
	}
}
