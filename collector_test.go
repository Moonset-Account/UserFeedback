package heapreplayer

import (
	"reflect"
	"testing"
)

func idPtr(o ObjectID) *ObjectID { return &o }

// weakMap is a small helper to build expected weak-value maps.
func weakMap(entries map[string]*ObjectID) map[string]*ObjectID { return entries }

func checkRound(t *testing.T, got RoundReport, round int, wantWeak map[string]*ObjectID, wantCallbacks, wantFreed []ObjectID) {
	t.Helper()
	if got.Round != round {
		t.Errorf("round number = %d, want %d", got.Round, round)
	}
	if !reflect.DeepEqual(got.WeakValues, wantWeak) {
		t.Errorf("round %d weak values = %v, want %v", round, got.WeakValues, wantWeak)
	}
	if got.CallbackOrder == nil {
		got.CallbackOrder = []ObjectID{}
	}
	if !reflect.DeepEqual(got.CallbackOrder, wantCallbacks) {
		t.Errorf("round %d callbacks = %v, want %v", round, got.CallbackOrder, wantCallbacks)
	}
	if got.Freed == nil {
		got.Freed = []ObjectID{}
	}
	if !reflect.DeepEqual(got.Freed, wantFreed) {
		t.Errorf("round %d freed = %v, want %v", round, got.Freed, wantFreed)
	}
}

// TestCycleResurrectedByAddRoot covers a reference cycle that is unreachable
// from the roots: the finalizer of one member re-roots the cycle. The weak
// reference into the cycle is cleared in round 1 (before the callback runs)
// and stays cleared even though the target is resurrected.
func TestCycleResurrectedByAddRoot(t *testing.T) {
	in := Input{
		Objects: []ObjectID{1, 2},
		Edges:   map[ObjectID][]ObjectID{1: {2}, 2: {1}}, // cycle, no roots
		WeakRefs: []WeakRef{
			{Name: "w2", Target: 2},
		},
		Finalizers: map[ObjectID][]Action{
			1: {{Kind: ActionAddRoot, Obj: 1}},
		},
	}
	got := Replay(in)
	if len(got) != 2 {
		t.Fatalf("got %d rounds, want 2: %+v", len(got), got)
	}
	checkRound(t, got[0], 1,
		weakMap(map[string]*ObjectID{"w2": nil}),
		[]ObjectID{1}, []ObjectID{})
	// Round 2: the cycle is rooted, nothing left to do; w2 stays cleared.
	checkRound(t, got[1], 2,
		weakMap(map[string]*ObjectID{"w2": nil}),
		[]ObjectID{}, []ObjectID{})
}

// TestDeferredFinalizerAndNoSecondCallback is the interleaving scenario:
//   - F(2) is unreachable; its finalizer resurrects itself via a strong edge
//     from the root and cuts the root's edge to H(3).
//   - H's finalizer then runs in the next round and cuts the edge to F, so F
//     loses its root again. F is already finalized: it must be freed without
//     running its callback a second time.
func TestDeferredFinalizerAndNoSecondCallback(t *testing.T) {
	in := Input{
		Objects: []ObjectID{1, 2, 3},
		Roots:   []ObjectID{1},
		Edges:   map[ObjectID][]ObjectID{1: {3}}, // G->H
		WeakRefs: []WeakRef{
			{Name: "wF", Target: 2},
			{Name: "wH", Target: 3},
		},
		Finalizers: map[ObjectID][]Action{
			2: {
				{Kind: ActionAddEdge, From: 1, To: 2},    // resurrect F
				{Kind: ActionRemoveEdge, From: 1, To: 3}, // H loses its root
			},
			3: {
				{Kind: ActionRemoveEdge, From: 1, To: 2}, // F loses its root again
			},
		},
	}
	got := Replay(in)
	if len(got) != 3 {
		t.Fatalf("got %d rounds, want 3: %+v", len(got), got)
	}
	// Round 1: F unreachable -> wF cleared before callbacks; H still rooted.
	// F's callback runs; H becomes unreachable but its finalizer is deferred.
	checkRound(t, got[0], 1,
		weakMap(map[string]*ObjectID{"wF": nil, "wH": idPtr(3)}),
		[]ObjectID{2}, []ObjectID{})
	// Round 2: wH now cleared; H's callback removes the last edge to F.
	// Both F and H are unreachable and already finalized -> freed, and F's
	// callback must NOT run again.
	checkRound(t, got[1], 2,
		weakMap(map[string]*ObjectID{"wF": nil, "wH": nil}),
		[]ObjectID{3}, []ObjectID{2, 3})
	// Round 3: stable.
	checkRound(t, got[2], 3,
		weakMap(map[string]*ObjectID{"wF": nil, "wH": nil}),
		[]ObjectID{}, []ObjectID{})

	// Across the whole replay, object 2's callback ran exactly once.
	total := 0
	for _, r := range got {
		for _, o := range r.CallbackOrder {
			if o == 2 {
				total++
			}
		}
	}
	if total != 1 {
		t.Errorf("object 2 finalized %d times, want exactly 1", total)
	}
}

// TestUnreachableWithoutFinalizerFreedImmediately: objects without a
// finalizer are freed in the round they become unreachable; an object whose
// finalizer does not resurrect it is freed in the same round, right after
// its callback.
func TestUnreachableWithoutFinalizerFreedImmediately(t *testing.T) {
	in := Input{
		Objects: []ObjectID{1, 2, 3},
		Roots:   []ObjectID{1},
		WeakRefs: []WeakRef{
			{Name: "w1", Target: 1},
			{Name: "w2", Target: 2},
			{Name: "w3", Target: 3},
		},
		Finalizers: map[ObjectID][]Action{
			3: {}, // finalizer exists but does nothing
		},
	}
	got := Replay(in)
	if len(got) != 2 {
		t.Fatalf("got %d rounds, want 2: %+v", len(got), got)
	}
	checkRound(t, got[0], 1,
		weakMap(map[string]*ObjectID{"w1": idPtr(1), "w2": nil, "w3": nil}),
		[]ObjectID{3}, []ObjectID{2, 3})
	checkRound(t, got[1], 2,
		weakMap(map[string]*ObjectID{"w1": idPtr(1), "w2": nil, "w3": nil}),
		[]ObjectID{}, []ObjectID{})
}

// TestActionsOnDeadObjectsIgnored: a finalizer trying to root or link an
// object that was already freed must not resurrect it.
func TestActionsOnDeadObjectsIgnored(t *testing.T) {
	in := Input{
		Objects: []ObjectID{1, 2, 3, 4},
		Roots:   []ObjectID{1},
		Edges:   map[ObjectID][]ObjectID{1: {2}},
		Finalizers: map[ObjectID][]Action{
			// Round 1: 4 cuts 1->2, making 2 unreachable for round 2.
			4: {{Kind: ActionRemoveEdge, From: 1, To: 2}},
			// Round 2: 2 tries to resurrect 3, but 3 was freed in round 1.
			2: {
				{Kind: ActionAddRoot, Obj: 3},
				{Kind: ActionAddEdge, From: 1, To: 3},
			},
		},
	}
	got := Replay(in)
	if len(got) != 3 {
		t.Fatalf("got %d rounds, want 3: %+v", len(got), got)
	}
	checkRound(t, got[0], 1,
		weakMap(map[string]*ObjectID{}),
		[]ObjectID{4}, []ObjectID{3, 4})
	checkRound(t, got[1], 2,
		weakMap(map[string]*ObjectID{}),
		[]ObjectID{2}, []ObjectID{2})
	checkRound(t, got[2], 3,
		weakMap(map[string]*ObjectID{}),
		[]ObjectID{}, []ObjectID{})
	// Object 3 must never reappear: freed in round 1 and never rooted again.
	for _, r := range got[1:] {
		for _, o := range r.CallbackOrder {
			if o == 3 {
				t.Errorf("object 3 unexpectedly finalized after being freed")
			}
		}
	}
}

// TestCallbackOrderSortedByObjectNumber: the frozen pending list runs in
// ascending object-number order regardless of map iteration order.
func TestCallbackOrderSortedByObjectNumber(t *testing.T) {
	in := Input{
		Objects: []ObjectID{8, 3, 5},
		Finalizers: map[ObjectID][]Action{
			8: {},
			3: {},
			5: {},
		},
	}
	got := Replay(in)
	if len(got) != 2 {
		t.Fatalf("got %d rounds, want 2: %+v", len(got), got)
	}
	checkRound(t, got[0], 1,
		weakMap(map[string]*ObjectID{}),
		[]ObjectID{3, 5, 8}, []ObjectID{3, 5, 8})
}

// TestSelfLoopAndDuplicateEdges: self references and duplicate edges do not
// keep an unreachable object alive and do not confuse the collector.
func TestSelfLoopAndDuplicateEdges(t *testing.T) {
	in := Input{
		Objects: []ObjectID{1, 2},
		Roots:   []ObjectID{1},
		Edges: map[ObjectID][]ObjectID{
			1: {1, 1}, // self loop, duplicated
			2: {2},    // self loop on unreachable object
		},
		WeakRefs: []WeakRef{{Name: "w2", Target: 2}},
	}
	got := Replay(in)
	if len(got) != 2 {
		t.Fatalf("got %d rounds, want 2: %+v", len(got), got)
	}
	checkRound(t, got[0], 1,
		weakMap(map[string]*ObjectID{"w2": nil}),
		[]ObjectID{}, []ObjectID{2})
	checkRound(t, got[1], 2,
		weakMap(map[string]*ObjectID{"w2": nil}),
		[]ObjectID{}, []ObjectID{})
}

// TestEmptyAndStableInputs: an empty heap and a fully rooted heap both
// stabilize in a single quiet round.
func TestEmptyAndStableInputs(t *testing.T) {
	got := Replay(Input{})
	if len(got) != 1 {
		t.Fatalf("empty input: got %d rounds, want 1", len(got))
	}
	checkRound(t, got[0], 1, weakMap(map[string]*ObjectID{}), []ObjectID{}, []ObjectID{})

	got = Replay(Input{
		Objects:  []ObjectID{1, 2},
		Roots:    []ObjectID{1},
		Edges:    map[ObjectID][]ObjectID{1: {2}},
		WeakRefs: []WeakRef{{Name: "w2", Target: 2}},
	})
	if len(got) != 1 {
		t.Fatalf("stable input: got %d rounds, want 1", len(got))
	}
	checkRound(t, got[0], 1,
		weakMap(map[string]*ObjectID{"w2": idPtr(2)}),
		[]ObjectID{}, []ObjectID{})
}

// TestChainOfDeferredFinalizers: each finalizer cuts the root edge that
// keeps the next finalizer object alive, so callbacks cascade one per round
// in a fixed interleaved order.
func TestChainOfDeferredFinalizers(t *testing.T) {
	in := Input{
		Objects: []ObjectID{1, 2, 3, 4},
		Roots:   []ObjectID{1},
		Edges:   map[ObjectID][]ObjectID{1: {2, 3}},
		Finalizers: map[ObjectID][]Action{
			// 4 starts unreachable and triggers the cascade.
			4: {{Kind: ActionRemoveEdge, From: 1, To: 2}},
			2: {{Kind: ActionRemoveEdge, From: 1, To: 3}},
			3: {},
		},
	}
	got := Replay(in)
	if len(got) != 4 {
		t.Fatalf("got %d rounds, want 4: %+v", len(got), got)
	}
	checkRound(t, got[0], 1, weakMap(map[string]*ObjectID{}), []ObjectID{4}, []ObjectID{4})
	checkRound(t, got[1], 2, weakMap(map[string]*ObjectID{}), []ObjectID{2}, []ObjectID{2})
	checkRound(t, got[2], 3, weakMap(map[string]*ObjectID{}), []ObjectID{3}, []ObjectID{3})
	checkRound(t, got[3], 4, weakMap(map[string]*ObjectID{}), []ObjectID{}, []ObjectID{})
}

// TestInputNotMutated: Replay must not modify the caller's graph, roots or
// finalizers, so the same input can be replayed again identically.
func TestInputNotMutated(t *testing.T) {
	in := Input{
		Objects: []ObjectID{1, 2},
		Roots:   []ObjectID{1},
		Edges:   map[ObjectID][]ObjectID{1: {2}},
		Finalizers: map[ObjectID][]Action{
			2: {{Kind: ActionAddRoot, Obj: 2}},
		},
	}
	// Make 2 unreachable first by removing the edge in a trigger finalizer.
	in.Objects = []ObjectID{1, 2, 3}
	in.Finalizers[3] = []Action{{Kind: ActionRemoveEdge, From: 1, To: 2}}

	first := Replay(in)
	second := Replay(in)
	if !reflect.DeepEqual(first, second) {
		t.Errorf("replaying the same input twice gave different results:\nfirst:  %+v\nsecond: %+v", first, second)
	}
	if !reflect.DeepEqual(in.Edges, map[ObjectID][]ObjectID{1: {2}}) {
		t.Errorf("input edges mutated: %v", in.Edges)
	}
	if !reflect.DeepEqual(in.Roots, []ObjectID{1}) {
		t.Errorf("input roots mutated: %v", in.Roots)
	}
	// Sanity: 2 was resurrected by its own finalizer after 3 cut the edge.
	if len(first) != 3 {
		t.Fatalf("got %d rounds, want 3: %+v", len(first), first)
	}
	checkRound(t, first[1], 2, weakMap(map[string]*ObjectID{}), []ObjectID{2}, []ObjectID{})
}
