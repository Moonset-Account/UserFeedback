package tensorplan_test

import (
	"errors"
	"math/rand"
	"reflect"
	"testing"

	"tensorplan"
)

func mustPairs(t *testing.T, source, destination tensorplan.View) []tensorplan.Pair {
	t.Helper()
	pairs, err := tensorplan.EnumeratePairs(source, destination)
	if err != nil {
		t.Fatalf("EnumeratePairs() error = %v", err)
	}
	return pairs
}

func verifyPlan(t *testing.T, pairs []tensorplan.Pair, plan *tensorplan.Plan) *tensorplan.Report {
	t.Helper()
	report, err := tensorplan.VerifyPlan(pairs, plan, nil)
	if err != nil {
		t.Fatalf("VerifyPlan() error = %v", err)
	}
	if !report.OK {
		t.Fatalf("plan verification failed: %+v", report.Mismatches)
	}
	return report
}

func TestViewRowMajorSignedStridesAndBroadcast(t *testing.T) {
	tests := []struct {
		name string
		view tensorplan.View
		want []int
	}{
		{
			name: "row major 2x3",
			view: tensorplan.View{Shape: []int{2, 3}, Offset: 10, Strides: []int{3, 1}},
			want: []int{10, 11, 12, 13, 14, 15},
		},
		{
			name: "negative row stride flips rows",
			view: tensorplan.View{Shape: []int{2, 2}, Offset: 10, Strides: []int{-2, 1}},
			want: []int{10, 11, 8, 9},
		},
		{
			name: "transposed stride order",
			view: tensorplan.View{Shape: []int{3, 2}, Offset: 0, Strides: []int{1, 3}},
			want: []int{0, 3, 1, 4, 2, 5},
		},
		{
			name: "zero stride broadcasts same addresses",
			view: tensorplan.View{Shape: []int{3, 2}, Offset: 0, Strides: []int{0, 1}},
			want: []int{0, 1, 0, 1, 0, 1},
		},
		{
			name: "negative last stride flips columns",
			view: tensorplan.View{Shape: []int{2, 3}, Offset: 5, Strides: []int{3, -1}},
			want: []int{5, 4, 3, 8, 7, 6},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			pairs := mustPairs(t, tt.view, tt.view)
			got := make([]int, len(pairs))
			for i, pair := range pairs {
				if pair.Source != pair.Destination {
					t.Fatalf("self enumeration pair %d = %+v, want equal addresses", i, pair)
				}
				got[i] = pair.Source
			}
			if !reflect.DeepEqual(got, tt.want) {
				t.Fatalf("addresses = %v, want %v", got, tt.want)
			}

			lo, hi, err := tt.view.Bounds()
			if err != nil {
				t.Fatalf("Bounds() error = %v", err)
			}
			if lo > tt.want[0] || hi < tt.want[len(tt.want)-1] {
				t.Fatalf("Bounds() = (%d,%d) does not contain enumerated endpoints", lo, hi)
			}
		})
	}
}

func TestPlanDisjointViewsUsesNoSlots(t *testing.T) {
	source := tensorplan.View{Shape: []int{2, 3}, Offset: 0, Strides: []int{3, 1}}
	destination := tensorplan.View{Shape: []int{2, 3}, Offset: 10, Strides: []int{3, 1}}
	pairs := mustPairs(t, source, destination)

	plan, err := tensorplan.PlanViewCopy(source, destination, 0)
	if err != nil {
		t.Fatalf("PlanViewCopy() error = %v", err)
	}
	if plan.RequiredSlots != 0 || plan.Cycles != 0 {
		t.Fatalf("stats slots=%d cycles=%d, want 0/0", plan.RequiredSlots, plan.Cycles)
	}
	if plan.MoveCount != 6 || plan.CopyCount != 6 || plan.StoreCount != 0 || plan.LoadCount != 0 {
		t.Fatalf("counts=%+v, want six copies and no temp ops", plan)
	}
	if !plan.Optimal || plan.MinimumMoveCount != 6 {
		t.Fatalf("optimality stats plan=%+v", plan)
	}
	verifyPlan(t, pairs, plan)

	simulator := tensorplan.NewSimulator(tensorplan.DistinctLabels(plan.Addresses))
	if err := simulator.Run(plan.Operations); err != nil {
		t.Fatalf("simulation error = %v", err)
	}
	// Sorted addresses are 0..5 and 10..15; address 0 has synthetic label 1.
	if got := simulator.Values[10]; got != 1 {
		t.Fatalf("destination 10 label = %d, want original source-0 label 1", got)
	}
}

func TestPlanNegativeStrideFlipClosedRingUsesOneReusedSlot(t *testing.T) {
	source := tensorplan.View{Shape: []int{3}, Offset: 0, Strides: []int{1}}
	destination := tensorplan.View{Shape: []int{3}, Offset: 2, Strides: []int{-1}}
	pairs := mustPairs(t, source, destination)

	wantOperations := []tensorplan.Operation{
		tensorplan.StoreTempOp(0, 0),
		tensorplan.CopyOp(2, 0),
		tensorplan.LoadTempOp(0, 2),
	}
	plan, err := tensorplan.PlanViewCopy(source, destination, 1)
	if err != nil {
		t.Fatalf("PlanViewCopy() error = %v", err)
	}
	if !reflect.DeepEqual(plan.Operations, wantOperations) {
		t.Fatalf("operations = %v\nwant %v", plan.Operations, wantOperations)
	}
	if plan.RequiredSlots != 1 || len(plan.UsedSlots) != 1 || plan.MoveCount != 3 {
		t.Fatalf("plan stats = slots %d used %v moves %d", plan.RequiredSlots, plan.UsedSlots, plan.MoveCount)
	}
	verifyPlan(t, pairs, plan)

	_, err = tensorplan.PlanViewCopy(source, destination, 0)
	var quotaErr *tensorplan.QuotaError
	if !errors.As(err, &quotaErr) {
		t.Fatalf("quota-zero error = %v, want *QuotaError", err)
	}
	if quotaErr.Quota != 0 || quotaErr.Required != 1 {
		t.Fatalf("quota error = %+v, want quota 0 required 1", quotaErr)
	}
	if !errors.Is(err, tensorplan.ErrTempQuota) {
		t.Fatalf("error %v does not wrap ErrTempQuota", err)
	}
}

func TestPlanTransposeSwap(t *testing.T) {
	source := tensorplan.View{Shape: []int{2, 2}, Offset: 0, Strides: []int{2, 1}}
	destination := tensorplan.View{Shape: []int{2, 2}, Offset: 0, Strides: []int{1, 2}}
	pairs := mustPairs(t, source, destination)

	wantOperations := []tensorplan.Operation{
		tensorplan.StoreTempOp(1, 0),
		tensorplan.CopyOp(2, 1),
		tensorplan.LoadTempOp(0, 2),
	}
	plan, err := tensorplan.PlanViewCopy(source, destination, 1)
	if err != nil {
		t.Fatalf("PlanViewCopy() error = %v", err)
	}
	if !reflect.DeepEqual(plan.Operations, wantOperations) {
		t.Fatalf("operations = %v\nwant %v", plan.Operations, wantOperations)
	}
	verifyPlan(t, pairs, plan)
}

func TestPlanBroadcastStrideFeedsMultipleDestinations(t *testing.T) {
	source := tensorplan.View{Shape: []int{2, 3}, Offset: 0, Strides: []int{0, 1}}
	destination := tensorplan.View{Shape: []int{2, 3}, Offset: 3, Strides: []int{3, 1}}
	pairs := mustPairs(t, source, destination)

	wantOperations := []tensorplan.Operation{
		tensorplan.CopyOp(0, 3),
		tensorplan.CopyOp(1, 4),
		tensorplan.CopyOp(2, 5),
		tensorplan.CopyOp(0, 6),
		tensorplan.CopyOp(1, 7),
		tensorplan.CopyOp(2, 8),
	}
	plan, err := tensorplan.PlanViewCopy(source, destination, 0)
	if err != nil {
		t.Fatalf("PlanViewCopy() error = %v", err)
	}
	if !reflect.DeepEqual(plan.Operations, wantOperations) {
		t.Fatalf("operations = %v\nwant %v", plan.Operations, wantOperations)
	}
	verifyPlan(t, pairs, plan)
}

func TestPlanDuplicateDestinationLastWriteWins(t *testing.T) {
	source := tensorplan.View{Shape: []int{2, 2}, Offset: 0, Strides: []int{2, 1}}
	destination := tensorplan.View{Shape: []int{2, 2}, Offset: 0, Strides: []int{0, 1}}
	pairs := mustPairs(t, source, destination)

	// Row-major pairs are (0,0),(1,1),(2,0),(3,1). The final owners are
	// address 2 for destination 0 and address 3 for destination 1.
	wantOperations := []tensorplan.Operation{
		tensorplan.CopyOp(2, 0),
		tensorplan.CopyOp(3, 1),
	}
	plan, err := tensorplan.PlanViewCopy(source, destination, 0)
	if err != nil {
		t.Fatalf("PlanViewCopy() error = %v", err)
	}
	if !reflect.DeepEqual(plan.Operations, wantOperations) {
		t.Fatalf("operations = %v\nwant %v", plan.Operations, wantOperations)
	}

	report := verifyPlan(t, pairs, plan)
	if !report.OK {
		t.Fatalf("report not OK: %+v", report.Mismatches)
	}
	simulator := tensorplan.NewSimulator(tensorplan.DistinctLabels(plan.Addresses))
	if err := simulator.Run(plan.Operations); err != nil {
		t.Fatal(err)
	}
	if got, want := simulator.Values[0], 3; got != want {
		t.Fatalf("address 0 = %d, want last owner label 3", got)
	}
	if got, want := simulator.Values[1], 4; got != want {
		t.Fatalf("address 1 = %d, want last owner label 4", got)
	}
}

// TestComplexCycleBroadcastDuplicates is the central interleaving case from
// the specification: a three-address ring, broadcast readers attached to ring
// nodes, duplicate target addresses, and an earlier redundant write. The
// broadcast copies carry ring labels and allow a zero-slot, D-operation plan.
func TestComplexCycleBroadcastDuplicates(t *testing.T) {
	pairs := []tensorplan.Pair{
		{Source: 4, Destination: 0}, // early write to ring address 0
		{Source: 4, Destination: 3}, // early write to broadcast target 3
		{Source: 0, Destination: 1}, // ring edge: final owner of 1 is 0
		{Source: 1, Destination: 2}, // ring edge: final owner of 2 is 1
		{Source: 2, Destination: 0}, // last write to 0: owner 2
		{Source: 0, Destination: 3}, // last write to 3: broadcast from ring 0
		{Source: 1, Destination: 4}, // broadcast from ring 1 to address 4
	}

	wantOperations := []tensorplan.Operation{
		tensorplan.CopyOp(0, 3), // broadcast reader from ring node 0 before 0 is covered
		tensorplan.CopyOp(1, 4), // broadcast reader from ring node 1 before 1 is covered
		tensorplan.CopyOp(2, 0), // ring chain overwrites ring node 0
		tensorplan.CopyOp(1, 2), // ring chain overwrites ring node 1
		tensorplan.CopyOp(3, 1), // carrier 3 supplies original label 0 to ring node 1
	}

	plan, err := tensorplan.PlanPairs(pairs, 1)
	if err != nil {
		t.Fatalf("PlanPairs() error = %v", err)
	}
	if !reflect.DeepEqual(plan.Operations, wantOperations) {
		t.Fatalf("operations =\n%v\nwant\n%v", plan.Operations, wantOperations)
	}
	if !reflect.DeepEqual(plan.Addresses, []int{0, 1, 2, 3, 4}) {
		t.Fatalf("addresses = %v", plan.Addresses)
	}
	if plan.RequiredSlots != 0 || plan.Cycles != 1 || plan.IsolatedCycles != 0 || plan.ActiveWrites != 5 {
		t.Fatalf("stats slots=%d cycles=%d isolated=%d active=%d",
			plan.RequiredSlots, plan.Cycles, plan.IsolatedCycles, plan.ActiveWrites)
	}
	if plan.MoveCount != 5 || plan.MinimumMoveCount != 5 || plan.CopyCount != 5 {
		t.Fatalf("counts moves=%d minimum=%d copies=%d", plan.MoveCount, plan.MinimumMoveCount, plan.CopyCount)
	}
	if len(plan.UsedSlots) != 0 || plan.StoreCount != 0 || plan.LoadCount != 0 {
		t.Fatalf("slot operations/used slots unexpected: %+v", plan)
	}
	verifyPlan(t, pairs, plan)

	// The same lexicographically optimal zero-slot plan is valid with quota 0.
	zeroQuota, err := tensorplan.PlanPairs(pairs, 0)
	if err != nil {
		t.Fatalf("PlanPairs(quota=0) error = %v", err)
	}
	if !reflect.DeepEqual(zeroQuota.Operations, plan.Operations) {
		t.Fatalf("quota-zero plan differs from quota-one plan:\n%v\n%v", zeroQuota.Operations, plan.Operations)
	}

	simulator := tensorplan.NewSimulator(tensorplan.DistinctLabels(plan.Addresses))
	if err := simulator.Run(plan.Operations); err != nil {
		t.Fatal(err)
	}
	// Distinct labels are address+1 in sorted address order.
	wantFinal := map[int]int{
		0: 3, // original label of address 2
		1: 1, // original label of address 0
		2: 2, // original label of address 1
		3: 1, // broadcast of original label of address 0
		4: 2, // broadcast of original label of address 1
	}
	for address, want := range wantFinal {
		if got := simulator.Values[address]; got != want {
			t.Errorf("address %d final label = %d, want %d", address, got, want)
		}
	}

	// Broadcast reads must happen before the ring writes cover their sources.
	index := map[tensorplan.Operation]int{}
	for i, op := range plan.Operations {
		index[op] = i
	}
	before := func(reader tensorplan.Operation, overwrite tensorplan.Operation) {
		t.Helper()
		if index[reader] >= index[overwrite] {
			t.Fatalf("reader %v at %d is not before overwrite %v at %d",
				reader, index[reader], overwrite, index[overwrite])
		}
	}
	before(tensorplan.CopyOp(0, 3), tensorplan.CopyOp(2, 0))
	before(tensorplan.CopyOp(1, 4), tensorplan.CopyOp(1, 2))
}

// TestIsolatedRingBorrowsTreeScratch verifies the first optimization objective:
// a closed swap has no broadcast reader attached to the ring, but an active
// tree destination can carry one ring label. The planner prefers a zero-slot
// copy-only schedule with one extra escape copy over a one-slot schedule.
func TestIsolatedRingBorrowsTreeScratch(t *testing.T) {
	// F = [1,0,2,2]: ring 0<->1, unchanged root 2, active tree reader 3<-2.
	pairs := []tensorplan.Pair{
		{Source: 1, Destination: 0},
		{Source: 0, Destination: 1},
		{Source: 2, Destination: 2},
		{Source: 2, Destination: 3},
	}
	wantOperations := []tensorplan.Operation{
		tensorplan.CopyOp(0, 3), // extra escape save of ring label 0 into tree target 3
		tensorplan.CopyOp(1, 0), // ring chain writes label 1 to address 0
		tensorplan.CopyOp(3, 1), // carrier 3 supplies label 0 to ring target 1
		tensorplan.CopyOp(2, 3), // tree target 3 receives its own final owner label 2
	}

	plan, err := tensorplan.PlanPairs(pairs, 0)
	if err != nil {
		t.Fatalf("PlanPairs(quota=0) error = %v", err)
	}
	if !reflect.DeepEqual(plan.Operations, wantOperations) {
		t.Fatalf("operations = %v\nwant %v", plan.Operations, wantOperations)
	}
	if plan.RequiredSlots != 0 || plan.IsolatedCycles != 1 || plan.MoveCount != 4 {
		t.Fatalf("stats = slots %d isolated %d moves %d", plan.RequiredSlots, plan.IsolatedCycles, plan.MoveCount)
	}
	verifyPlan(t, pairs, plan)
}

// TestMixedAssistedAndIsolatedRingsUsesZeroSlots verifies interleaving across
// components: an assisted ring supplies a tree scratch that is first used to
// break a closed ring and then receives its own required value.
func TestMixedAssistedAndIsolatedRingsUsesZeroSlots(t *testing.T) {
	// F = [1,0,0,4,3]: assisted ring 0<->1 with tree reader 2<-0;
	// isolated ring 3<->4.
	pairs := []tensorplan.Pair{
		{Source: 1, Destination: 0},
		{Source: 0, Destination: 1},
		{Source: 0, Destination: 2},
		{Source: 4, Destination: 3},
		{Source: 3, Destination: 4},
	}
	plan, err := tensorplan.PlanPairs(pairs, 1)
	if err != nil {
		t.Fatalf("PlanPairs() error = %v", err)
	}
	if plan.RequiredSlots != 0 || plan.Cycles != 2 || plan.IsolatedCycles != 1 {
		t.Fatalf("stats = slots %d cycles %d isolated %d", plan.RequiredSlots, plan.Cycles, plan.IsolatedCycles)
	}
	if plan.MoveCount != 6 || plan.CopyCount != 6 || plan.StoreCount != 0 {
		t.Fatalf("counts = moves %d copies %d stores %d", plan.MoveCount, plan.CopyCount, plan.StoreCount)
	}
	verifyPlan(t, pairs, plan)

	simulator := tensorplan.NewSimulator(tensorplan.DistinctLabels(plan.Addresses))
	if err := simulator.Run(plan.Operations); err != nil {
		t.Fatal(err)
	}
	want := map[int]int{0: 2, 1: 1, 2: 1, 3: 5, 4: 4} // address+1 labels and F owners
	for address, label := range want {
		if got := simulator.Values[address]; got != label {
			t.Errorf("address %d = label %d, want %d", address, got, label)
		}
	}
}

func TestFourteenDistinctAddressesBroadcastRingUsesZeroSlots(t *testing.T) {
	const n = 14
	f := make([]int, n)
	// Nontrivial ring 0 -> 1 -> 2 -> 3 -> 0.
	f[0], f[1], f[2], f[3] = 1, 2, 3, 0
	// The remaining ten addresses are broadcast/tree readers attached to the
	// four ring nodes.
	for p := 4; p < n; p++ {
		f[p] = p % 4
	}

	pairs := make([]tensorplan.Pair, n)
	for destination := 0; destination < n; destination++ {
		pairs[destination] = tensorplan.Pair{Source: f[destination], Destination: destination}
	}

	plan, err := tensorplan.PlanPairs(pairs, 2)
	if err != nil {
		t.Fatalf("PlanPairs(quota=2) error = %v", err)
	}
	if len(plan.Addresses) != n {
		t.Fatalf("distinct addresses = %d, want %d", len(plan.Addresses), n)
	}
	if plan.RequiredSlots != 0 || len(plan.UsedSlots) != 0 {
		t.Fatalf("slot stats required=%d used=%v; broadcast readers make copy-only optimum",
			plan.RequiredSlots, plan.UsedSlots)
	}
	if plan.ActiveWrites != 14 || plan.Cycles != 1 || plan.IsolatedCycles != 0 {
		t.Fatalf("stats active=%d cycles=%d isolated=%d", plan.ActiveWrites, plan.Cycles, plan.IsolatedCycles)
	}
	// D=14 final writes; the assisted ring needs no extra escape operation.
	if plan.MoveCount != 14 || plan.CopyCount != 14 || plan.StoreCount != 0 || plan.LoadCount != 0 {
		t.Fatalf("counts copy/store/load/moves = %d/%d/%d/%d; want 14/0/0/14",
			plan.CopyCount, plan.StoreCount, plan.LoadCount, plan.MoveCount)
	}
	verifyPlan(t, pairs, plan)

	// Every tree/broadcast read from a ring node is scheduled before the
	// corresponding ring write covers that node.
	writeIndex := make(map[int]int)
	for i, op := range plan.Operations {
		if op.Kind == tensorplan.OpCopy {
			if _, isRing := map[int]bool{0: true, 1: true, 2: true, 3: true}[op.To]; isRing {
				// Every ring address has exactly one final write in this
				// copy-only plan; the break edge may be routed from a helper.
				writeIndex[op.To] = i
			}
		}
	}
	for p := 4; p < n; p++ {
		reader := tensorplan.CopyOp(f[p], p)
		readerIndex := -1
		for i, op := range plan.Operations {
			if reflect.DeepEqual(op, reader) {
				readerIndex = i
				break
			}
		}
		if readerIndex < 0 {
			t.Fatalf("missing broadcast reader %v", reader)
		}
		overwriteIndex, ok := writeIndex[f[p]]
		if !ok {
			t.Fatalf("missing ring overwrite for source %d", f[p])
		}
		if readerIndex >= overwriteIndex {
			t.Fatalf("broadcast reader p=%d from ring node %d at op %d occurs after overwrite at %d",
				p, f[p], readerIndex, overwriteIndex)
		}
	}
}

func TestFourteenClosedRingsReuseOneSlot(t *testing.T) {
	const n = 14
	f := make([]int, n)
	for i := 0; i < n; i += 2 {
		f[i] = i + 1
		f[i+1] = i
	}
	pairs := make([]tensorplan.Pair, n)
	for p := 0; p < n; p++ {
		pairs[p] = tensorplan.Pair{Source: f[p], Destination: p}
	}

	if _, err := tensorplan.PlanPairs(pairs, 0); !errors.Is(err, tensorplan.ErrTempQuota) {
		t.Fatalf("quota-zero error = %v, want ErrTempQuota", err)
	}

	plan, err := tensorplan.PlanPairs(pairs, 1)
	if err != nil {
		t.Fatalf("PlanPairs(quota=1) error = %v", err)
	}
	if plan.RequiredSlots != 1 || len(plan.UsedSlots) != 1 || plan.UsedSlots[0] != 0 {
		t.Fatalf("slot stats required=%d used=%v", plan.RequiredSlots, plan.UsedSlots)
	}
	if plan.Cycles != 7 || plan.IsolatedCycles != 7 || plan.ActiveWrites != 14 {
		t.Fatalf("stats cycles=%d isolated=%d active=%d; want 7/7/14",
			plan.Cycles, plan.IsolatedCycles, plan.ActiveWrites)
	}
	// Seven ring rotations each need one store escape plus 14 target writes.
	if plan.MoveCount != 21 || plan.CopyCount != 7 || plan.StoreCount != 7 || plan.LoadCount != 7 {
		t.Fatalf("counts copy/store/load/moves = %d/%d/%d/%d; want 7/7/7/21",
			plan.CopyCount, plan.StoreCount, plan.LoadCount, plan.MoveCount)
	}
	verifyPlan(t, pairs, plan)
}

func TestRandomFunctionalGraphsUpToFourteen(t *testing.T) {
	rng := rand.New(rand.NewSource(20261207))
	for seed := 0; seed < 300; seed++ {
		n := 1 + rng.Intn(14)
		f := make([]int, n)
		for p := range f {
			f[p] = rng.Intn(n)
		}

		pairs := make([]tensorplan.Pair, n)
		active := 0
		for p := 0; p < n; p++ {
			pairs[p] = tensorplan.Pair{Source: f[p], Destination: p}
			if f[p] != p {
				active++
			}
		}
		cycles, cycleSet := countTestCyclesAndSet(f)
		cycleNodes := 0
		for _, cycle := range cycles {
			cycleNodes += len(cycle)
		}
		treeActive := active - cycleNodes
		isolated := countIsolatedTestCycles(f, cycles, cycleSet)
		wantSlots := 0
		if len(cycles) > 0 && treeActive == 0 {
			wantSlots = 1
		}
		wantMoves := active + isolated

		plan, err := tensorplan.PlanPairs(pairs, 1)
		if err != nil {
			t.Fatalf("seed %d n=%d f=%v PlanPairs() error = %v", seed, n, f, err)
		}
		if plan.RequiredSlots != wantSlots || plan.Cycles != len(cycles) || plan.IsolatedCycles != isolated || plan.MoveCount != wantMoves {
			t.Fatalf("seed %d n=%d f=%v stats slots=%d cycles=%d isolated=%d moves=%d; want slots=%d cycles=%d isolated=%d moves=%d",
				seed, n, f, plan.RequiredSlots, plan.Cycles, plan.IsolatedCycles, plan.MoveCount,
				wantSlots, len(cycles), isolated, wantMoves)
		}
		verifyPlan(t, pairs, plan)

		minimal, err := tensorplan.PlanPairs(pairs, wantSlots)
		if err != nil {
			t.Fatalf("seed %d minimal quota %d error = %v", seed, wantSlots, err)
		}
		if !reflect.DeepEqual(minimal.Operations, plan.Operations) {
			t.Fatalf("seed %d plans differ under quota %d and 1", seed, wantSlots)
		}
		if wantSlots == 1 {
			if _, err := tensorplan.PlanPairs(pairs, 0); !errors.Is(err, tensorplan.ErrTempQuota) {
				t.Fatalf("seed %d quota zero error = %v, want ErrTempQuota", seed, err)
			}
		}
	}
}

func countTestCyclesAndSet(f []int) ([][]int, map[int]bool) {
	state := make([]uint8, len(f))
	cycleSet := make(map[int]bool)
	var cycles [][]int
	for start := range f {
		if state[start] != 0 {
			continue
		}
		path := []int{}
		pos := make(map[int]int)
		current := start
		for {
			if state[current] == 2 {
				break
			}
			if state[current] == 1 {
				if idx, ok := pos[current]; ok {
					cycle := append([]int(nil), path[idx:]...)
					if len(cycle) > 1 {
						cycles = append(cycles, cycle)
						for _, x := range cycle {
							cycleSet[x] = true
						}
					}
				}
				break
			}
			state[current] = 1
			pos[current] = len(path)
			path = append(path, current)
			current = f[current]
		}
		for _, x := range path {
			state[x] = 2
		}
	}
	return cycles, cycleSet
}

func countIsolatedTestCycles(f []int, cycles [][]int, cycleSet map[int]bool) int {
	isolated := 0
	for _, cycle := range cycles {
		hasExternalReader := false
		for _, ringNode := range cycle {
			for p, owner := range f {
				if owner == ringNode && !cycleSet[p] {
					hasExternalReader = true
					break
				}
			}
			if hasExternalReader {
				break
			}
		}
		if !hasExternalReader {
			isolated++
		}
	}
	return isolated
}

func TestInvalidViewsAndQuota(t *testing.T) {
	badRank := tensorplan.View{Shape: []int{2, 3}, Offset: 0, Strides: []int{1}}
	if _, err := tensorplan.PlanViewCopy(badRank, badRank, 0); err == nil {
		t.Fatal("expected rank validation error")
	}

	incompatible := tensorplan.View{Shape: []int{2}, Offset: 0, Strides: []int{1}}
	other := tensorplan.View{Shape: []int{3}, Offset: 0, Strides: []int{1}}
	if _, err := tensorplan.PlanViewCopy(incompatible, other, 0); err == nil {
		t.Fatal("expected broadcast compatibility error")
	}

	if _, err := tensorplan.PlanPairs([]tensorplan.Pair{{Source: 0, Destination: 1}}, -1); err == nil {
		t.Fatal("expected negative quota error")
	}

	simulator := tensorplan.NewSimulator(map[int]int{0: 7})
	if err := simulator.Apply(tensorplan.LoadTempOp(0, 1)); err == nil {
		t.Fatal("expected load from empty slot to fail")
	}
}
