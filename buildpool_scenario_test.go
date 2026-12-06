package buildpool

import (
	"reflect"
	"testing"
)

// TestTwoTasksBranchingCombinations exercises the Cartesian product of
// runtime path choices: two tasks each have two branches, and exactly one of
// the four combinations produces a permanent circular wait.
func TestTwoTasksBranchingCombinations(t *testing.T) {
	// One licence of each architecture; both are held initially.
	//
	// T1 holds arm64. Its stage has two edges:
	//   edge 0 -> release arm64 and terminate (cooperative)
	//   edge 1 -> enter t1-wait, whose terminating edge needs x86_64
	// T2 holds x86_64. Its stage has two edges:
	//   edge 0 -> release x86_64 and terminate (cooperative)
	//   edge 1 -> enter t2-wait, whose terminating edge needs arm64
	//
	// Only the combination (T1=edge1, T2=edge1) deadlocks. Therefore every
	// preparation request that leaves that combination reachable is unsafe.
	t1Wait := stage("t1-wait", edge(nil, resN("x86_64", 1), nil))
	t1Start := stage("t1-start",
		edge(nil, nil, resN("arm64", 1)),
		edge(t1Wait, nil, nil),
	)
	t2Wait := stage("t2-wait", edge(nil, resN("arm64", 1), nil))
	t2Start := stage("t2-start",
		edge(nil, nil, resN("x86_64", 1)),
		edge(t2Wait, nil, nil),
	)

	pool := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Wait: 4, Stage: t1Start, Holding: resN("arm64", 1)},
			{ID: 2, Wait: 1, Stage: t2Start, Holding: resN("x86_64", 1)},
		},
	}

	// Edge 0 of T1 is itself safe (it releases the licence), but admission
	// must hold for *every* choice of every task: T2 could still pick its
	// waiting edge while T1's choice alone cannot clear it... actually T1
	// edge 0 terminates and frees arm64, after which T2 always finishes on
	// either branch. So edge 0 is admitted; edge 1 keeps the deadlock
	// combination reachable and is unsafe.
	d0, err := Evaluate(pool, Action{TaskID: 1, Edge: 0})
	if err != nil {
		t.Fatalf("T1 edge0: %v", err)
	}
	if d0.Status != Admitted {
		t.Fatalf("T1 cooperative edge: want Admitted, got %s", d0.Status)
	}

	d1, err := Evaluate(pool, Action{TaskID: 1, Edge: 1})
	if err != nil {
		t.Fatalf("T1 edge1: %v", err)
	}
	if d1.Status != Unsafe {
		t.Fatalf("T1 waiting edge: want Unsafe, got %s", d1.Status)
	}
	// The witness must pin BOTH tasks to their waiting branches.
	if !reflect.DeepEqual(d1.Witness.Selection[1], []int{0}) {
		t.Fatalf("T1 witness path = %v, want [0] (its remaining wait edge)",
			d1.Witness.Selection[1])
	}
	if got := d1.Witness.Selection[2]; len(got) == 0 || got[0] != 1 {
		t.Fatalf("T2 witness path = %v, must start with waiting branch 1", got)
	}

	// Symmetry for T2.
	if d, _ := Evaluate(pool, Action{TaskID: 2, Edge: 0}); d.Status != Admitted {
		t.Fatalf("T2 cooperative edge: want Admitted, got %s", d.Status)
	}
	if d, _ := Evaluate(pool, Action{TaskID: 2, Edge: 1}); d.Status != Unsafe {
		t.Fatalf("T2 waiting edge: want Unsafe, got %s", d.Status)
	}

	// Only the two cooperative edges are safe; the longest-waiting task is
	// T1, so Select returns its edge 0.
	got, ok, err := Select(pool)
	if err != nil || !ok {
		t.Fatalf("Select: ok=%v err=%v", ok, err)
	}
	if got != (Action{TaskID: 1, Edge: 0}) {
		t.Fatalf("Select = %+v, want T1 edge 0", got)
	}
}

// TestThreeStagePipelineAcquireUseRelease checks a multi-stage pipeline where
// the same licence is acquired, used across stages, and released only at the
// final terminating edge.
func TestThreeStagePipeline(t *testing.T) {
	use := stage("use", edge(nil, nil, resN("arm64", 1)))
	prep := stage("prep", edge(use, nil, nil))
	entry := stage("entry", edge(prep, resN("arm64", 1), nil))

	pool := &Pool{
		Available: resN("arm64", 1),
		Tasks:     []*Task{{ID: 1, Stage: entry, Holding: Resources{}}},
	}
	cur := pool
	for i := 0; i < 3; i++ {
		d, err := Evaluate(cur, Action{TaskID: 1})
		if err != nil {
			t.Fatalf("step %d: %v", i, err)
		}
		if d.Status != Admitted {
			t.Fatalf("step %d: want Admitted, got %s", i, d.Status)
		}
		cur, err = Apply(cur, Action{TaskID: 1})
		if err != nil {
			t.Fatalf("apply step %d: %v", i, err)
		}
	}
	if len(cur.Tasks) != 0 {
		t.Fatalf("task should have terminated, %d remain", len(cur.Tasks))
	}
	if cur.Available["arm64"] != 1 {
		t.Fatalf("licence not restored: %d", cur.Available["arm64"])
	}
}

// TestMultipleLicencesOneArchitecture covers counts greater than one on a
// single architecture, including partial allocation and queuing.
func TestMultipleLicencesOneArchitecture(t *testing.T) {
	fin := stage("fin", edge(nil, nil, resN("arm64", 2)))
	s := stage("s", edge(fin, resN("arm64", 2), nil))

	pool := &Pool{
		Available: resN("arm64", 3),
		Tasks: []*Task{
			{ID: 1, Stage: s, Holding: Resources{}},
			{ID: 2, Stage: s, Holding: Resources{}},
		},
	}
	// T1 takes 2 of 3; T2 then needs 2 but only 1 is free -> queued.
	p1, err := Apply(pool, Action{TaskID: 1})
	if err != nil {
		t.Fatal(err)
	}
	if d, _ := Evaluate(p1, Action{TaskID: 2}); d.Status != Queued {
		t.Fatalf("T2 want Queued with only 1 free, got %s", d.Status)
	}
	// T1 releases at termination; T2 becomes admissible.
	p2, err := Apply(p1, Action{TaskID: 1})
	if err != nil {
		t.Fatal(err)
	}
	if d, _ := Evaluate(p2, Action{TaskID: 2}); d.Status != Admitted {
		t.Fatalf("T2 want Admitted after T1 release, got %s", d.Status)
	}
}
