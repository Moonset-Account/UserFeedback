package tensorplan_test

import (
	"reflect"
	"testing"

	"tensorplan"
)

// bruteState is an independent exhaustive BFS state for tiny address sets.
// Initial labels are the address IDs themselves.
type bruteState struct {
	addresses []int
	slots     []int
}

func bruteStateKey(addresses, slots []int) string {
	key := make([]byte, 0, len(addresses)+len(slots))
	// Values are in [-1,n-1] with n <= 4. Encoding +1 keeps the empty-slot
	// sentinel (-1) distinct from label zero.
	for _, value := range addresses {
		key = append(key, byte(value+1))
	}
	for _, value := range slots {
		key = append(key, byte(value+1))
	}
	return string(key)
}

func bruteEqualAddresses(got, want []int) bool {
	if len(got) != len(want) {
		return false
	}
	for i := range got {
		if got[i] != want[i] {
			return false
		}
	}
	return true
}

// bruteShortest returns the minimum number of primitive operations needed to
// reach the requested final address mapping. Slot contents are irrelevant at
// the goal. It exhausts the finite synthetic state graph.
func bruteShortest(n int, wanted []int, slotCount int) int {
	initialAddresses := make([]int, n)
	for i := range initialAddresses {
		initialAddresses[i] = i
	}
	initialSlots := make([]int, slotCount)
	for i := range initialSlots {
		initialSlots[i] = -1
	}

	start := bruteState{addresses: initialAddresses, slots: initialSlots}
	startKey := bruteStateKey(start.addresses, start.slots)
	distance := map[string]int{startKey: 0}
	queue := []bruteState{start}

	for len(queue) > 0 {
		current := queue[0]
		queue = queue[1:]
		key := bruteStateKey(current.addresses, current.slots)
		depth := distance[key]

		if bruteEqualAddresses(current.addresses, wanted) {
			return depth
		}

		enqueue := func(nextAddresses, nextSlots []int) {
			nextKey := bruteStateKey(nextAddresses, nextSlots)
			if _, seen := distance[nextKey]; seen {
				return
			}
			distance[nextKey] = depth + 1
			queue = append(queue, bruteState{addresses: nextAddresses, slots: nextSlots})
		}

		// Copy: any initialized address to any different address.
		for from := 0; from < n; from++ {
			for to := 0; to < n; to++ {
				if from == to {
					continue
				}
				nextAddresses := append([]int(nil), current.addresses...)
				nextAddresses[to] = current.addresses[from]
				enqueue(nextAddresses, current.slots)
			}
		}

		// Store: address value into a slot.
		for address := 0; address < n; address++ {
			for slot := 0; slot < slotCount; slot++ {
				nextSlots := append([]int(nil), current.slots...)
				nextSlots[slot] = current.addresses[address]
				enqueue(current.addresses, nextSlots)
			}
		}

		// Load: occupied slot into an address.
		for slot := 0; slot < slotCount; slot++ {
			if current.slots[slot] < 0 {
				continue
			}
			for address := 0; address < n; address++ {
				nextAddresses := append([]int(nil), current.addresses...)
				nextAddresses[address] = current.slots[slot]
				enqueue(nextAddresses, current.slots)
			}
		}
	}

	return -1
}

// TestBruteForceOptimalAllFunctionalMapsUpToFive independently enumerates
// every provenance function on one through five addresses. For each map it
// uses BFS to determine the minimum slot count (zero if copy-only reaches the
// goal, otherwise one) and the shortest operation count, then compares the
// planner's lexicographic result.
func TestBruteForceOptimalAllFunctionalMapsUpToFive(t *testing.T) {
	for n := 1; n <= 5; n++ {
		mapCount := 1
		for i := 0; i < n; i++ {
			mapCount *= n
		}

		for code := 0; code < mapCount; code++ {
			f := make([]int, n)
			digits := code
			for p := 0; p < n; p++ {
				f[p] = digits % n
				digits /= n
			}

			pairs := make([]tensorplan.Pair, n)
			for destination := 0; destination < n; destination++ {
				pairs[destination] = tensorplan.Pair{
					Source:      f[destination],
					Destination: destination,
				}
			}

			copyOnlyDistance := bruteShortest(n, f, 0)
			minimumSlots := 0
			expectedDistance := copyOnlyDistance
			if copyOnlyDistance < 0 {
				minimumSlots = 1
				expectedDistance = bruteShortest(n, f, 1)
			}
			if expectedDistance < 0 {
				t.Fatalf("n=%d f=%v: BFS found no one-slot plan", n, f)
			}

			plan, err := tensorplan.PlanPairs(pairs, minimumSlots)
			if err != nil {
				t.Fatalf("n=%d f=%v quota=%d: PlanPairs() error = %v", n, f, minimumSlots, err)
			}
			if plan.RequiredSlots != minimumSlots {
				t.Fatalf("n=%d f=%v: RequiredSlots=%d, BFS minimum=%d",
					n, f, plan.RequiredSlots, minimumSlots)
			}
			if len(plan.Operations) != expectedDistance {
				t.Fatalf("n=%d f=%v: planner emitted %d operations %v; BFS optimum=%d",
					n, f, len(plan.Operations), plan.Operations, expectedDistance)
			}
			verifyPlan(t, pairs, plan)
		}
	}
}

// TestOperationConstructorsAndValidation exercises the public operation
// vocabulary and plan validator directly.
func TestOperationConstructorsAndValidation(t *testing.T) {
	ops := []tensorplan.Operation{
		tensorplan.CopyOp(1, 2),
		tensorplan.StoreTempOp(3, 0),
		tensorplan.LoadTempOp(0, 4),
	}
	wantKinds := []tensorplan.OpKind{
		tensorplan.OpCopy,
		tensorplan.OpStoreTemp,
		tensorplan.OpLoadTemp,
	}
	for i, op := range ops {
		if op.Kind != wantKinds[i] {
			t.Fatalf("op %d kind = %q, want %q", i, op.Kind, wantKinds[i])
		}
		if op.String() == "" {
			t.Fatalf("op %d has empty String()", i)
		}
	}

	plan := &tensorplan.Plan{
		Operations:    ops,
		Addresses:     []int{1, 2, 3, 4},
		Quota:         1,
		RequiredSlots: 1,
	}
	if err := tensorplan.ValidatePlan(plan); err != nil {
		t.Fatalf("ValidatePlan() error = %v", err)
	}

	bad := &tensorplan.Plan{
		Operations:    []tensorplan.Operation{tensorplan.LoadTempOp(2, 1)},
		Addresses:     []int{1},
		Quota:         1,
		RequiredSlots: 0,
	}
	if err := tensorplan.ValidatePlan(bad); err == nil {
		t.Fatal("expected slot outside quota validation error")
	}

	if !reflect.DeepEqual(tensorplan.DistinctLabels([]int{7, 3}), map[int]int{7: 1, 3: 2}) {
		t.Fatalf("DistinctLabels ordering behavior changed unexpectedly")
	}
}
