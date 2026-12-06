package buildpool

import (
	"reflect"
	"sort"
	"testing"
)

// ---------------------------------------------------------------------------
// Tiny stage-graph builder for synthetic data.
// ---------------------------------------------------------------------------

func stage(name string, edges ...*StageEdge) *Stage {
	s := &Stage{Name: name}
	for _, e := range edges {
		e.From = s
		s.Edges = append(s.Edges, e)
	}
	return s
}

func edge(to *Stage, acquire, release Resources) *StageEdge {
	return &StageEdge{To: to, Acquire: acquire, Release: release}
}

// resN builds Resources from alternating key/value pairs.
func resN(kv ...interface{}) Resources {
	r := Resources{}
	for i := 0; i < len(kv); i += 2 {
		r[kv[i].(string)] = kv[i+1].(int)
	}
	return r
}

func sortedActions(acts []Action) []Action {
	out := append([]Action(nil), acts...)
	sort.Slice(out, func(i, j int) bool {
		if out[i].TaskID != out[j].TaskID {
			return out[i].TaskID < out[j].TaskID
		}
		return out[i].Edge < out[j].Edge
	})
	return out
}

// ---------------------------------------------------------------------------
// 1. Normal single-path flow: grant, move, release at the end.
// ---------------------------------------------------------------------------

func TestSingleTaskHappyPath(t *testing.T) {
	// start --acquire arm64--> mid --release arm64, terminate--> (nil)
	mid := stage("mid", edge(nil, nil, resN("arm64", 1)))
	start := stage("start", edge(mid, resN("arm64", 1), nil))

	pool := &Pool{
		Available: resN("arm64", 1),
		Tasks:     []*Task{{ID: 1, Wait: 3, Stage: start, Holding: Resources{}}},
	}

	d, err := Evaluate(pool, Action{TaskID: 1, Edge: 0})
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if d.Status != Admitted {
		t.Fatalf("want Admitted, got %s", d.Status)
	}

	next, err := Apply(pool, Action{TaskID: 1, Edge: 0})
	if err != nil {
		t.Fatalf("Apply: %v", err)
	}
	if got := next.Available["arm64"]; got != 0 {
		t.Fatalf("free arm64 = %d, want 0", got)
	}
	if got := next.Tasks[0].Holding["arm64"]; got != 1 {
		t.Fatalf("held arm64 = %d, want 1", got)
	}
	if next.Tasks[0].Stage.Name != "mid" {
		t.Fatalf("stage = %q, want mid", next.Tasks[0].Stage.Name)
	}

	// Releasing edge frees the licence, then the terminating edge removes
	// the task.
	d2, err := Evaluate(next, Action{TaskID: 1, Edge: 0})
	if err != nil {
		t.Fatalf("Evaluate release edge: %v", err)
	}
	if d2.Status != Admitted {
		t.Fatalf("release edge want Admitted, got %s", d2.Status)
	}
	finished, err := Apply(next, Action{TaskID: 1, Edge: 0})
	if err != nil {
		t.Fatalf("Apply release edge: %v", err)
	}
	if len(finished.Tasks) != 0 {
		t.Fatalf("want no active tasks, got %d", len(finished.Tasks))
	}
	if got := finished.Available["arm64"]; got != 1 {
		t.Fatalf("free arm64 after finish = %d, want 1", got)
	}
}

// ---------------------------------------------------------------------------
// 2. Queued: licence not free right now, but admitting it later would be safe.
// ---------------------------------------------------------------------------

func TestQueuedNotUnsafe(t *testing.T) {
	end := stage("end")
	need := stage("need", edge(end, nil, resN("arm64", 1)))
	start := stage("start", edge(need, resN("arm64", 1), nil))

	pool := &Pool{
		Available: resN("arm64", 0), // nothing free
		Tasks:     []*Task{{ID: 7, Wait: 1, Stage: start, Holding: Resources{}}},
	}
	d, err := Evaluate(pool, Action{TaskID: 7})
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if d.Status != Queued || d.Witness != nil {
		t.Fatalf("want Queued without witness, got %s witness=%v", d.Status, d.Witness)
	}
	if _, err := Apply(pool, Action{TaskID: 7}); err == nil {
		t.Fatal("Apply on a queued action must fail")
	}
}

// ---------------------------------------------------------------------------
// 3. Classic circular wait across two architectures: affordable but unsafe.
// ---------------------------------------------------------------------------

func TestCircularWaitIsUnsafeWithWitness(t *testing.T) {
	// Exactly one licence of each architecture, both currently held.
	// T1 holds arm64; its preparation action enters t1-block for free, and
	// from there its terminating edge needs the x86_64 held by T2.
	// T2 holds x86_64; its preparation action enters t2-block for free, and
	// from there its terminating edge needs the arm64 held by T1.
	// The preparation actions are affordable now, but granting either one
	// cannot change the permanent circular wait that already exists.
	t1Block := stage("t1-block", edge(nil, resN("x86_64", 1), nil))
	t1Start := stage("t1-start", edge(t1Block, nil, nil))

	t2Block := stage("t2-block", edge(nil, resN("arm64", 1), nil))
	t2Start := stage("t2-start", edge(t2Block, nil, nil))

	pool := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Wait: 5, Stage: t1Start, Holding: resN("arm64", 1)},
			{ID: 2, Wait: 2, Stage: t2Start, Holding: resN("x86_64", 1)},
		},
	}

	// No safe action exists.
	safe, err := SafeActions(pool)
	if err != nil {
		t.Fatalf("SafeActions: %v", err)
	}
	if len(safe) != 0 {
		t.Fatalf("want no safe actions, got %v", safe)
	}

	d, err := Evaluate(pool, Action{TaskID: 1})
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if d.Status != Unsafe {
		t.Fatalf("want Unsafe, got %s", d.Status)
	}
	if d.Witness == nil {
		t.Fatal("unsafe decision must carry a witness")
	}
	// The witness is computed on the hypothetical post-action pool, where
	// T1 has already entered t1-block, so its remaining path is one edge
	// [0]; T2 still has its two edges [0 0].
	if !reflect.DeepEqual(d.Witness.Selection[1], []int{0}) ||
		!reflect.DeepEqual(d.Witness.Selection[2], []int{0, 0}) {
		t.Fatalf("unexpected witness selection: %v", d.Witness.Selection)
	}
	ids := map[int]bool{}
	for _, b := range d.Witness.Blocked {
		ids[b.TaskID] = true
		if len(b.Wants) == 0 {
			t.Fatalf("blocked task %d should record what it wants", b.TaskID)
		}
	}
	if !ids[1] || !ids[2] {
		t.Fatalf("witness must list both blocked tasks, got %v", d.Witness.Blocked)
	}
}

// ---------------------------------------------------------------------------
// 4. Branching task: one branch safe, the other leads to a dead end. The
//    unsafe branch must be refused even though it is affordable now.
// ---------------------------------------------------------------------------

func TestBranchOneSafeOneUnsafe(t *testing.T) {
	// One arm64 licence, held by T1; no free licences of either kind.
	// T2 holds x86_64 and will later need arm64 to finish.
	// T1's preparation action is free and enters a branch point where T1
	// chooses its compilation path at runtime:
	//   edge 0 -> block-stage that terminates needing x86_64 (held by T2),
	//             while T2 needs the arm64 held by T1: circular wait.
	//   edge 1 -> release arm64 and terminate: T2 then acquires arm64 and
	//             everything finishes.
	// Because the admission must remain safe for *every* runtime choice,
	// edge 0 of the preparation action is unsafe and the witness records
	// branch 0; edge 1 is safe.
	t2Block := stage("t2-block", edge(nil, resN("arm64", 1), nil))
	t2Start := stage("t2-start", edge(t2Block, nil, nil))

	t1DeadEnd := stage("t1-dead-end", edge(nil, resN("x86_64", 1), nil))
	safeEnd := stage("safe-end")
	branch := stage("branch",
		edge(t1DeadEnd, nil, nil),            // runtime path 0: deadlocks
		edge(safeEnd, nil, resN("arm64", 1)), // runtime path 1: frees T2
	)
	prep := stage("prep", edge(branch, nil, nil))

	pool := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Wait: 9, Stage: prep, Holding: resN("arm64", 1)},
			{ID: 2, Wait: 1, Stage: t2Start, Holding: resN("x86_64", 1)},
		},
	}

	d, err := Evaluate(pool, Action{TaskID: 1, Edge: 0})
	if err != nil {
		t.Fatalf("Evaluate prep edge: %v", err)
	}
	if d.Status != Unsafe {
		t.Fatalf("want Unsafe because runtime branch 0 deadlocks, got %s", d.Status)
	}
	if d.Witness == nil || d.Witness.Selection[1][0] != 0 {
		t.Fatalf("witness must show T1 selecting branch 0, got %+v", d.Witness)
	}
	// Both blocked tasks must appear in the mutual-wait snapshot.
	ids := map[int]bool{}
	for _, b := range d.Witness.Blocked {
		ids[b.TaskID] = true
	}
	if !ids[1] || !ids[2] {
		t.Fatalf("witness must list both blocked tasks, got %v", d.Witness.Blocked)
	}

	// From the branch point itself, the releasing branch is safe to take.
	atBranch := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Wait: 9, Stage: branch, Holding: resN("arm64", 1)},
			{ID: 2, Wait: 1, Stage: t2Start, Holding: resN("x86_64", 1)},
		},
	}
	d1, err := Evaluate(atBranch, Action{TaskID: 1, Edge: 1})
	if err != nil {
		t.Fatalf("Evaluate safe branch: %v", err)
	}
	if d1.Status != Admitted {
		t.Fatalf("releasing branch: want Admitted, got %s", d1.Status)
	}
	safe, err := SafeActions(atBranch)
	if err != nil {
		t.Fatalf("SafeActions: %v", err)
	}
	if !reflect.DeepEqual(safe, []Action{{TaskID: 1, Edge: 1}}) {
		t.Fatalf("only the releasing branch should be safe, got %v", safe)
	}
}

// ---------------------------------------------------------------------------
// 5. Select picks the longest-waiting task; ties broken by ID then edge.
// ---------------------------------------------------------------------------

func TestSelectLongestWaitThenID(t *testing.T) {
	end := stage("end")
	s := stage("s", edge(end, resN("arm64", 1), nil))

	pool := &Pool{
		Available: resN("arm64", 2),
		Tasks: []*Task{
			{ID: 3, Wait: 4, Stage: s, Holding: Resources{}},
			{ID: 1, Wait: 9, Stage: s, Holding: Resources{}}, // oldest
			{ID: 2, Wait: 9, Stage: s, Holding: Resources{}}, // same age, higher ID
		},
	}
	got, ok, err := Select(pool)
	if err != nil || !ok {
		t.Fatalf("Select: ok=%v err=%v", ok, err)
	}
	if got != (Action{TaskID: 1, Edge: 0}) {
		t.Fatalf("want task 1 (oldest, smallest ID among ties), got %+v", got)
	}
}

func TestSelectEdgeTieBreak(t *testing.T) {
	end := stage("end")
	s := stage("s",
		edge(end, resN("arm64", 1), nil),
		edge(end, resN("arm64", 1), nil),
	)
	pool := &Pool{
		Available: resN("arm64", 2),
		Tasks:     []*Task{{ID: 1, Wait: 0, Stage: s, Holding: Resources{}}},
	}
	got, ok, err := Select(pool)
	if err != nil || !ok {
		t.Fatalf("Select: ok=%v err=%v", ok, err)
	}
	if got.Edge != 0 {
		t.Fatalf("want edge 0 on tie, got edge %d", got.Edge)
	}
}

func TestSelectNoSafeAction(t *testing.T) {
	end := stage("end")
	s := stage("s", edge(end, resN("arm64", 1), nil))
	pool := &Pool{
		Available: Resources{},
		Tasks:     []*Task{{ID: 1, Wait: 0, Stage: s, Holding: Resources{}}},
	}
	if _, ok, err := Select(pool); err != nil || ok {
		t.Fatalf("want ok=false, got ok=%v err=%v", ok, err)
	}
}

// ---------------------------------------------------------------------------
// 6. Interleaving: two tasks sharing one licence interleave safely, and a
//    greedy deadlock state is escaped because the safe order exists.
// ---------------------------------------------------------------------------

func TestInterleavedTasksShareOneLicence(t *testing.T) {
	// Each task: acquire arm64 -> release arm64, terminate. Only one
	// licence. Running them sequentially always works, so every affordable
	// action is safe.
	hold := stage("hold", edge(nil, nil, resN("arm64", 1)))
	entry := stage("entry", edge(hold, resN("arm64", 1), nil))

	pool := &Pool{
		Available: resN("arm64", 1),
		Tasks: []*Task{
			{ID: 1, Wait: 2, Stage: entry, Holding: Resources{}},
			{ID: 2, Wait: 1, Stage: entry, Holding: Resources{}},
		},
	}
	safe, err := SafeActions(pool)
	if err != nil {
		t.Fatalf("SafeActions: %v", err)
	}
	want := []Action{{TaskID: 1, Edge: 0}, {TaskID: 2, Edge: 0}}
	if !reflect.DeepEqual(sortedActions(safe), want) {
		t.Fatalf("safe = %v, want %v", safe, want)
	}

	// Drive task 1 all the way through, then task 2.
	p1, err := Apply(pool, Action{TaskID: 1})
	if err != nil {
		t.Fatal(err)
	}
	// Now task 2 must be queued (licence held by task 1), not unsafe.
	d2, err := Evaluate(p1, Action{TaskID: 2})
	if err != nil {
		t.Fatal(err)
	}
	if d2.Status != Queued {
		t.Fatalf("task 2 want Queued while task 1 holds the licence, got %s", d2.Status)
	}
	p1b, err := Apply(p1, Action{TaskID: 1}) // release + finish
	if err != nil {
		t.Fatal(err)
	}
	if len(p1b.Tasks) != 1 || p1b.Tasks[0].ID != 2 {
		t.Fatalf("only task 2 should remain, got %+v", p1b.Tasks)
	}
	if p1b.Available["arm64"] != 1 {
		t.Fatalf("licence not returned: %d", p1b.Available["arm64"])
	}
	p2, err := Apply(p1b, Action{TaskID: 2})
	if err != nil {
		t.Fatal(err)
	}
	p2b, err := Apply(p2, Action{TaskID: 2})
	if err != nil {
		t.Fatal(err)
	}
	if len(p2b.Tasks) != 0 || p2b.Available["arm64"] != 1 {
		t.Fatalf("pool not drained cleanly: tasks=%d free=%v", len(p2b.Tasks), p2b.Available)
	}
}

// ---------------------------------------------------------------------------
// 7. All branches safe: branch choices must not cause false refusals.
// ---------------------------------------------------------------------------

func TestAllBranchesSafe(t *testing.T) {
	endA := stage("endA")
	endB := stage("endB")
	// Both branches need one arm64 and there are two licences; one task only.
	root := stage("root",
		edge(endA, resN("arm64", 1), nil),
		edge(endB, resN("arm64", 1), nil),
	)
	pool := &Pool{
		Available: resN("arm64", 2),
		Tasks:     []*Task{{ID: 1, Wait: 0, Stage: root, Holding: Resources{}}},
	}
	safe, err := SafeActions(pool)
	if err != nil {
		t.Fatal(err)
	}
	if len(safe) != 2 {
		t.Fatalf("both branches should be safe, got %v", safe)
	}
}

// ---------------------------------------------------------------------------
// 8. Release mid-path unblocks a queued task: queued is temporary.
// ---------------------------------------------------------------------------

func TestReleaseUnblocksQueuedTask(t *testing.T) {
	fin := stage("fin")
	holder := stage("holder", edge(fin, nil, resN("arm64", 1)))
	entry := stage("entry", edge(holder, resN("arm64", 1), nil))

	pool := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Wait: 5, Stage: holder, Holding: resN("arm64", 1)},
			{ID: 2, Wait: 1, Stage: entry, Holding: Resources{}},
		},
	}
	if d, _ := Evaluate(pool, Action{TaskID: 2}); d.Status != Queued {
		t.Fatalf("task 2 should be queued, got %s", d.Status)
	}
	released, err := Apply(pool, Action{TaskID: 1})
	if err != nil {
		t.Fatal(err)
	}
	if d, _ := Evaluate(released, Action{TaskID: 2}); d.Status != Admitted {
		t.Fatalf("task 2 should be admissible after release, got %s", d.Status)
	}
}

// ---------------------------------------------------------------------------
// 9. Validation and boundary inputs.
// ---------------------------------------------------------------------------

func TestValidationErrors(t *testing.T) {
	end := stage("end")
	good := stage("good", edge(end, resN("arm64", 1), nil))

	cases := []struct {
		name string
		pool *Pool
		act  Action
	}{
		{"nil pool", nil, Action{TaskID: 1}},
		{"negative free", &Pool{Available: resN("arm64", -1), Tasks: []*Task{{ID: 1, Stage: good}}}, Action{TaskID: 1}},
		{"duplicate task id", &Pool{
			Available: Resources{},
			Tasks:     []*Task{{ID: 1, Stage: good}, {ID: 1, Stage: good}},
		}, Action{TaskID: 1}},
		{"unknown task", &Pool{Available: Resources{}, Tasks: []*Task{{ID: 1, Stage: good}}}, Action{TaskID: 99}},
		{"edge out of range", &Pool{Available: Resources{}, Tasks: []*Task{{ID: 1, Stage: good}}}, Action{TaskID: 1, Edge: 7}},
		{"negative edge", &Pool{Available: Resources{}, Tasks: []*Task{{ID: 1, Stage: good}}}, Action{TaskID: 1, Edge: -1}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := Evaluate(tc.pool, tc.act); err == nil {
				t.Fatal("expected error")
			}
		})
	}
}

func TestCycleRejected(t *testing.T) {
	a := &Stage{Name: "a"}
	b := stage("b", edge(a, nil, nil))
	a.Edges = []*StageEdge{{From: a, To: b}}
	pool := &Pool{Available: Resources{}, Tasks: []*Task{{ID: 1, Stage: a}}}
	if _, err := SafeActions(pool); err == nil {
		t.Fatal("cycle in stage graph must be rejected")
	}
}

func TestOverReleaseRejected(t *testing.T) {
	end := stage("end")
	s := stage("s", edge(end, nil, resN("arm64", 2))) // releases 2 while holding 0
	pool := &Pool{
		Available: resN("arm64", 2),
		Tasks:     []*Task{{ID: 1, Stage: s, Holding: Resources{}}},
	}
	if _, err := Apply(pool, Action{TaskID: 1}); err == nil {
		t.Fatal("releasing more licences than held must fail")
	}
}

// ---------------------------------------------------------------------------
// 10. Release helper for tasks already parked at a terminal stage.
// ---------------------------------------------------------------------------

func TestReleaseTerminalTask(t *testing.T) {
	terminal := stage("terminal")
	pool := &Pool{
		Available: Resources{},
		Tasks:     []*Task{{ID: 4, Stage: terminal, Holding: resN("x86_64", 3)}},
	}
	out, err := Release(pool, 4)
	if err != nil {
		t.Fatal(err)
	}
	if len(out.Tasks) != 0 || out.Available["x86_64"] != 3 {
		t.Fatalf("unexpected pool after release: %+v", out)
	}
	if _, err := Release(pool, 404); err == nil {
		t.Fatal("releasing unknown task must fail")
	}
}

// ---------------------------------------------------------------------------
// 11. Diamond DAG: shared successor stage, all routes must stay completable.
// ---------------------------------------------------------------------------

func TestDiamondBranches(t *testing.T) {
	merge := stage("merge", edge(stage("done"), resN("arm64", 1), nil))
	left := stage("left", edge(merge, nil, nil))
	right := stage("right", edge(merge, nil, nil))
	root := stage("root",
		edge(left, nil, nil),
		edge(right, nil, nil),
	)
	pool := &Pool{
		Available: resN("arm64", 1),
		Tasks:     []*Task{{ID: 1, Stage: root, Holding: Resources{}}},
	}
	safe, err := SafeActions(pool)
	if err != nil {
		t.Fatal(err)
	}
	if len(safe) != 2 {
		t.Fatalf("both diamond branches should be admissible, got %v", safe)
	}
	// After taking edge 0, paths continue left->merge->done and still finish.
	next, err := Apply(pool, Action{TaskID: 1, Edge: 0})
	if err != nil {
		t.Fatal(err)
	}
	again, err := SafeActions(next)
	if err != nil {
		t.Fatal(err)
	}
	if len(again) != 1 {
		t.Fatalf("one continuation expected, got %v", again)
	}
}

// ---------------------------------------------------------------------------
// 12. Determinism: repeated evaluation returns identical decisions.
// ---------------------------------------------------------------------------

func TestDeterministicDecisions(t *testing.T) {
	t1Block := stage("t1-block", edge(nil, resN("x86_64", 1), nil))
	t1Start := stage("t1-start", edge(t1Block, nil, nil))
	t2Block := stage("t2-block", edge(nil, resN("arm64", 1), nil))
	t2Start := stage("t2-start", edge(t2Block, nil, nil))
	pool := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Stage: t1Start, Holding: resN("arm64", 1)},
			{ID: 2, Stage: t2Start, Holding: resN("x86_64", 1)},
		},
	}
	d1, _ := Evaluate(pool, Action{TaskID: 1})
	d2, _ := Evaluate(pool, Action{TaskID: 1})
	if d1.Status != d2.Status {
		t.Fatal("non-deterministic status")
	}
	if d1.Witness == nil || !reflect.DeepEqual(d1.Witness.Blocked, d2.Witness.Blocked) {
		t.Fatal("non-deterministic or missing witness")
	}
}
