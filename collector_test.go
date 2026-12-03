package clocksync_test

import (
	"errors"
	"reflect"
	"sort"
	"testing"

	"clocksync"
)

// sixReceipts builds the canonical receipt set for a sample.
func sixReceipts(s clocksync.Sample) []clocksync.Receipt { return s.Receipts() }

func TestCollectorAssemblesCompleteRound(t *testing.T) {
	c := clocksync.NewCollector()
	s := clocksync.Sample{
		Round: 7, T1: 1000, T2: 1234, T3: 2000, T4: 2100, Cf: 12, Cb: 34,
	}
	if err := c.AddAll(sixReceipts(s)); err != nil {
		t.Fatalf("AddAll: %v", err)
	}
	got := c.Samples()
	if len(got) != 1 {
		t.Fatalf("Samples len = %d, want 1", len(got))
	}
	if !reflect.DeepEqual(got[0], s) {
		t.Fatalf("assembled sample mismatch:\n got %+v\nwant %+v", got[0], s)
	}
	if st := c.Stats(); st.CompleteRounds != 1 || st.Rounds != 1 || st.Receipts != 6 {
		t.Fatalf("unexpected stats: %+v", st)
	}
}

func TestCollectorOutOfOrderAndInterleaved(t *testing.T) {
	// Three rounds with deliberately shuffled, interleaved arrival order;
	// the two correction receipts of every round arrive last.
	samples := []clocksync.Sample{
		{Round: 1, T1: 100, T2: 110, T3: 200, T4: 210, Cf: 5, Cb: 7},
		{Round: 2, T1: 500, T2: 520, T3: 600, T4: 620, Cf: 9, Cb: 11},
		{Round: 3, T1: 900, T2: 930, T3: 1000, T4: 1030, Cf: 13, Cb: 15},
	}

	// Fixed interleaved permutation: timestamp pieces across rounds first in
	// a zig-zag order, corrections at the end.
	order := []struct {
		round int64
		field clocksync.Field
	}{
		{3, clocksync.FieldMasterSend},
		{1, clocksync.FieldMasterSend},
		{2, clocksync.FieldSlaveReceive},
		{1, clocksync.FieldSlaveReceive},
		{3, clocksync.FieldSlaveSend},
		{2, clocksync.FieldMasterSend},
		{1, clocksync.FieldSlaveSend},
		{3, clocksync.FieldSlaveReceive},
		{2, clocksync.FieldSlaveSend},
		{3, clocksync.FieldMasterReceive},
		{1, clocksync.FieldMasterReceive},
		{2, clocksync.FieldMasterReceive},
		// corrections arrive later, interleaved
		{2, clocksync.FieldForwardResidence},
		{1, clocksync.FieldBackwardResidence},
		{3, clocksync.FieldForwardResidence},
		{1, clocksync.FieldForwardResidence},
		{3, clocksync.FieldBackwardResidence},
		{2, clocksync.FieldBackwardResidence},
	}

	valueOf := func(r int64, f clocksync.Field) int64 {
		for _, s := range samples {
			if s.Round != r {
				continue
			}
			switch f {
			case clocksync.FieldMasterSend:
				return s.T1
			case clocksync.FieldSlaveReceive:
				return s.T2
			case clocksync.FieldSlaveSend:
				return s.T3
			case clocksync.FieldMasterReceive:
				return s.T4
			case clocksync.FieldForwardResidence:
				return s.Cf
			case clocksync.FieldBackwardResidence:
				return s.Cb
			}
		}
		t.Fatalf("no sample for round %d", r)
		return 0
	}

	c := clocksync.NewCollector()
	for _, o := range order {
		if err := c.Add(clocksync.Receipt{Round: o.round, Field: o.field, Value: valueOf(o.round, o.field)}); err != nil {
			t.Fatalf("Add round %d field %s: %v", o.round, o.field, err)
		}
	}
	got := c.Samples()
	if len(got) != 3 {
		t.Fatalf("Samples len = %d, want 3", len(got))
	}
	wantRounds := []int64{1, 2, 3}
	gotRounds := []int64{got[0].Round, got[1].Round, got[2].Round}
	if !reflect.DeepEqual(gotRounds, wantRounds) {
		t.Fatalf("round order = %v, want %v", gotRounds, wantRounds)
	}
	for i, want := range samples {
		if !reflect.DeepEqual(got[i], want) {
			t.Fatalf("round %d mismatch:\n got %+v\nwant %+v", want.Round, got[i], want)
		}
	}
	if pending := c.PendingRounds(); len(pending) != 0 {
		t.Fatalf("pending rounds = %v, want none", pending)
	}
}

func TestCollectorDuplicateReceiptsProduceOneSample(t *testing.T) {
	s := clocksync.Sample{
		Round: 42, T1: 1, T2: 2, T3: 3, T4: 4, Cf: 5, Cb: 6,
	}
	receipts := sixReceipts(s)

	// Feed every receipt twice, with the second copy interleaved after the
	// full first set and a few extra repeats in between.
	var stream []clocksync.Receipt
	stream = append(stream, receipts...)
	stream = append(stream, receipts[0]) // duplicate T1
	stream = append(stream, receipts[3]) // duplicate T4
	stream = append(stream, receipts...) // full duplicate round
	stream = append(stream, receipts[5]) // duplicate Cb

	c := clocksync.NewCollector()
	if err := c.AddAll(stream); err != nil {
		t.Fatalf("AddAll with duplicates: %v", err)
	}
	got := c.Samples()
	if len(got) != 1 {
		t.Fatalf("Samples len = %d, want exactly 1 (duplicates must collapse)", len(got))
	}
	if !reflect.DeepEqual(got[0], s) {
		t.Fatalf("collapsed sample mismatch:\n got %+v\nwant %+v", got[0], s)
	}
	st := c.Stats()
	// 6 + 2 + 6 + 1 = 15 Add calls; identical repeats = 2 + 6 + 1 = 9.
	if st.Receipts != 15 || st.Duplicates != 9 {
		t.Fatalf("stats = %+v, want Receipts=15 Duplicates=9", st)
	}
}

func TestCollectorConflictingDuplicateValue(t *testing.T) {
	c := clocksync.NewCollector()
	if err := c.Add(clocksync.Receipt{Round: 9, Field: clocksync.FieldMasterSend, Value: 100}); err != nil {
		t.Fatal(err)
	}
	err := c.Add(clocksync.Receipt{Round: 9, Field: clocksync.FieldMasterSend, Value: 999})
	var conflict *clocksync.ReceiptConflictError
	if !errors.As(err, &conflict) {
		t.Fatalf("expected *ReceiptConflictError, got %T: %v", err, err)
	}
	if conflict.Round != 9 || conflict.Field != clocksync.FieldMasterSend ||
		conflict.Existing != 100 || conflict.Incoming != 999 {
		t.Fatalf("conflict details wrong: %+v", conflict)
	}
	// The original value must remain authoritative.
	got, ok := c.Sample(9)
	if ok {
		t.Fatalf("round 9 unexpectedly complete: %+v", got)
	}
	// Fill the remaining slots with the ORIGINAL T1 value semantics: T1 stays 100.
	rest := []clocksync.Receipt{
		{Round: 9, Field: clocksync.FieldSlaveReceive, Value: 110},
		{Round: 9, Field: clocksync.FieldSlaveSend, Value: 200},
		{Round: 9, Field: clocksync.FieldMasterReceive, Value: 210},
		{Round: 9, Field: clocksync.FieldForwardResidence, Value: 1},
		{Round: 9, Field: clocksync.FieldBackwardResidence, Value: 2},
	}
	if err := c.AddAll(rest); err != nil {
		t.Fatal(err)
	}
	got, ok = c.Sample(9)
	if !ok || got.T1 != 100 {
		t.Fatalf("stored T1 must remain the first value 100, got ok=%v sample=%+v", ok, got)
	}
}

func TestCollectorInvalidField(t *testing.T) {
	c := clocksync.NewCollector()
	err := c.Add(clocksync.Receipt{Round: 1, Field: clocksync.Field(99), Value: 1})
	if !errors.Is(err, clocksync.ErrInvalidField) {
		t.Fatalf("expected ErrInvalidField, got %v", err)
	}
}

func TestCollectorPendingAndMissingFields(t *testing.T) {
	c := clocksync.NewCollector()
	// Round 1: only timestamps, corrections still in flight.
	partial := []clocksync.Receipt{
		{Round: 1, Field: clocksync.FieldMasterSend, Value: 1},
		{Round: 1, Field: clocksync.FieldSlaveReceive, Value: 2},
		{Round: 1, Field: clocksync.FieldSlaveSend, Value: 3},
		{Round: 1, Field: clocksync.FieldMasterReceive, Value: 4},
	}
	if err := c.AddAll(partial); err != nil {
		t.Fatal(err)
	}
	if got := c.PendingRounds(); !reflect.DeepEqual(got, []int64{1}) {
		t.Fatalf("pending = %v, want [1]", got)
	}
	missing := c.MissingFields(1)
	wantMissing := []clocksync.Field{clocksync.FieldForwardResidence, clocksync.FieldBackwardResidence}
	if !reflect.DeepEqual(missing, wantMissing) {
		t.Fatalf("missing = %v, want %v", missing, wantMissing)
	}
	if got := c.Samples(); len(got) != 0 {
		t.Fatalf("incomplete round must not produce a sample, got %v", got)
	}
	// Corrections arrive later.
	if err := c.Add(clocksync.Receipt{Round: 1, Field: clocksync.FieldForwardResidence, Value: 5}); err != nil {
		t.Fatal(err)
	}
	if err := c.Add(clocksync.Receipt{Round: 1, Field: clocksync.FieldBackwardResidence, Value: 6}); err != nil {
		t.Fatal(err)
	}
	if got := c.PendingRounds(); len(got) != 0 {
		t.Fatalf("pending after corrections = %v", got)
	}
	got := c.Samples()
	if len(got) != 1 || got[0].Cf != 5 || got[0].Cb != 6 {
		t.Fatalf("unexpected samples after corrections: %+v", got)
	}
}

func TestSynthesizeConvenienceAndMerge(t *testing.T) {
	s := clocksync.Sample{Round: 5, T1: 1, T2: 2, T3: 3, T4: 4, Cf: 0, Cb: 0}
	rs := s.Receipts()
	// Duplicate the whole receipt set.
	rs = append(rs, s.Receipts()...)
	got, err := clocksync.Synthesize(rs)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 1 {
		t.Fatalf("Synthesize returned %d samples", len(got))
	}

	merged, err := clocksync.MergeSamples([]clocksync.Sample{s, s})
	if err != nil || len(merged) != 1 {
		t.Fatalf("MergeSamples identical dup: merged=%v err=%v", merged, err)
	}
	conflicting := s
	conflicting.T2 = 999
	_, err = clocksync.MergeSamples([]clocksync.Sample{s, conflicting})
	var incompat *clocksync.IncompatibleError
	if !errors.As(err, &incompat) || !incompat.HasRound(5) {
		t.Fatalf("expected IncompatibleError naming round 5, got %v", err)
	}
}

func TestFieldDirectionAndOrder(t *testing.T) {
	var fwd, bwd []clocksync.Field
	for _, f := range clocksync.AllFields() {
		switch f.Direction() {
		case clocksync.DirectionForward:
			fwd = append(fwd, f)
		case clocksync.DirectionBackward:
			bwd = append(bwd, f)
		default:
			t.Fatalf("field %s has no direction", f)
		}
		if f.String() == "" {
			t.Fatal("empty field name")
		}
	}
	wantFwd := []clocksync.Field{
		clocksync.FieldMasterSend, clocksync.FieldSlaveReceive, clocksync.FieldForwardResidence,
	}
	wantBwd := []clocksync.Field{
		clocksync.FieldSlaveSend, clocksync.FieldMasterReceive, clocksync.FieldBackwardResidence,
	}
	if !reflect.DeepEqual(fwd, wantFwd) || !reflect.DeepEqual(bwd, wantBwd) {
		t.Fatalf("direction grouping fwd=%v bwd=%v", fwd, bwd)
	}
	// AllFields is canonical and sorted by numeric value.
	all := clocksync.AllFields()
	if sort.SliceIsSorted(all, func(i, j int) bool { return all[i] < all[j] }) == false {
		t.Fatal("AllFields not sorted")
	}
}
