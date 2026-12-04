package windowintegral

import (
	"errors"
	"fmt"
	"reflect"
	"sync"
	"testing"
)

func TestEngineReactiveLifecycle(t *testing.T) {
	windows := []Window{{Start: 0, End: 10}, {Start: 10, End: 20}, {Start: 20, End: 30}}
	e := NewEngine(windows)

	var emissions []Emission
	unsub := e.Subscribe(func(em Emission) { emissions = append(emissions, em) })
	defer unsub()

	// Initial state: no inputs -> three zero results, nil averages.
	snap := e.Snapshot()
	if len(snap.Results) != 3 {
		t.Fatalf("snapshot results = %d, want 3", len(snap.Results))
	}
	for i, r := range snap.Results {
		assertRat(t, r.Area, "0", fmt.Sprintf("initial area[%d]", i))
		assertNilRat(t, r.Average, fmt.Sprintf("initial avg[%d]", i))
	}

	// 1. Delayed insert of a single anchor at t=0: no segment yet, so no
	// window result changes.
	em1, err := e.InsertSample(Sample{Key: "a", Time: 0, Value: RatInt(0), Version: 1})
	if err != nil {
		t.Fatal(err)
	}
	if len(em1.Changed) != 0 {
		t.Fatalf("single point should change no windows, changed=%v", em1.Changed)
	}

	// 2. Insert the far anchor at t=20: segment y=t appears; W0/W1 change.
	em2, err := e.InsertSample(Sample{Key: "b", Time: 20, Value: RatInt(20), Version: 1})
	if err != nil {
		t.Fatal(err)
	}
	if want := []int{0, 1}; !reflect.DeepEqual(em2.Changed, want) {
		t.Fatalf("after b changed=%v want %v", em2.Changed, want)
	}
	assertRat(t, em2.Results[0].Area, "50", "em2 W0 area")
	assertRat(t, em2.Results[0].Average, "5", "em2 W0 avg")
	assertRat(t, em2.Results[1].Area, "150", "em2 W1 area")
	assertRat(t, em2.Results[1].Average, "15", "em2 W1 avg")
	assertRat(t, em2.Summary.Area, "200", "em2 summary area")
	assertInt(t, em2.Summary.CoveredTime, 20, "em2 summary covered")
	assertRat(t, em2.Summary.Average, "10", "em2 summary avg")

	// Duplicate insert is rejected.
	if _, err := e.InsertSample(Sample{Key: "a", Time: 1, Value: RatInt(1)}); !errors.Is(err, ErrSampleExists) {
		t.Fatalf("duplicate insert err = %v, want ErrSampleExists", err)
	}

	// 3. Delayed insert of interior point c=(5,10), non-collinear.
	em3, err := e.InsertSample(Sample{Key: "c", Time: 5, Value: RatInt(10), Version: 1})
	if err != nil {
		t.Fatal(err)
	}
	if want := []int{0, 1}; !reflect.DeepEqual(em3.Changed, want) {
		t.Fatalf("after c changed=%v want %v", em3.Changed, want)
	}
	assertRat(t, em3.Results[0].Area, "250/3", "em3 W0 area")
	assertInt(t, em3.Results[0].CoveredTime, 10, "em3 W0 covered")
	assertRat(t, em3.Results[0].Average, "25/3", "em3 W0 avg")
	assertRat(t, em3.Results[1].Area, "500/3", "em3 W1 area")
	assertRat(t, em3.Results[1].Average, "50/3", "em3 W1 avg")
	assertRat(t, em3.Summary.Area, "250", "em3 summary area")
	assertRat(t, em3.Summary.Average, "25/2", "em3 summary avg")
	assertRat(t, em3.Results[2].Area, "0", "em3 W2 area")
	assertInt(t, em3.Results[2].CoveredTime, 0, "em3 W2 covered")
	assertNilRat(t, em3.Results[2].Average, "em3 W2 average")

	// Correcting a missing key fails.
	if _, err := e.CorrectSample(Sample{Key: "ghost", Time: 5, Value: RatInt(9)}); !errors.Is(err, ErrSampleNotFound) {
		t.Fatalf("correct missing err = %v, want ErrSampleNotFound", err)
	}

	// 4. Correct c: new value 20 and version 2 (flat segment after c).
	em4, err := e.CorrectSample(Sample{Key: "c", Time: 5, Value: RatInt(20), Version: 2})
	if err != nil {
		t.Fatal(err)
	}
	if want := []int{0, 1}; !reflect.DeepEqual(em4.Changed, want) {
		t.Fatalf("after correct c changed=%v want %v", em4.Changed, want)
	}
	assertRat(t, em4.Results[0].Area, "150", "em4 W0 area")
	assertRat(t, em4.Results[0].Average, "15", "em4 W0 avg")
	assertRat(t, em4.Results[1].Area, "200", "em4 W1 area")
	assertRat(t, em4.Results[1].Average, "20", "em4 W1 avg")
	assertRat(t, em4.Summary.Area, "350", "em4 summary area")
	assertRat(t, em4.Summary.Average, "35/2", "em4 summary avg")

	// 5. Version-only correction with identical value changes nothing.
	em5, err := e.SetVersion("c", 3)
	if err != nil {
		t.Fatal(err)
	}
	if len(em5.Changed) != 0 {
		t.Fatalf("value-identical version bump changed windows: %v", em5.Changed)
	}
	for i := range em4.Results {
		if !em5.Results[i].Equal(em4.Results[i]) {
			t.Fatalf("version-only bump altered result %d", i)
		}
	}
	if _, err := e.SetVersion("ghost", 9); !errors.Is(err, ErrSampleNotFound) {
		t.Fatalf("SetVersion missing err = %v", err)
	}

	// 6. Withdraw c: state returns to the a+b curve.
	em6, ok := e.RemoveSample("c")
	if !ok {
		t.Fatal("RemoveSample(c) returned false")
	}
	if want := []int{0, 1}; !reflect.DeepEqual(em6.Changed, want) {
		t.Fatalf("after remove c changed=%v want %v", em6.Changed, want)
	}
	for i := range em2.Results {
		if !em6.Results[i].Equal(em2.Results[i]) {
			t.Fatalf("after removing c result %d not restored:\n em2: %s\n em6: %s",
				i, em2.Results[i].String(), em6.Results[i].String())
		}
	}
	if _, ok := e.RemoveSample("c"); ok {
		t.Fatal("second RemoveSample(c) should report absent")
	}

	// 7. Remove b: only the isolated anchor a remains -> W0/W1 zero.
	em7, ok := e.RemoveSample("b")
	if !ok {
		t.Fatal("RemoveSample(b) returned false")
	}
	if want := []int{0, 1}; !reflect.DeepEqual(em7.Changed, want) {
		t.Fatalf("after remove b changed=%v want %v", em7.Changed, want)
	}
	for i := 0; i < 3; i++ {
		assertRat(t, em7.Results[i].Area, "0", fmt.Sprintf("after remove b area[%d]", i))
		assertNilRat(t, em7.Results[i].Average, fmt.Sprintf("after remove b avg[%d]", i))
	}

	// 8. Remove a: empty curve vs previous all-zero results -> no changed.
	em8, ok := e.RemoveSample("a")
	if !ok {
		t.Fatal("RemoveSample(a) returned false")
	}
	if len(em8.Changed) != 0 {
		t.Fatalf("final removal changed=%v, want none", em8.Changed)
	}

	// Exactly eight committing mutations, each re-emitted to the listener.
	wantKinds := []ChangeKind{
		ChangeInsert, ChangeInsert, ChangeInsert,
		ChangeCorrect, ChangeVersion,
		ChangeRemove, ChangeRemove, ChangeRemove,
	}
	if len(emissions) != len(wantKinds) {
		t.Fatalf("listener got %d emissions, want %d", len(emissions), len(wantKinds))
	}
	for i, em := range emissions {
		if em.Revision != int64(i+1) {
			t.Fatalf("emission %d revision = %d, want %d", i, em.Revision, i+1)
		}
		if em.Kind != wantKinds[i] {
			t.Fatalf("emission %d kind = %s, want %s", i, em.Kind, wantKinds[i])
		}
	}
	current := e.Results()
	for i := range current {
		if !current[i].Equal(em8.Results[i]) {
			t.Fatalf("engine.Results()[%d] diverges from last emission", i)
		}
	}
}

func TestEngineBoundaryPointAffectsBothAdjacentWindows(t *testing.T) {
	e := NewEngine([]Window{{Start: 0, End: 10}, {Start: 10, End: 20}})
	if _, err := e.InsertSample(Sample{Key: "a", Time: 0, Value: RatInt(0)}); err != nil {
		t.Fatal(err)
	}
	if _, err := e.InsertSample(Sample{Key: "b", Time: 20, Value: RatInt(20)}); err != nil {
		t.Fatal(err)
	}

	// Point exactly at the shared boundary t=10 is the interpolation anchor
	// for BOTH half-open windows even though it belongs to neither as an
	// interior sample.
	em, err := e.InsertSample(Sample{Key: "c", Time: 10, Value: RatInt(5), Version: 1})
	if err != nil {
		t.Fatal(err)
	}
	if want := []int{0, 1}; !reflect.DeepEqual(em.Changed, want) {
		t.Fatalf("boundary insert changed=%v want %v", em.Changed, want)
	}
	assertRat(t, em.Results[0].Area, "25", "boundary insert W0 (0->5)")
	assertRat(t, em.Results[1].Area, "125", "boundary insert W1 (5->20)")

	// Correct the boundary value to the collinear one: original areas back.
	em2, err := e.CorrectSample(Sample{Key: "c", Time: 10, Value: RatInt(10), Version: 2})
	if err != nil {
		t.Fatal(err)
	}
	if want := []int{0, 1}; !reflect.DeepEqual(em2.Changed, want) {
		t.Fatalf("boundary correct changed=%v want %v", em2.Changed, want)
	}
	assertRat(t, em2.Results[0].Area, "50", "boundary correct W0")
	assertRat(t, em2.Results[1].Area, "150", "boundary correct W1")
}

func TestEngineVersionCorrectionFlipsBoundaryWinner(t *testing.T) {
	e := NewEngine([]Window{{Start: 0, End: 20}})
	mustInsert := func(s Sample) {
		t.Helper()
		if _, err := e.InsertSample(s); err != nil {
			t.Fatal(err)
		}
	}
	mustInsert(Sample{Key: "a", Time: 0, Value: RatInt(0)})
	mustInsert(Sample{Key: "b", Time: 20, Value: RatInt(20)})
	// L carries the higher version but the collinear value 10; R carries a
	// conflicting higher value 12 but the stale version 1. Version has
	// priority, so L is the canonical boundary point and the area is 200.
	mustInsert(Sample{Key: "L", Time: 10, Value: RatInt(10), Version: 2})
	mustInsert(Sample{Key: "R", Time: 10, Value: RatInt(12), Version: 1})

	r := e.Snapshot().Results[0]
	assertRat(t, r.Area, "200", "version-priority boundary area")

	// Correct R's version upward: R now wins despite its value tie-break
	// being irrelevant, and the area becomes 60 + 160 = 220.
	em, err := e.SetVersion("R", 3)
	if err != nil {
		t.Fatal(err)
	}
	if em.Kind != ChangeVersion || len(em.Changed) != 1 || em.Changed[0] != 0 {
		t.Fatalf("version emission wrong: kind=%s changed=%v", em.Kind, em.Changed)
	}
	assertRat(t, em.Results[0].Area, "220", "version flip area (60+160)")

	// Correct L's version further: L=10 wins again -> area back to 200.
	em2, err := e.SetVersion("L", 4)
	if err != nil {
		t.Fatal(err)
	}
	assertRat(t, em2.Results[0].Area, "200", "version flip back area")
}

func TestEngineFragmentsMergeMatchPureCurveAndRemoval(t *testing.T) {
	a, b, c := threeShards()
	plan := []Window{
		{Start: 0, End: 12},
		{Start: 0, End: 4},
		{Start: 4, End: 8},
		{Start: 8, End: 12},
		{Start: 5, End: 7},
		{Start: 9, End: 11},
		{Start: 3, End: 5},
	}
	e := NewEngine(plan)
	e.AddFragment(a)
	e.AddFragment(b)
	e.AddFragment(c)

	wantCurve := MergeFragments(a, b, c)
	assertSameTimeline(t, e.Curve(), wantCurve)
	rs := e.Results()
	for i, w := range plan {
		if !rs[i].Equal(wantCurve.Window(w)) {
			t.Fatalf("engine result %d (%v) mismatch:\n got: %s\nwant: %s",
				i, w, rs[i].String(), wantCurve.Window(w).String())
		}
	}

	// Re-adding the same fragment replaces it rather than duplicating keys.
	e.AddFragment(b)
	assertSameTimeline(t, e.Curve(), wantCurve)

	// Removing the middle shard leaves exactly the A+C union.
	em, ok := e.RemoveFragment("B")
	if !ok {
		t.Fatal("RemoveFragment(B) false")
	}
	wantAfter := MergeFragments(a, c)
	assertSameTimeline(t, e.Curve(), wantAfter)
	for i, w := range plan {
		if !em.Results[i].Equal(wantAfter.Window(w)) {
			t.Fatalf("post-removal result %d (%v) mismatch", i, w)
		}
	}
	if _, ok := e.RemoveFragment("B"); ok {
		t.Fatal("removing unknown fragment should return false")
	}
}

func TestEngineSubscribeUnsubscribe(t *testing.T) {
	e := NewEngine([]Window{{0, 10}})
	var n int
	unsub := e.Subscribe(func(Emission) { n++ })
	if _, err := e.InsertSample(Sample{Key: "a", Time: 0, Value: RatInt(0)}); err != nil {
		t.Fatal(err)
	}
	if n != 1 {
		t.Fatalf("listener count = %d, want 1", n)
	}
	unsub()
	if _, err := e.InsertSample(Sample{Key: "b", Time: 1, Value: RatInt(1)}); err != nil {
		t.Fatal(err)
	}
	if n != 1 {
		t.Fatalf("listener still called after unsubscribe: count=%d", n)
	}
}

func TestEngineConcurrentAccess(t *testing.T) {
	e := NewEngine(Tumbling(0, 100, 10))
	var wg sync.WaitGroup
	for g := 0; g < 8; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			for i := 0; i < 25; i++ {
				key := fmt.Sprintf("p%d-%d", g, i)
				s := Sample{Key: key, Time: int64((g*25 + i) % 100), Value: RatInt(int64(i)), Version: 1}
				if _, err := e.InsertSample(s); err != nil {
					t.Errorf("insert %s: %v", key, err)
					return
				}
				_ = e.Results()
				if _, err := e.SetVersion(key, int64(i+1)); err != nil {
					t.Errorf("version %s: %v", key, err)
					return
				}
				if _, ok := e.RemoveSample(key); !ok {
					t.Errorf("remove %s missing", key)
					return
				}
			}
		}(g)
	}
	wg.Wait()
	if len(e.Results()) != 10 {
		t.Fatalf("window plan len = %d, want 10", len(e.Results()))
	}
	_ = e.Summary()
	_ = e.Curve()
}
