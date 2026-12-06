package tensorplan

import (
	"errors"
	"fmt"
	"sort"
)

// ErrTempQuota indicates that the supplied temporary-slot quota is smaller
// than the minimum number of concurrently live slots required.
var ErrTempQuota = errors.New("tensorplan: temporary slot quota exceeded")

// ErrInvalidPlanInput marks invalid planner input.
var ErrInvalidPlanInput = errors.New("tensorplan: invalid planner input")

// QuotaError describes a temporary-slot quota failure.
type QuotaError struct {
	Quota    int
	Required int
}

func (e *QuotaError) Error() string {
	return fmt.Sprintf("tensorplan: temporary slot quota %d is below required %d", e.Quota, e.Required)
}

// Unwrap makes QuotaError match ErrTempQuota with errors.Is.
func (e *QuotaError) Unwrap() error { return ErrTempQuota }

// OpKind identifies one primitive transport operation.
type OpKind string

const (
	// OpCopy copies the value at Operation.From to Operation.To. The source
	// address is not cleared.
	OpCopy OpKind = "copy"

	// OpStoreTemp copies the value at Operation.From into Operation.Slot.
	OpStoreTemp OpKind = "store_temp"

	// OpLoadTemp copies the value in Operation.Slot to Operation.To.
	OpLoadTemp OpKind = "load_temp"
)

// Operation is one executable primitive step.
//
//   - OpCopy:      From is the source physical address and To is the target.
//   - OpStoreTemp: From is the physical address saved into Slot.
//   - OpLoadTemp:  Slot is read and To is the physical target address.
type Operation struct {
	Kind OpKind `json:"kind"`
	From int    `json:"from,omitempty"`
	To   int    `json:"to,omitempty"`
	Slot int    `json:"slot,omitempty"`
}

// CopyOp constructs a physical-address to physical-address copy.
func CopyOp(from, to int) Operation {
	return Operation{Kind: OpCopy, From: from, To: to}
}

// StoreTempOp constructs a store from a physical address into a temp slot.
func StoreTempOp(address, slot int) Operation {
	return Operation{Kind: OpStoreTemp, From: address, Slot: slot}
}

// LoadTempOp constructs a load from a temp slot into a physical address.
func LoadTempOp(slot, address int) Operation {
	return Operation{Kind: OpLoadTemp, Slot: slot, To: address}
}

// String renders the operation in a compact executable notation.
func (op Operation) String() string {
	switch op.Kind {
	case OpCopy:
		return fmt.Sprintf("copy[%d] -> [%d]", op.From, op.To)
	case OpStoreTemp:
		return fmt.Sprintf("store[%d] -> temp[%d]", op.From, op.Slot)
	case OpLoadTemp:
		return fmt.Sprintf("load temp[%d] -> [%d]", op.Slot, op.To)
	default:
		return fmt.Sprintf("unknown operation %q", string(op.Kind))
	}
}

type cycleInfo struct {
	// isolated is true when no active tree target directly reads a label from
	// a cycle node. Such a ring needs an explicit escape operation (a temp
	// store or an extra copy into a tree scratch address).
	isolated bool

	// helperSource is the cycle node whose original label is copied into
	// helper by a required tree write.
	helperSource int

	// helper is the non-cycle active destination carrying that label.
	helper int

	hasHelper bool
}

// Analysis is the compressed dependency graph used by the planner.
type Analysis struct {
	// Addresses is the sorted set of all source and destination addresses.
	Addresses []int

	// Owner maps each destination address to the source address of its last
	// logical row-major write.
	Owner map[int]int

	// F is the final provenance function. For a destination d, F[d] is its
	// last owner; every other address maps to itself.
	F map[int]int

	// Active contains destinations d for which F[d] != d and therefore need a
	// final write of a different original label.
	Active []int

	// ActiveSet is the set of Active addresses.
	ActiveSet map[int]bool

	// TreeActive contains Active addresses that are not members of nontrivial
	// F cycles. These are the broadcast/tree readers and possible copy-only
	// scratch locations.
	TreeActive []int

	// Children[x] contains active destinations p with F[p] == x. Their copy
	// reads x and must precede the write that replaces x.
	Children map[int][]int

	// Cycles contains nontrivial cycles in F, each rotated so its smallest
	// address is first and ordered by that address.
	Cycles [][]int

	// CycleSet contains every address belonging to a nontrivial F cycle.
	CycleSet map[int]bool

	// cycleInfos is aligned with Cycles.
	cycleInfos []cycleInfo

	// IsolatedCycles is the number of rings without an external direct reader.
	IsolatedCycles int

	// MinimumSlots is the lexicographic first objective. A copy-only schedule
	// exists whenever there is no cycle, or at least one active tree address
	// exists that can serve as scratch/carrier. If every active address is in
	// a closed ring, one reusable temp slot is necessary.
	MinimumSlots int

	// MinimumMoveCount is D + I, where D is Active count and I is the number
	// of isolated rings. Assisted rings are broken by an existing required
	// broadcast copy and add no operation beyond the D final writes. Each
	// isolated ring needs one escape/save operation.
	MinimumMoveCount int
}

// Plan is an ordered, executable in-place transport plan plus its optimized
// resource statistics.
type Plan struct {
	Operations []Operation

	// Addresses is the sorted set of physical addresses touched by the copy.
	Addresses []int

	// Quota is the temporary-element quota supplied by the caller.
	Quota int

	// RequiredSlots is the minimum slot count achieved by this plan.
	RequiredSlots int

	// UsedSlots lists slot IDs used by the plan. It is empty for a copy-only
	// plan that uses tree/ring addresses as carriers.
	UsedSlots []int

	ActiveWrites   int
	Cycles         int
	IsolatedCycles int

	CopyCount        int
	StoreCount       int
	LoadCount        int
	MoveCount        int
	MinimumMoveCount int

	// Optimal reports that the emitted sequence reaches the graph lower bound.
	Optimal bool
}

// PlanViewCopy enumerates two views in logical row-major order and plans the
// resulting view-to-view copy. tempQuota is the maximum number of concurrently
// live temporary element slots.
func PlanViewCopy(source, destination View, tempQuota int) (*Plan, error) {
	pairs, err := EnumeratePairs(source, destination)
	if err != nil {
		return nil, err
	}
	return PlanPairs(pairs, tempQuota)
}

// PlanPairs plans an already enumerated row-major assignment stream. Pair
// order is significant because the last write to a destination wins.
//
// The planner first minimizes the number of temp slots and then minimizes
// primitive movement count. When the dependency graph contains an active
// broadcast/tree address, the best plan can be entirely Copy operations:
// broadcast copies carry ring labels past the point where ring addresses are
// overwritten, and a tree target can act as reusable scratch for closed rings.
// If all active addresses form closed rings, one slot is reused ring by ring.
func PlanPairs(pairs []Pair, tempQuota int) (*Plan, error) {
	analysis, err := AnalyzePairs(pairs)
	if err != nil {
		return nil, err
	}
	if tempQuota < 0 {
		return nil, fmt.Errorf("%w: tempQuota must be non-negative, got %d", ErrInvalidPlanInput, tempQuota)
	}
	if tempQuota < analysis.MinimumSlots {
		return nil, &QuotaError{Quota: tempQuota, Required: analysis.MinimumSlots}
	}

	var operations []Operation
	usedSlots := []int{}
	switch {
	case analysis.MinimumSlots == 1:
		operations = buildSlotRingPlan(analysis)
		usedSlots = []int{0}
	case analysis.IsolatedCycles == 0:
		operations = buildAssistedOnlyPlan(analysis)
	default:
		operations = buildCopyOnlyPlan(analysis)
	}

	plan := &Plan{
		Operations:       operations,
		Addresses:        append([]int(nil), analysis.Addresses...),
		Quota:            tempQuota,
		RequiredSlots:    analysis.MinimumSlots,
		UsedSlots:        usedSlots,
		ActiveWrites:     len(analysis.Active),
		Cycles:           len(analysis.Cycles),
		IsolatedCycles:   analysis.IsolatedCycles,
		MoveCount:        len(operations),
		MinimumMoveCount: analysis.MinimumMoveCount,
		Optimal:          len(operations) == analysis.MinimumMoveCount,
	}
	for _, op := range operations {
		switch op.Kind {
		case OpCopy:
			plan.CopyCount++
		case OpStoreTemp:
			plan.StoreCount++
		case OpLoadTemp:
			plan.LoadCount++
		}
	}

	if plan.MoveCount != plan.MinimumMoveCount {
		return nil, fmt.Errorf("tensorplan: internal scheduling error: emitted %d operations, lower bound %d",
			plan.MoveCount, plan.MinimumMoveCount)
	}
	if err := ValidatePlan(plan); err != nil {
		return nil, err
	}
	return plan, nil
}

// buildSlotRingPlan handles the only case requiring a temp slot: every active
// address belongs to a closed nontrivial ring. One slot is reused for each
// ring sequentially.
func buildSlotRingPlan(a *Analysis) []Operation {
	operations := make([]Operation, 0, a.MinimumMoveCount)
	for _, cycle := range a.Cycles {
		operations = append(operations, StoreTempOp(cycle[0], 0))
		for i := 0; i+1 < len(cycle); i++ {
			operations = append(operations, CopyOp(cycle[i+1], cycle[i]))
		}
		operations = append(operations, LoadTempOp(0, cycle[len(cycle)-1]))
	}
	return operations
}

// chooseCopyScratch selects an active tree address used as an intermediate
// carrier for isolated rings. Prefer a direct child of an unchanged self-root
// because that root is never overwritten. Otherwise choose a direct broadcast
// child of a ring; its own required edge is emitted immediately before that
// ring is rotated.
func chooseCopyScratch(a *Analysis) int {
	for _, q := range a.TreeActive {
		if !a.ActiveSet[a.F[q]] {
			return q
		}
	}
	for _, q := range a.TreeActive {
		if a.CycleSet[a.F[q]] {
			return q
		}
	}
	if len(a.TreeActive) > 0 {
		return a.TreeActive[0]
	}
	return -1
}

// buildAssistedOnlyPlan handles graphs with no isolated rings. Every ring has
// a required broadcast/tree copy that carries the break-source label outside
// the ring, so the whole plan can be Copy operations with exactly D writes.
func buildAssistedOnlyPlan(a *Analysis) []Operation {
	operations := make([]Operation, 0, a.MinimumMoveCount)
	emitted := make(map[int]bool)

	var emitTree func(q int)
	emitTree = func(q int) {
		if emitted[q] {
			return
		}
		for _, child := range a.Children[q] {
			if a.CycleSet[child] {
				continue
			}
			emitTree(child)
		}
		operations = append(operations, CopyOp(a.F[q], q))
		emitted[q] = true
	}

	// All tree/broadcast edges first, in child-before-parent order. A direct
	// reader of a ring node is therefore executed before that ring is rotated.
	for _, q := range a.TreeActive {
		emitTree(q)
	}

	for i, cycle := range a.Cycles {
		info := a.cycleInfos[i]
		if !info.hasHelper {
			// AnalyzePairs counts this as an isolated ring; the caller selects
			// buildCopyOnlyPlan when any such ring exists.
			continue
		}
		rotated := rotateCycleToSource(cycle, info.helperSource)
		for j := 0; j+1 < len(rotated); j++ {
			operations = append(operations, CopyOp(rotated[j+1], rotated[j]))
		}
		last := rotated[len(rotated)-1]
		operations = append(operations, CopyOp(info.helper, last))
	}

	return operations
}

// buildCopyOnlyPlan constructs a plan containing only Copy operations when at
// least one ring is isolated but an active tree address is available as a
// reusable carrier.
func buildCopyOnlyPlan(a *Analysis) []Operation {
	operations := make([]Operation, 0, a.MinimumMoveCount)
	emitted := make(map[int]bool)
	scratch := chooseCopyScratch(a)

	// emitTree emits E[q] = Copy(F[q] -> q) after all child edges that read q
	// and therefore must happen before q is overwritten. The scratch root's
	// own final edge is deferred until its descendants have propagated the
	// original label at scratch.
	var emitTree func(q int)
	emitTree = func(q int) {
		if emitted[q] {
			return
		}
		for _, child := range a.Children[q] {
			if a.CycleSet[child] {
				continue
			}
			emitTree(child)
		}
		if q != scratch {
			operations = append(operations, CopyOp(a.F[q], q))
			emitted[q] = true
		}
	}

	// Phase 1: all required tree/broadcast edges except the scratch target's
	// final write. This preserves every original tree label needed by child
	// readers before scratch overwrites.
	for _, q := range a.TreeActive {
		emitTree(q)
	}

	// Phase 2: break isolated rings by saving one ring label into the shared
	// tree scratch with an extra copy, rotate the ring, and route the final
	// ring edge from scratch. Each isolated ring contributes exactly one
	// extra escape operation.
	for i, cycle := range a.Cycles {
		if a.cycleInfos[i].hasHelper {
			continue
		}
		operations = append(operations, CopyOp(cycle[0], scratch))
		for j := 0; j+1 < len(cycle); j++ {
			operations = append(operations, CopyOp(cycle[j+1], cycle[j]))
		}
		operations = append(operations, CopyOp(scratch, cycle[len(cycle)-1]))
	}

	// The scratch target now receives its own final value. Its descendant
	// readers were already emitted in phase 1. If its owner is a ring node,
	// that assisted ring has not yet been rotated, so the source still
	// contains the required original label.
	if scratch >= 0 {
		operations = append(operations, CopyOp(a.F[scratch], scratch))
		emitted[scratch] = true
	}

	// Phase 3: resolve assisted rings. A required broadcast edge has already
	// placed the break-source label at helper. Rotate the other ring edges and
	// route the broken edge from that helper.
	for i, cycle := range a.Cycles {
		info := a.cycleInfos[i]
		if !info.hasHelper {
			continue
		}
		rotated := rotateCycleToSource(cycle, info.helperSource)
		for j := 0; j+1 < len(rotated); j++ {
			operations = append(operations, CopyOp(rotated[j+1], rotated[j]))
		}
		last := rotated[len(rotated)-1]
		operations = append(operations, CopyOp(info.helper, last))
	}

	return operations
}

func rotateCycleToSource(cycle []int, source int) []int {
	index := 0
	for i, address := range cycle {
		if address == source {
			index = i
			break
		}
	}
	rotated := make([]int, 0, len(cycle))
	rotated = append(rotated, cycle[index:]...)
	rotated = append(rotated, cycle[:index]...)
	return rotated
}

// AnalyzePairs computes last-write ownership, the provenance graph, its
// nontrivial cycles, and the lexicographic resource lower bounds.
func AnalyzePairs(pairs []Pair) (*Analysis, error) {
	addressSet := make(map[int]struct{})
	for i, pair := range pairs {
		if pair.Source < 0 || pair.Destination < 0 {
			return nil, fmt.Errorf("%w: pair %d uses a negative physical address", ErrInvalidPlanInput, i)
		}
		addressSet[pair.Source] = struct{}{}
		addressSet[pair.Destination] = struct{}{}
	}

	addresses := make([]int, 0, len(addressSet))
	for address := range addressSet {
		addresses = append(addresses, address)
	}
	sort.Ints(addresses)

	owner := make(map[int]int)
	for _, pair := range pairs {
		// Iteration order is logical row-major order, so ordinary assignment
		// leaves the final (last) owner in the map.
		owner[pair.Destination] = pair.Source
	}

	f := make(map[int]int, len(addresses))
	for _, address := range addresses {
		f[address] = address
	}
	for destination, source := range owner {
		f[destination] = source
	}

	active := make([]int, 0)
	activeSet := make(map[int]bool)
	for _, address := range addresses {
		if _, isDestination := owner[address]; isDestination && f[address] != address {
			active = append(active, address)
			activeSet[address] = true
		}
	}

	children := make(map[int][]int)
	for _, target := range active {
		parent := f[target]
		children[parent] = append(children[parent], target)
	}
	for parent := range children {
		sort.Ints(children[parent])
	}

	cycles, cycleSet := findNontrivialCycles(addresses, f)

	treeActive := make([]int, 0)
	for _, target := range active {
		if !cycleSet[target] {
			treeActive = append(treeActive, target)
		}
	}

	cycleInfos := make([]cycleInfo, len(cycles))
	isolatedCycles := 0
	for i, cycle := range cycles {
		info := cycleInfo{}
		for _, cycleNode := range cycle {
			for _, child := range children[cycleNode] {
				if cycleSet[child] {
					continue
				}
				info.hasHelper = true
				info.helperSource = cycleNode
				info.helper = child
				break
			}
			if info.hasHelper {
				break
			}
		}
		if !info.hasHelper {
			info.isolated = true
			isolatedCycles++
		}
		cycleInfos[i] = info
	}

	minimumSlots := 0
	if len(cycles) > 0 && len(treeActive) == 0 {
		// No required tree/broadcast copy leaves a ring label outside the
		// rings. A reusable slot is necessary for a copy-only-free schedule.
		minimumSlots = 1
	}
	minimumMoveCount := len(active) + isolatedCycles

	return &Analysis{
		Addresses:        addresses,
		Owner:            owner,
		F:                f,
		Active:           active,
		ActiveSet:        activeSet,
		TreeActive:       treeActive,
		Children:         children,
		Cycles:           cycles,
		CycleSet:         cycleSet,
		cycleInfos:       cycleInfos,
		IsolatedCycles:   isolatedCycles,
		MinimumSlots:     minimumSlots,
		MinimumMoveCount: minimumMoveCount,
	}, nil
}

// findNontrivialCycles returns all cycles of length at least two in the
// total function f. Each returned cycle follows f and is rotated to its
// smallest address; cycles are sorted by that address.
func findNontrivialCycles(addresses []int, f map[int]int) ([][]int, map[int]bool) {
	const (
		unvisited uint8 = iota
		visiting
		done
	)

	state := make(map[int]uint8)
	var cycles [][]int

	for _, start := range addresses {
		if state[start] != unvisited {
			continue
		}

		path := make([]int, 0)
		position := make(map[int]int)
		current := start

		for {
			if state[current] == done {
				break
			}
			if state[current] == visiting {
				if startIndex, ok := position[current]; ok {
					cycle := append([]int(nil), path[startIndex:]...)
					if len(cycle) > 1 {
						cycles = append(cycles, cycle)
					}
				}
				break
			}

			state[current] = visiting
			position[current] = len(path)
			path = append(path, current)
			current = f[current]
		}

		for _, address := range path {
			state[address] = done
		}
	}

	cycleSet := make(map[int]bool)
	for i, cycle := range cycles {
		minimumIndex := 0
		for j := 1; j < len(cycle); j++ {
			if cycle[j] < cycle[minimumIndex] {
				minimumIndex = j
			}
		}
		rotated := append(append([]int(nil), cycle[minimumIndex:]...), cycle[:minimumIndex]...)
		cycles[i] = rotated
		for _, address := range rotated {
			cycleSet[address] = true
		}
	}
	sort.Slice(cycles, func(i, j int) bool {
		return cycles[i][0] < cycles[j][0]
	})

	return cycles, cycleSet
}

// ValidatePlan checks operation kinds, non-negative indices and slot quota
// consistency. It does not simulate values; use VerifyPlan for that.
func ValidatePlan(plan *Plan) error {
	if plan == nil {
		return fmt.Errorf("%w: nil plan", ErrInvalidPlanInput)
	}
	for _, address := range plan.Addresses {
		if address < 0 {
			return fmt.Errorf("%w: negative plan address %d", ErrInvalidPlanInput, address)
		}
	}
	if plan.RequiredSlots > plan.Quota {
		return &QuotaError{Quota: plan.Quota, Required: plan.RequiredSlots}
	}

	for i, op := range plan.Operations {
		switch op.Kind {
		case OpCopy:
			if op.From < 0 || op.To < 0 {
				return fmt.Errorf("%w: operation %d has negative address", ErrInvalidPlanInput, i)
			}
		case OpStoreTemp:
			if op.From < 0 || op.Slot < 0 || op.Slot >= plan.Quota {
				return fmt.Errorf("%w: operation %d uses invalid address/slot (quota %d)",
					ErrInvalidPlanInput, i, plan.Quota)
			}
		case OpLoadTemp:
			if op.To < 0 || op.Slot < 0 || op.Slot >= plan.Quota {
				return fmt.Errorf("%w: operation %d uses invalid address/slot (quota %d)",
					ErrInvalidPlanInput, i, plan.Quota)
			}
		default:
			return fmt.Errorf("%w: operation %d has unknown kind %q", ErrInvalidPlanInput, i, op.Kind)
		}
	}
	return nil
}
