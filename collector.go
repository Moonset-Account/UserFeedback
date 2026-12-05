// Package heapreplayer implements a replayable heap collector for object
// graphs with cycles, weak references and finalization callbacks.
//
// Each collection round:
//  1. computes the objects unreachable from the roots via strong edges;
//  2. clears ordinary weak references pointing at unreachable objects
//     (clearing is permanent, as in real GCs);
//  3. freezes the round's pending list: unreachable objects whose finalizer
//     has never run, ordered by object number;
//  4. runs the pending finalizers in that fixed order — during the callback
//     phase the pending objects and their strongly reachable subgraphs are
//     still accessible, so callback actions (add root, remove edge, add
//     strong edge) may reference them;
//  5. recomputes liveness and frees unreachable objects, except objects
//     whose finalizer has not run yet (they are deferred to a later round).
//
// A finalized object that is resurrected and later becomes unreachable again
// is freed without running its callback a second time.
package heapreplayer

import "sort"

// ObjectID identifies an object in the heap graph.
type ObjectID int

// ActionKind is the kind of a finalizer action.
type ActionKind int

const (
	// ActionAddRoot adds Obj to the root set.
	ActionAddRoot ActionKind = iota
	// ActionRemoveEdge removes the strong edge From -> To.
	ActionRemoveEdge
	// ActionAddEdge adds a strong edge From -> To.
	ActionAddEdge
)

// Action is one deterministic step executed by a finalizer callback.
// Actions within a finalizer run in slice order; the order of finalizers
// themselves is fixed by object number, so the whole replay is deterministic.
type Action struct {
	Kind ActionKind
	Obj  ObjectID // target object for ActionAddRoot
	From ObjectID // edge source for ActionRemoveEdge / ActionAddEdge
	To   ObjectID // edge target for ActionRemoveEdge / ActionAddEdge
}

// WeakRef is an ordinary (non-finalization) weak reference.
type WeakRef struct {
	Name   string
	Target ObjectID
}

// Input describes the heap to replay.
type Input struct {
	Objects []ObjectID
	// Edges holds strong references: Edges[a] contains b iff a strongly
	// references b. Duplicate and self edges are allowed.
	Edges map[ObjectID][]ObjectID
	Roots []ObjectID
	// WeakRefs are read (and possibly cleared) every round.
	WeakRefs []WeakRef
	// Finalizers maps an object to the actions of its finalizer callback.
	// Objects without an entry have no finalizer.
	Finalizers map[ObjectID][]Action
}

// RoundReport describes one collection round.
type RoundReport struct {
	Round int
	// WeakValues holds the read value of every declared weak reference for
	// this round, keyed by reference name. A nil value means the reference
	// was cleared (its target was unreachable at the start of the round, or
	// it was cleared in an earlier round — clearing is permanent).
	WeakValues map[string]*ObjectID
	// CallbackOrder lists the objects whose finalizers ran this round, in
	// execution order (ascending object number).
	CallbackOrder []ObjectID
	// Freed lists the objects released at the end of this round, in
	// ascending object number.
	Freed []ObjectID
}

// Replay runs collection rounds until the heap is stable (a round runs no
// callback and frees nothing) and returns one report per round. The final
// report is the stabilizing round and always has empty CallbackOrder and
// Freed. The input is not modified.
func Replay(in Input) []RoundReport {
	// Defensive copies so the caller's data is never mutated.
	alive := make(map[ObjectID]bool, len(in.Objects))
	for _, o := range in.Objects {
		alive[o] = true
	}
	edges := make(map[ObjectID]map[ObjectID]bool, len(in.Edges))
	for from, tos := range in.Edges {
		if edges[from] == nil {
			edges[from] = make(map[ObjectID]bool, len(tos))
		}
		for _, to := range tos {
			edges[from][to] = true
		}
	}
	roots := make(map[ObjectID]bool, len(in.Roots))
	for _, r := range in.Roots {
		roots[r] = true
	}
	finalized := make(map[ObjectID]bool, len(in.Finalizers))
	clearedWeak := make(map[string]bool, len(in.WeakRefs))

	var reports []RoundReport
	for round := 1; ; round++ {
		reachable := reach(roots, edges, alive)

		// Step 2: read weak references, clearing those whose target is
		// unreachable (or already gone). Clearing is permanent.
		weakValues := make(map[string]*ObjectID, len(in.WeakRefs))
		for _, w := range in.WeakRefs {
			var v *ObjectID
			switch {
			case clearedWeak[w.Name]:
				// already cleared in a previous round
			case !alive[w.Target]:
				clearedWeak[w.Name] = true
			case !reachable[w.Target]:
				clearedWeak[w.Name] = true
			default:
				t := w.Target
				v = &t
			}
			weakValues[w.Name] = v
		}

		// Step 3: freeze this round's pending finalizer list, ordered by
		// object number.
		var pending []ObjectID
		for o := range alive {
			if reachable[o] || finalized[o] {
				continue
			}
			if _, has := in.Finalizers[o]; !has {
				continue
			}
			pending = append(pending, o)
		}
		sort.Slice(pending, func(i, j int) bool { return pending[i] < pending[j] })

		// Step 4: run the frozen callbacks in order. Pending objects are
		// still in `alive`, so they and their strong subgraphs remain
		// accessible to the actions.
		for _, o := range pending {
			finalized[o] = true
			for _, act := range in.Finalizers[o] {
				apply(act, alive, roots, edges)
			}
		}

		// Step 5: recompute liveness and free unreachable objects whose
		// finalizer has already run (or never existed). Unreachable objects
		// with a still-pending finalizer survive until a later round.
		reachable = reach(roots, edges, alive)
		var freed []ObjectID
		for o := range alive {
			if reachable[o] {
				continue
			}
			_, hasFin := in.Finalizers[o]
			if hasFin && !finalized[o] {
				continue // finalizer deferred to a later round
			}
			freed = append(freed, o)
		}
		sort.Slice(freed, func(i, j int) bool { return freed[i] < freed[j] })
		for _, o := range freed {
			delete(alive, o)
		}

		reports = append(reports, RoundReport{
			Round:         round,
			WeakValues:    weakValues,
			CallbackOrder: pending,
			Freed:         freed,
		})

		if len(pending) == 0 && len(freed) == 0 {
			break
		}
	}
	return reports
}

// reach returns the set of live objects reachable from roots via strong
// edges. Only objects in alive are considered.
func reach(roots map[ObjectID]bool, edges map[ObjectID]map[ObjectID]bool, alive map[ObjectID]bool) map[ObjectID]bool {
	seen := make(map[ObjectID]bool, len(alive))
	stack := make([]ObjectID, 0, len(roots))
	for r := range roots {
		if alive[r] && !seen[r] {
			seen[r] = true
			stack = append(stack, r)
		}
	}
	for len(stack) > 0 {
		o := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		for to := range edges[o] {
			if alive[to] && !seen[to] {
				seen[to] = true
				stack = append(stack, to)
			}
		}
	}
	return seen
}

// apply executes one finalizer action. Actions referencing dead objects are
// ignored: freed memory cannot be resurrected.
func apply(act Action, alive map[ObjectID]bool, roots map[ObjectID]bool, edges map[ObjectID]map[ObjectID]bool) {
	switch act.Kind {
	case ActionAddRoot:
		if alive[act.Obj] {
			roots[act.Obj] = true
		}
	case ActionAddEdge:
		if !alive[act.From] || !alive[act.To] {
			return
		}
		if edges[act.From] == nil {
			edges[act.From] = make(map[ObjectID]bool)
		}
		edges[act.From][act.To] = true
	case ActionRemoveEdge:
		if edges[act.From] != nil {
			delete(edges[act.From], act.To)
		}
	}
}
