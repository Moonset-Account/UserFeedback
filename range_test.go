package printercache

import (
	"reflect"
	"testing"
)

func TestNormalizeRangesMergesAndSorts(t *testing.T) {
	in := []Range{{Lo: 20, Hi: 30}, {Lo: 0, Hi: 10}, {Lo: 10, Hi: 20}, {Lo: 40, Hi: 50}}
	got := normalizeRanges(in)
	want := []Range{{Lo: 0, Hi: 30}, {Lo: 40, Hi: 50}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("normalizeRanges = %v, want %v", got, want)
	}
}

func TestCoversAndSubtractDisjointStrips(t *testing.T) {
	// Three non-adjacent strips, like a head reading banded rows.
	dispatched := []Range{{Lo: 0, Hi: 8}, {Lo: 16, Hi: 24}, {Lo: 40, Hi: 48}}

	if covers(dispatched, []Range{{Lo: 0, Hi: 8}}) {
		t.Fatal("single strip must not cover all dispatched strips")
	}
	partial := []Range{{Lo: 0, Hi: 8}, {Lo: 16, Hi: 24}}
	if covers(dispatched, partial) {
		t.Fatal("two of three strips must not be fully covered")
	}
	out := subtractRanges(dispatched, partial)
	wantOut := []Range{{Lo: 40, Hi: 48}}
	if !reflect.DeepEqual(out, wantOut) {
		t.Fatalf("outstanding = %v, want %v", out, wantOut)
	}
	// One acknowledgement covering all non-adjacent intervals at once.
	allAck := []Range{{Lo: 40, Hi: 48}, {Lo: 0, Hi: 8}, {Lo: 16, Hi: 24}} // unordered
	if !covers(dispatched, allAck) {
		t.Fatal("grouped multi-interval ack must cover every strip")
	}
	if len(subtractRanges(dispatched, allAck)) != 0 {
		t.Fatal("full ack must leave no outstanding ranges")
	}
}

func TestOverlappingPartialAcksMerge(t *testing.T) {
	d := []Range{{Lo: 0, Hi: 100}}
	acks := []Range{{Lo: 0, Hi: 40}, {Lo: 30, Hi: 70}, {Lo: 70, Hi: 100}}
	merged := unionRanges(nil, acks[:2])
	if !reflect.DeepEqual(merged, []Range{{Lo: 0, Hi: 70}}) {
		t.Fatalf("merged overlap = %v", merged)
	}
	if !covers(d, acks) {
		t.Fatal("chained overlapping acks must cover the whole strip")
	}
	if out := subtractRanges(d, acks); len(out) != 0 {
		t.Fatalf("unexpected outstanding %v", out)
	}
}

func TestRangeValid(t *testing.T) {
	cases := []struct {
		r    Range
		n    int
		want bool
	}{
		{Range{0, 1}, 1, true},
		{Range{0, 10}, 10, true},
		{Range{1, 10}, 10, true},
		{Range{0, 0}, 10, false},
		{Range{5, 4}, 10, false},
		{Range{-1, 5}, 10, false},
		{Range{0, 11}, 10, false},
	}
	for _, tc := range cases {
		if got := tc.r.Valid(tc.n); got != tc.want {
			t.Errorf("Range%v.Valid(%d) = %v, want %v", tc.r, tc.n, got, tc.want)
		}
	}
}
