package windowintegral

import (
	"reflect"
	"testing"
)

func TestTumblingPlan(t *testing.T) {
	got := Tumbling(0, 30, 10)
	want := []Window{{0, 10}, {10, 20}, {20, 30}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("tumbling exact: got %+v want %+v", got, want)
	}

	// Non-multiple range yields a shortened final window.
	got = Tumbling(0, 25, 10)
	want = []Window{{0, 10}, {10, 20}, {20, 25}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("tumbling partial tail: got %+v want %+v", got, want)
	}

	if Tumbling(0, 10, 0) != nil {
		t.Fatal("size 0 must return nil")
	}
	if Tumbling(10, 10, 5) != nil {
		t.Fatal("empty range must return nil")
	}
}

func TestSlidingPlan(t *testing.T) {
	got := Sliding(0, 20, 10, 5)
	want := []Window{{0, 10}, {5, 15}, {10, 20}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("sliding: got %+v want %+v", got, want)
	}
	if Sliding(0, 5, 10, 2) != nil {
		t.Fatal("window larger than range must return nil")
	}
	if Sliding(0, 20, 10, 0) != nil {
		t.Fatal("step 0 must return nil")
	}
}

func TestMapWindowsComposition(t *testing.T) {
	c := rampCurve()
	ws := Tumbling(0, 10, 5) // [0,5],[5,10]
	rs := MapWindows(c, ws, Integrate)
	if len(rs) != 2 {
		t.Fatalf("MapWindows len = %d", len(rs))
	}
	// [0,5]: 25/2 ; [5,10]: 75/2
	assertRat(t, rs[0].Area, "25/2", "composed first area")
	assertRat(t, rs[1].Area, "75/2", "composed second area")
}

// TestOperatorInterface ensures Operator is a usable function type and the
// standard Integrate operator is assignable.
func TestOperatorAsComposableValue(t *testing.T) {
	var op Operator = Integrate
	c := rampCurve()
	r := op(c, Window{Start: 0, End: 10})
	assertRat(t, r.Area, "50", "operator area")

	// Compose a plan pipeline: plan -> map -> aggregate.
	plan := Sliding(0, 10, 4, 2) // [0,4],[2,6],[4,8],[6,10]
	rs := MapWindows(c, plan, op)
	sum := Aggregate(rs)
	// Sliding windows overlap, so aggregation intentionally double counts;
	// the test only checks the pipeline shape and exact totals.
	// areas: [0,4]=8, [2,6]=16, [4,8]=24, [6,10]=32 -> total 80.
	assertRat(t, sum.Area, "80", "pipeline aggregate area")
	assertInt(t, sum.CoveredTime, 16, "pipeline aggregate covered")
}
