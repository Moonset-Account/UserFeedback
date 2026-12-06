package window_test

import (
	"math/big"
	"math/rand"
	"testing"

	"quantilewindow/window"
)

func rat(x int64) *big.Rat { return big.NewRat(x, 1) }

func ratf(s string) *big.Rat {
	r, ok := new(big.Rat).SetString(s)
	if !ok {
		panic("bad test rational: " + s)
	}
	return r
}

func up(id window.SampleID, rev window.Revision, t int64, v *big.Rat) window.Record {
	return window.Record{ID: id, Revision: rev, EventTime: t, Op: window.Upsert, Value: v}
}

func wd(id window.SampleID, rev window.Revision, t int64) window.Record {
	return window.Record{ID: id, Revision: rev, EventTime: t, Op: window.Withdraw}
}

// chk wraps a test handle so the multi-value Ingest result can be consumed in
// a single expression. ingest fails the test on error and returns the bool.
type chk struct{ t *testing.T }

func (c chk) ingest(op *window.Operator, key string, r window.Record) bool {
	c.t.Helper()
	applied, err := op.Ingest(key, r)
	if err != nil {
		c.t.Fatalf("unexpected ingest error: %v", err)
	}
	return applied
}

func mustQuery(t *testing.T, op *window.Operator, key string, q *big.Rat) *window.QuantileResult {
	t.Helper()
	res, err := op.Query(key, q)
	if err != nil {
		t.Fatalf("query q=%s: %v", q.RatString(), err)
	}
	return res
}

// TestBasicQuantileInterpolation checks the two bracketing raw samples and the
// exact interpolated score on a hand-computed four-sample window.
func TestBasicQuantileInterpolation(t *testing.T) {
	c := chk{t}
	op := window.New(100)
	const p = "p"
	// Deliberately ingest out of (value and event-time) order.
	c.ingest(op, p, up(3, 1, 30, rat(40)))
	c.ingest(op, p, up(1, 1, 10, rat(10)))
	c.ingest(op, p, up(4, 1, 40, rat(40)))
	c.ingest(op, p, up(2, 1, 20, rat(20)))
	op.AdvanceWatermark(p, 50) // window [-50, 50): everything retained

	// Sorted by (value,id): (1,10) (2,20) (3,40) (4,40), n=4.
	res := mustQuery(t, op, p, rat(0))
	if res.Lo.ID != 1 || res.Hi.ID != 1 || res.Score.Cmp(rat(10)) != 0 || res.LoRank != 0 || res.HiRank != 0 {
		t.Fatalf("q=0 got lo=%d hi=%d score=%s ranks=%d/%d", res.Lo.ID, res.Hi.ID, res.Score, res.LoRank, res.HiRank)
	}

	res = mustQuery(t, op, p, rat(1))
	if res.Lo.ID != 4 || res.Hi.ID != 4 || res.Score.Cmp(rat(40)) != 0 {
		t.Fatalf("q=1 got lo=%d hi=%d score=%s", res.Lo.ID, res.Hi.ID, res.Score)
	}

	// q=1/2 -> rank 3/2 = 1.5 -> bracket ids 2 and 3, score 20+0.5*20=30.
	res = mustQuery(t, op, p, big.NewRat(1, 2))
	if res.LoRank != 1 || res.HiRank != 2 || res.Lo.ID != 2 || res.Hi.ID != 3 {
		t.Fatalf("q=1/2 bracket wrong: %+v", res)
	}
	if res.Score.Cmp(rat(30)) != 0 || res.Rank.Cmp(big.NewRat(3, 2)) != 0 {
		t.Fatalf("q=1/2 score=%s rank=%s", res.Score, res.Rank)
	}

	// q=1/3 -> rank 1 (integral): same sample on both sides.
	res = mustQuery(t, op, p, big.NewRat(1, 3))
	if res.Lo.ID != 2 || res.Hi.ID != 2 || res.LoRank != 1 || res.HiRank != 1 || res.Score.Cmp(rat(20)) != 0 {
		t.Fatalf("q=1/3 expected sample 2 / score 20, got %+v score=%s", res, res.Score)
	}
}

// TestTieOrderingBySampleID verifies duplicate values keep a stable order by
// sample id, independent of ingestion order, and interpolation picks the right
// source ids.
func TestTieOrderingBySampleID(t *testing.T) {
	c := chk{t}
	op := window.New(100)
	const p = "tie"
	for _, id := range []window.SampleID{9, 7, 5, 3, 1} {
		c.ingest(op, p, up(id, 1, int64(id), rat(7)))
	}
	op.AdvanceWatermark(p, 100)
	got := op.Samples(p)
	wantIDs := []window.SampleID{1, 3, 5, 7, 9}
	if len(got) != len(wantIDs) {
		t.Fatalf("n=%d", len(got))
	}
	for i, s := range got {
		if s.ID != wantIDs[i] {
			t.Fatalf("position %d: got id %d want %d", i, s.ID, wantIDs[i])
		}
	}
	// n=5, q=1/8 -> rank=0.5 -> brackets ids 1 and 3, score stays 7.
	res := mustQuery(t, op, p, big.NewRat(1, 8))
	if res.Lo.ID != 1 || res.Hi.ID != 3 || res.Score.Cmp(rat(7)) != 0 {
		t.Fatalf("tie bracket/source wrong: lo=%d hi=%d score=%s", res.Lo.ID, res.Hi.ID, res.Score)
	}
}

// TestOutOfOrderRevisionsOnlyHighestWins covers "new revision may arrive before
// the old one" and withdraw/re-issue chains by original sample identity.
func TestOutOfOrderRevisionsOnlyHighestWins(t *testing.T) {
	c := chk{t}
	op := window.New(100)
	const p = "rev"
	// Revision 3 arrives first.
	c.ingest(op, p, up(1, 3, 10, rat(300)))
	// Older revisions then arrive and must be ignored.
	if applied, err := op.Ingest(p, up(1, 1, 10, rat(100))); err != nil || applied {
		t.Fatalf("rev1 should be ignored, applied=%v err=%v", applied, err)
	}
	if applied, err := op.Ingest(p, up(1, 2, 10, rat(200))); err != nil || applied {
		t.Fatalf("rev2 should be ignored, applied=%v err=%v", applied, err)
	}
	op.AdvanceWatermark(p, 50)
	res := mustQuery(t, op, p, rat(0))
	if res.Score.Cmp(rat(300)) != 0 || res.Lo.Revision != 3 {
		t.Fatalf("highest revision not retained: %+v", res)
	}

	// Withdraw at rev 4 removes it; an older upsert must not bring it back.
	c.ingest(op, p, wd(1, 4, 10))
	if _, err := op.Query(p, rat(0)); err != window.ErrEmptyPartition {
		t.Fatalf("expected empty after withdraw, got %v", err)
	}
	if applied, _ := op.Ingest(p, up(1, 3, 11, rat(301))); applied {
		t.Fatal("revision older than tombstone must not re-create sample")
	}
	if _, err := op.Query(p, rat(0)); err != window.ErrEmptyPartition {
		t.Fatalf("sample resurrected by old revision: %v", err)
	}

	// A higher revision re-issues the identity with a new time and value.
	c.ingest(op, p, up(1, 5, 12, rat(999)))
	res = mustQuery(t, op, p, rat(0))
	if res.Score.Cmp(rat(999)) != 0 || res.Lo.Revision != 5 {
		t.Fatalf("re-issue failed: %+v", res)
	}
}

// TestSameRevisionConflictExplicit checks same-version/different-content
// records are reported and never silently overwrite; resolution is the
// deterministic content-smallest record.
func TestSameRevisionConflictExplicit(t *testing.T) {
	c := chk{t}
	op := window.New(100)
	const p = "conf"
	c.ingest(op, p, up(1, 2, 10, rat(100)))
	// Different value, same revision -> conflict, existing value kept here
	// because 100 < 200.
	if applied, err := op.Ingest(p, up(1, 2, 10, rat(200))); err != nil || applied {
		t.Fatalf("conflicting same revision must not apply, applied=%v err=%v", applied, err)
	}
	conflicts := op.Conflicts()
	if len(conflicts) != 1 || conflicts[0].Existing.Value.Cmp(rat(100)) != 0 ||
		conflicts[0].Incoming.Value.Cmp(rat(200)) != 0 {
		t.Fatalf("conflict not recorded correctly: %+v", conflicts)
	}
	res := mustQuery(t, op, p, rat(0))
	if res.Score.Cmp(rat(100)) != 0 {
		t.Fatalf("conflict changed retained value: %s", res.Score)
	}

	// Re-delivering the exact same record is idempotent and adds no conflict.
	if applied, _ := op.Ingest(p, up(1, 2, 10, rat(100))); applied {
		t.Fatal("identical re-delivery must be idempotent")
	}
	if len(op.Conflicts()) != 1 {
		t.Fatalf("idempotent duplicate created a conflict: %+v", op.Conflicts())
	}

	// Deterministic content-smallest resolution when incoming is smaller.
	op2 := window.New(100)
	c.ingest(op2, p, up(7, 1, 20, rat(50)))
	c.ingest(op2, p, up(7, 1, 10, rat(50))) // earlier event time wins
	r2 := mustQuery(t, op2, p, rat(0))
	if r2.Lo.EventTime != 10 {
		t.Fatalf("expected event time 10 to win, got %d", r2.Lo.EventTime)
	}
}

// TestWatermarkEvictionAndNoResurrection verifies window boundaries are
// half-open [wm-size, wm), corrections changing event time can evict a live
// sample, and sealed identities ignore every later revision.
func TestWatermarkEvictionAndNoResurrection(t *testing.T) {
	c := chk{t}
	op := window.New(10)
	const p = "wm"
	c.ingest(op, p, up(1, 1, 0, rat(1)))   // boundary event time
	c.ingest(op, p, up(2, 1, 9, rat(2)))   // inside
	c.ingest(op, p, up(3, 1, 10, rat(3)))  // at watermark: excluded
	c.ingest(op, p, up(4, 1, 100, rat(4))) // future: kept, not yet visible
	op.AdvanceWatermark(p, 10)

	got := op.Samples(p)
	if len(got) != 2 || got[0].ID != 1 || got[1].ID != 2 {
		t.Fatalf("half-open window membership wrong: %+v", got)
	}
	if op.Retired(p, 3) {
		t.Fatal("sample at the watermark edge is merely not visible, must not be sealed yet")
	}

	// Advancing to 11: lower bound 1; sample 1 (t=0) leaves and is sealed.
	op.AdvanceWatermark(p, 11)
	if !op.Retired(p, 1) {
		t.Fatal("sample 1 should be retired after leaving the window")
	}
	// Late revision for a sealed identity is dropped, even at a high revision.
	if applied, _ := op.Ingest(p, up(1, 99, 5, rat(111))); applied {
		t.Fatal("late revision resurrected an evicted sample")
	}
	if applied, _ := op.Ingest(p, wd(1, 100, 5)); applied {
		t.Fatal("late withdraw on a sealed identity had an effect")
	}
	if !op.Retired(p, 1) {
		t.Fatal("sealed identity lost its retired marker")
	}

	// Watermarks never move backwards.
	op.AdvanceWatermark(p, 4)
	if wm, ok := op.Watermark(p); !ok || wm != 11 {
		t.Fatalf("watermark regressed: %d ok=%v", wm, ok)
	}

	// A correction moving a live sample's event time behind the window makes
	// it invisible immediately; the identity is sealed at the next advance.
	c.ingest(op, p, up(2, 2, 0, rat(22)))
	if op.Retired(p, 2) {
		t.Fatal("identity must not be sealed before a watermark advance")
	}
	// Sample 2 is gone while sample 3 (t=10) is still inside [1,11).
	remaining := op.Samples(p)
	if len(remaining) != 1 || remaining[0].ID != 3 {
		t.Fatalf("after correction-eviction only sample 3 should remain, got %+v", remaining)
	}
	op.AdvanceWatermark(p, 11) // already 11: no-op, still pending
	op.AdvanceWatermark(p, 12) // window [2,12): the t=0 identity seals now
	if !op.Retired(p, 2) {
		t.Fatal("corrected-behind-window identity must seal on the next advance")
	}

	// A late arrival behind the window is stored but stays invisible; it is
	// only sealed when the watermark next advances past it, which keeps the
	// outcome independent of arrival order and input block placement.
	if applied, _ := op.Ingest(p, up(9, 1, 1, rat(9))); !applied {
		t.Fatal("first sighting should be accepted as the winning revision even if late")
	}
	if op.Retired(p, 9) {
		t.Fatal("late sighting must not be sealed before a watermark advance")
	}
	if visible := op.Samples(p); len(visible) != 1 || visible[0].ID != 3 {
		t.Fatalf("late sighting must be invisible, got %+v", visible)
	}
	// A higher revision still wins while the identity is pending retirement.
	if applied, _ := op.Ingest(p, up(9, 2, 1, rat(10))); !applied {
		t.Fatal("a higher revision of a pending identity should still win")
	}
	op.AdvanceWatermark(p, 13) // window [3,13): t=1 records retire now
	if !op.Retired(p, 9) {
		t.Fatal("late first sighting must be retired on the next watermark advance")
	}
	// After sealing, no revision can resurrect identity 9.
	if applied, _ := op.Ingest(p, up(9, 3, 5, rat(11))); applied {
		t.Fatal("sealed identity must reject every later revision")
	}
}

// TestCorrectionMovesEventTimeIntoWindow shows a revision changing event time
// can also pull a (not yet visible) sample into the active window.
func TestCorrectionMovesEventTimeIntoWindow(t *testing.T) {
	c := chk{t}
	op := window.New(10)
	const p = "move"
	c.ingest(op, p, up(1, 1, 50, rat(1))) // future, retained
	op.AdvanceWatermark(p, 20)            // window [10,20): not visible yet
	if _, err := op.Query(p, rat(0)); err != window.ErrEmptyPartition {
		t.Fatalf("future sample must not be queryable: %v", err)
	}
	c.ingest(op, p, up(1, 2, 15, rat(2))) // corrected into the window
	res := mustQuery(t, op, p, rat(0))
	if res.Score.Cmp(rat(2)) != 0 || res.Lo.EventTime != 15 || res.Lo.Revision != 2 {
		t.Fatalf("correction into window failed: %+v", res)
	}
}

// TestRationalExactness ensures non-terminating decimal interpolation is
// returned as an exact fraction, never a rounded float.
func TestRationalExactness(t *testing.T) {
	c := chk{t}
	op := window.New(100)
	const p = "exact"
	c.ingest(op, p, up(1, 1, 1, ratf("1/3")))
	c.ingest(op, p, up(2, 1, 2, ratf("2/3")))
	op.AdvanceWatermark(p, 50)
	res := mustQuery(t, op, p, rat(1))
	if res.Score.Cmp(ratf("2/3")) != 0 {
		t.Fatalf("exact endpoint mismatch: %s", res.Score)
	}
	// rank = 0.5 -> 1/3 + 1/2*(1/3) = 1/2 exactly.
	res = mustQuery(t, op, p, big.NewRat(1, 2))
	if res.Score.Cmp(ratf("1/2")) != 0 {
		t.Fatalf("interpolation not exact: %s", res.Score)
	}
	if res.Score.RatString() != "1/2" {
		t.Fatalf("expected canonical rational 1/2, got %q", res.Score.RatString())
	}
}

// TestMultiPartitionIsolation checks state never leaks across partitions.
func TestMultiPartitionIsolation(t *testing.T) {
	c := chk{t}
	op := window.New(10)
	c.ingest(op, "a", up(1, 1, 1, rat(10)))
	c.ingest(op, "b", up(1, 1, 1, rat(20)))
	op.AdvanceWatermark("a", 5)
	op.AdvanceWatermark("b", 5)
	if got := mustQuery(t, op, "a", rat(0)).Score; got.Cmp(rat(10)) != 0 {
		t.Fatalf("partition a = %s", got)
	}
	if got := mustQuery(t, op, "b", rat(0)).Score; got.Cmp(rat(20)) != 0 {
		t.Fatalf("partition b = %s", got)
	}
	if _, err := op.Query("missing", rat(0)); err != window.ErrUnknownPartition {
		t.Fatalf("expected unknown partition error, got %v", err)
	}
	keys := op.Partitions()
	if len(keys) != 2 || keys[0] != "a" || keys[1] != "b" {
		t.Fatalf("partitions = %v", keys)
	}
}

// TestInputValidation covers the documented defensive error paths.
func TestInputValidation(t *testing.T) {
	c := chk{t}
	op := window.New(10)
	const p = "v"
	if _, err := op.Ingest(p, window.Record{ID: 1, Revision: 1, Op: window.Upsert}); err != window.ErrUpsertMissingValue {
		t.Fatalf("missing value error = %v", err)
	}
	c.ingest(op, p, up(1, 1, 1, rat(1)))
	op.AdvanceWatermark(p, 5)
	for _, q := range []*big.Rat{big.NewRat(-1, 1), big.NewRat(2, 1), nil} {
		if _, err := op.Query(p, q); err != window.ErrBadQuantile {
			t.Fatalf("q=%v expected ErrBadQuantile, got %v", q, err)
		}
	}
	// Empty partition (all withdrawn) returns ErrEmptyPartition.
	c.ingest(op, p, wd(1, 2, 1))
	if _, err := op.Query(p, rat(0)); err != window.ErrEmptyPartition {
		t.Fatalf("empty query error = %v", err)
	}
	// Merge requires equal window sizes.
	if err := op.Merge(window.New(11)); err != window.ErrWindowSizeMismatch {
		t.Fatalf("size mismatch error = %v", err)
	}
}

// ---- Property test: arbitrary block splits, interleaving and shard merges ----

type opEvent struct {
	partition string
	record    window.Record
}

type wmEvent struct {
	partition string
	watermark int64
}

type stream struct {
	ops []opEvent
	wms []wmEvent
}

// buildRandomStream creates a synthetic workload with revisions, corrections,
// withdraws, same-revision conflicts and watermark advances. Event times span
// 0..199 while the final watermark is 130 with window size 10, so the ending
// state mixes evicted, in-window and not-yet-visible future samples.
func buildRandomStream(rng *rand.Rand, partitions, identities int) stream {
	var s stream
	nextRev := make([][]window.Revision, partitions)
	for i := range nextRev {
		nextRev[i] = make([]window.Revision, identities)
		for j := range nextRev[i] {
			nextRev[i][j] = 1
		}
	}
	const totalOps = 1200
	for k := 0; k < totalOps; k++ {
		pi := rng.Intn(partitions)
		id := window.SampleID(rng.Intn(identities))
		p := "p" + string(rune('0'+pi))
		rev := nextRev[pi][id]

		switch rng.Intn(10) {
		case 0, 1, 2: // new revision: upsert, possibly correcting time and value
			tm := int64(rng.Intn(200))
			v := big.NewRat(int64(rng.Intn(50))-25, int64(1+rng.Intn(7)))
			s.ops = append(s.ops, opEvent{p, up(id, rev, tm, v)})
			nextRev[pi][id]++
		case 3: // withdraw
			s.ops = append(s.ops, opEvent{p, wd(id, rev, int64(rng.Intn(200)))})
			nextRev[pi][id]++
		case 4: // same-revision conflicting re-delivery (explicit conflict)
			tm := int64(rng.Intn(200))
			v := big.NewRat(int64(rng.Intn(50))-25, int64(1+rng.Intn(7)))
			s.ops = append(s.ops, opEvent{p, up(id, rev, tm, v)})
		case 5: // stale revision re-delivery (ignored as older once newer exists)
			if rev > 1 {
				tm := int64(rng.Intn(200))
				v := rat(int64(rng.Intn(50)) - 25)
				s.ops = append(s.ops, opEvent{p, up(id, rev-1, tm, v)})
			}
		default:
			tm := int64(rng.Intn(200))
			v := big.NewRat(int64(rng.Intn(50))-25, int64(1+rng.Intn(7)))
			s.ops = append(s.ops, opEvent{p, up(id, rev, tm, v)})
			nextRev[pi][id]++
		}

		// Periodic watermark advance, broadcast to every partition so merged
		// shards share an aligned watermark timeline.
		if k%37 == 36 {
			wm := int64(k%130) + 1
			for q := 0; q < partitions; q++ {
				s.wms = append(s.wms, wmEvent{"p" + string(rune('0'+q)), wm})
			}
		}
	}
	// Final watermark sweep: window [120,130) keeps a non-empty visible set.
	for q := 0; q < partitions; q++ {
		s.wms = append(s.wms, wmEvent{"p" + string(rune('0'+q)), 130})
	}
	return s
}

// replay distributes the record stream across shardCount independent
// operators. Each shard ingests only its own subset of the records and holds
// no watermark: shards are record-only input blocks, and watermark-driven
// eviction is applied after they are merged (see applyWatermarks). This is the
// task's shard model, so a split can never make one shard alone seal an
// identity and break merge commutativity.
func replay(t *testing.T, s stream, shardOf func(int) int, shardCount int) []*window.Operator {
	t.Helper()
	shards := make([]*window.Operator, shardCount)
	for i := range shards {
		shards[i] = window.New(10)
	}
	for i, e := range s.ops {
		if _, err := shards[shardOf(i)].Ingest(e.partition, e.record); err != nil {
			t.Fatalf("ingest: %v", err)
		}
	}
	return shards
}

// applyWatermarks replays the shared watermark timeline onto an operator.
func applyWatermarks(t *testing.T, op *window.Operator, s stream) {
	t.Helper()
	for _, e := range s.wms {
		op.AdvanceWatermark(e.partition, e.watermark)
	}
}

// snapshotQuantiles are fixed rational probes so two snapshots of the same
// state always compare identical strings.
var snapshotQuantiles = []*big.Rat{
	big.NewRat(0, 1), big.NewRat(1, 1), big.NewRat(1, 2),
	big.NewRat(1, 3), big.NewRat(2, 3), big.NewRat(3, 7),
	big.NewRat(5, 127), big.NewRat(99, 100),
}

func snapshot(t *testing.T, op *window.Operator) string {
	t.Helper()
	var b []byte
	for _, key := range op.Partitions() {
		b = append(b, key...)
		b = append(b, '|')
		for _, smp := range op.Samples(key) {
			b = append(b, smp.Value.RatString()...)
			b = append(b, '#')
			b = append(b, itoa(int64(smp.ID))...)
			b = append(b, ';')
		}
		b = append(b, '\n')
		// Probe fixed rational quantiles and capture full bracket+score.
		for _, q := range snapshotQuantiles {
			res, err := op.Query(key, q)
			if err == window.ErrEmptyPartition {
				b = append(b, "empty;"...)
				continue
			} else if err != nil {
				t.Fatalf("snapshot query %s: %v", q.RatString(), err)
			}
			b = append(b, q.RatString()...)
			b = append(b, '=')
			b = append(b, itoa(int64(res.LoRank))...)
			b = append(b, ',')
			b = append(b, itoa(int64(res.HiRank))...)
			b = append(b, ',')
			b = append(b, itoa(int64(res.Lo.ID))...)
			b = append(b, ',')
			b = append(b, itoa(int64(res.Hi.ID))...)
			b = append(b, ',')
			b = append(b, res.Score.RatString()...)
			b = append(b, ';')
		}
		b = append(b, '\n')
	}
	return string(b)
}

func itoa(x int64) string { return big.NewInt(x).String() }

// TestSplitAndMergeEquivalence is the core invariant demanded by the task:
// split the same records arbitrarily across input blocks/shards, merge them
// back, and ranks/source ids/scores must equal a single-op baseline under
// every split strategy and merge order.
func TestSplitAndMergeEquivalence(t *testing.T) {
	rng := rand.New(rand.NewSource(20261207))
	for trial := 0; trial < 25; trial++ {
		s := buildRandomStream(rng, 3, 8)

		// Baseline: every record goes through one record-only operator, then
		// the shared watermark timeline is applied to it.
		baseOp := replay(t, s, func(int) int { return 0 }, 1)[0]
		applyWatermarks(t, baseOp, s)
		baseline := snapshot(t, baseOp)

		strategies := []struct {
			name string
			fn   func(i int) int
			n    int
		}{
			{"two-blocks", func(i int) int { return i % 2 }, 2},
			{"three-blocks", func(i int) int { return i % 3 }, 3},
			{"odd-even-runs", func(i int) int { return (i / 7) % 4 }, 4},
			{"random-shard", func(i int) int { return rng.Intn(5) }, 5},
			{"identity-hash", func(i int) int { return i % 6 }, 6},
		}

		for _, st := range strategies {
			shards := replay(t, s, st.fn, st.n)

			// Merge in a shuffled order to prove order independence, then apply
			// the same watermark timeline the baseline saw.
			order := rng.Perm(st.n)
			merged := window.New(10)
			for _, idx := range order {
				if err := merged.Merge(shards[idx]); err != nil {
					t.Fatalf("merge: %v", err)
				}
			}
			applyWatermarks(t, merged, s)

			// The task's split invariant covers ranks, source ids and scores.
			// Conflict *counts* cannot be split-invariant: a conflict is only
			// observed when two divergent same-revision records actually meet,
			// and arbitrary block placement changes how often they meet. The
			// winning content is still deterministic and asserted below via the
			// identical snapshots; focused tests cover conflict reporting.
			if got := snapshot(t, merged); got != baseline {
				t.Fatalf("trial %d strategy %s mismatch\nbaseline:\n%s\ngot:\n%s", trial, st.name, baseline, got)
			}

			// Associativity: pairwise merge must reach the same state too.
			var acc *window.Operator
			for i := 0; i < st.n; i++ {
				next := window.New(10)
				if err := next.Merge(shards[i]); err != nil {
					t.Fatal(err)
				}
				if acc == nil {
					acc = next
					continue
				}
				pair := window.New(10)
				if err := pair.Merge(acc); err != nil {
					t.Fatal(err)
				}
				if err := pair.Merge(next); err != nil {
					t.Fatal(err)
				}
				acc = pair
			}
			applyWatermarks(t, acc, s)
			if got := snapshot(t, acc); got != baseline {
				t.Fatalf("trial %d strategy %s pairwise merge mismatch", trial, st.name)
			}
		}
	}
}

// TestMergeWithLateRevisionsAndRetiredSeals constructs a focused scenario where
// one shard has already sealed an identity while another shard still carries a
// (late) revision of it; the merge must keep the identity dead.
func TestMergeWithLateRevisionsAndRetiredSeals(t *testing.T) {
	c := chk{t}
	const p = "seal"

	fast := window.New(10)
	c.ingest(fast, p, up(1, 1, 0, rat(1)))
	fast.AdvanceWatermark(p, 11) // t=0 < lower bound 1: retired
	if !fast.Retired(p, 1) {
		t.Fatal("test setup: fast shard should have sealed id 1")
	}

	slow := window.New(10)
	c.ingest(slow, p, up(1, 2, 0, rat(2))) // higher revision, but stale event time
	slow.AdvanceWatermark(p, 5)            // window [-5,5): still alive here

	merged := window.New(10)
	if err := merged.Merge(fast); err != nil {
		t.Fatal(err)
	}
	if err := merged.Merge(slow); err != nil {
		t.Fatal(err)
	}

	if !merged.Retired(p, 1) {
		t.Fatal("merge resurrected a sealed identity")
	}
	if _, err := merged.Query(p, rat(0)); err != window.ErrEmptyPartition {
		t.Fatalf("merged partition should be empty, got %v", err)
	}

	// And the reverse merge order yields the identical result.
	rev := window.New(10)
	if err := rev.Merge(slow); err != nil {
		t.Fatal(err)
	}
	if err := rev.Merge(fast); err != nil {
		t.Fatal(err)
	}
	if !rev.Retired(p, 1) {
		t.Fatal("reverse-order merge resurrected a sealed identity")
	}
	if _, err := rev.Query(p, rat(0)); err != window.ErrEmptyPartition {
		t.Fatalf("reverse merge should be empty, got %v", err)
	}
}

// TestMergeConflictDeterministicAcrossSplits puts the two conflicting
// same-revision records on different shards and checks resolution matches a
// single-ingest baseline regardless of which shard wins first.
func TestMergeConflictDeterministicAcrossSplits(t *testing.T) {
	c := chk{t}
	const p = "x"
	r1 := up(5, 3, 10, ratf("1/7"))
	r2 := up(5, 3, 10, ratf("1/6")) // 1/7 < 1/6, so r1 deterministically wins

	base := window.New(100)
	c.ingest(base, p, r1)
	c.ingest(base, p, r2)
	base.AdvanceWatermark(p, 50)

	shardA, shardB := window.New(100), window.New(100)
	c.ingest(shardA, p, r1)
	c.ingest(shardB, p, r2)
	shardA.AdvanceWatermark(p, 50)
	shardB.AdvanceWatermark(p, 50)

	m1 := window.New(100)
	if err := m1.Merge(shardA); err != nil {
		t.Fatal(err)
	}
	if err := m1.Merge(shardB); err != nil {
		t.Fatal(err)
	}
	m2 := window.New(100)
	if err := m2.Merge(shardB); err != nil {
		t.Fatal(err)
	}
	if err := m2.Merge(shardA); err != nil {
		t.Fatal(err)
	}

	for i, op := range []*window.Operator{m1, m2} {
		res := mustQuery(t, op, p, rat(0))
		if res.Score.Cmp(ratf("1/7")) != 0 {
			t.Fatalf("merge order %d resolved conflict to %s, want 1/7", i, res.Score)
		}
		if len(op.Conflicts()) != 1 {
			t.Fatalf("merge order %d conflicts=%d", i, len(op.Conflicts()))
		}
		bRes := mustQuery(t, base, p, rat(0))
		if res.Score.Cmp(bRes.Score) != 0 || res.Lo.ID != bRes.Lo.ID {
			t.Fatalf("merge order %d diverges from baseline", i)
		}
	}
}

// TestArbitraryInterleavingWithinShard shuffles record order (including
// revisions arriving before their predecessors) while keeping the final
// materialized state identical to an ordered ingestion.
func TestArbitraryInterleavingWithinShard(t *testing.T) {
	c := chk{t}
	rng := rand.New(rand.NewSource(7))
	const p = "shuf"

	var records []window.Record
	for id := window.SampleID(1); id <= 12; id++ {
		rev := window.Revision(1)
		for r := 0; r < 3; r++ {
			rec := up(id, rev, int64(rng.Intn(90)),
				big.NewRat(int64(rng.Intn(40)), int64(1+rng.Intn(5))))
			records = append(records, rec)
			rev++
		}
	}
	ordered := append([]window.Record(nil), records...)

	shuffled := append([]window.Record(nil), records...)
	rng.Shuffle(len(shuffled), func(i, j int) { shuffled[i], shuffled[j] = shuffled[j], shuffled[i] })

	a, b := window.New(100), window.New(100)
	for _, r := range ordered {
		c.ingest(a, p, r)
	}
	for _, r := range shuffled {
		c.ingest(b, p, r)
	}
	a.AdvanceWatermark(p, 100)
	b.AdvanceWatermark(p, 100)

	sa, sb := a.Samples(p), b.Samples(p)
	if len(sa) != len(sb) {
		t.Fatalf("sample count %d vs %d", len(sa), len(sb))
	}
	for i := range sa {
		if sa[i].ID != sb[i].ID || sa[i].Revision != sb[i].Revision || sa[i].Value.Cmp(sb[i].Value) != 0 {
			t.Fatalf("position %d diverges: %+v vs %+v", i, sa[i], sb[i])
		}
	}
	if snapshot(t, a) != snapshot(t, b) {
		t.Fatal("quantile snapshots differ after shuffling")
	}
}
