package window_test

import (
	"math"
	"math/big"
	"testing"

	"quantilewindow/window"
)

// TestSaturatingSubAndExtremeWatermarks exercises int64 boundary handling of
// the window lower-bound arithmetic and a watermark far below zero.
func TestSaturatingSubAndExtremeWatermarks(t *testing.T) {
	op := window.New(10)
	const p = "extreme"
	c := chk{t}

	// An event at MinInt64 must not overflow the lower-bound arithmetic. With
	// watermark -100 and size 10 the window is [-110,-100), so it correctly
	// evicts and seals rather than wrapping to a bogus in-window position.
	minRec := window.Record{
		ID:        1,
		Revision:  1,
		EventTime: math.MinInt64,
		Op:        window.Upsert,
		Value:     big.NewRat(1, 1),
	}
	c.ingest(op, p, minRec)
	op.AdvanceWatermark(p, -100)
	if !op.Retired(p, 1) {
		t.Fatal("MinInt64 event below the lower bound must be sealed without overflow")
	}

	// Drive the lower-bound subtraction itself into saturation: advancing a
	// window of size 10 starting near MinInt64 keeps the bound at MinInt64.
	op2 := window.New(10)
	c.ingest(op2, p, window.Record{ID: 2, Revision: 1, EventTime: math.MinInt64, Op: window.Upsert, Value: big.NewRat(2, 1)})
	op2.AdvanceWatermark(p, math.MinInt64+5) // saturated lower bound == MinInt64
	if s := op2.Samples(p); len(s) != 1 || s[0].ID != 2 {
		t.Fatalf("event at the saturated MinInt64 lower bound must be retained, got %+v", s)
	}

	// A normal event well inside the negative window is visible too.
	c.ingest(op, p, window.Record{ID: 3, Revision: 1, EventTime: -105, Op: window.Upsert, Value: big.NewRat(2, 1)})
	if s := op.Samples(p); len(s) != 1 || s[0].ID != 3 {
		t.Fatalf("event at -105 should be inside [-110,-100), got %+v", op.Samples(p))
	}
	// Event at/above the watermark is not visible yet.
	c.ingest(op, p, window.Record{ID: 4, Revision: 1, EventTime: -100, Op: window.Upsert, Value: big.NewRat(3, 1)})
	if s := op.Samples(p); len(s) != 1 {
		t.Fatalf("event at the watermark edge must stay invisible, got %+v", op.Samples(p))
	}
}

// TestNewRejectsNonPositiveSize documents the constructor's precondition.
func TestNewRejectsNonPositiveSize(t *testing.T) {
	for _, size := range []int64{0, -1} {
		func() {
			defer func() {
				if recover() == nil {
					t.Fatalf("New(%d) should panic", size)
				}
			}()
			window.New(size)
		}()
	}
	if got := window.New(7).WindowSize(); got != 7 {
		t.Fatalf("window size = %d, want 7", got)
	}
}

// TestSingleSampleWindow covers the n==1 quantile degenerate case: every
// quantile returns the lone sample with rank zero on both sides.
func TestSingleSampleWindow(t *testing.T) {
	op := window.New(100)
	const p = "one"
	c := chk{t}
	c.ingest(op, p, window.Record{ID: 42, Revision: 1, EventTime: 1, Op: window.Upsert, Value: big.NewRat(7, 3)})
	op.AdvanceWatermark(p, 50)
	for _, q := range []*big.Rat{big.NewRat(0, 1), big.NewRat(1, 4), big.NewRat(1, 1)} {
		res, err := op.Query(p, q)
		if err != nil {
			t.Fatalf("q=%s: %v", q, err)
		}
		if res.N != 1 || res.Lo.ID != 42 || res.Hi.ID != 42 || res.LoRank != 0 || res.HiRank != 0 {
			t.Fatalf("q=%s degenerate bracket wrong: %+v", q, res)
		}
		if res.Rank.Cmp(big.NewRat(0, 1)) != 0 || res.Score.Cmp(big.NewRat(7, 3)) != 0 {
			t.Fatalf("q=%s rank/score wrong: rank=%s score=%s", q, res.Rank, res.Score)
		}
	}
}
