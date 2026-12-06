package tensorplan

import (
	"fmt"
	"sort"
)

// Mismatch describes one final physical address whose simulated value differs
// from the row-major read-all-then-write semantic result.
type Mismatch struct {
	Address int
	Got     int
	Want    int
}

// Report is the result of independently simulating a plan and comparing it
// with the requested copy semantics.
type Report struct {
	OK                bool
	OperationsApplied int
	Mismatches        []Mismatch
}

// DistinctLabels assigns a different synthetic label to every sorted physical
// address. Address a at zero-based position i receives i+1, so address zero is
// labeled one rather than the zero value.
func DistinctLabels(addresses []int) map[int]int {
	labels := make(map[int]int, len(addresses))
	for i, address := range addresses {
		labels[address] = i + 1
	}
	return labels
}

// Simulator executes primitive operations against sparse integer label maps.
// It is intended for offline synthetic verification; it does not touch a real
// tensor backing array.
type Simulator struct {
	Values map[int]int
	Slots  map[int]int
}

// NewSimulator creates a simulator with a defensive copy of initial labels.
func NewSimulator(initial map[int]int) *Simulator {
	values := make(map[int]int, len(initial))
	for address, label := range initial {
		values[address] = label
	}
	return &Simulator{Values: values, Slots: make(map[int]int)}
}

// Run applies all operations in order and stops at the first invalid step.
func (s *Simulator) Run(operations []Operation) error {
	for i, op := range operations {
		if err := s.Apply(op); err != nil {
			return fmt.Errorf("operation %d (%s): %w", i, op.String(), err)
		}
	}
	return nil
}

// Apply executes one primitive operation. Copy and Store read the current
// backing-array value; Load reads a previously stored slot. Reads do not
// clear their source.
func (s *Simulator) Apply(op Operation) error {
	switch op.Kind {
	case OpCopy:
		value, ok := s.Values[op.From]
		if !ok {
			return fmt.Errorf("source address %d is not initialized", op.From)
		}
		s.Values[op.To] = value
		return nil

	case OpStoreTemp:
		value, ok := s.Values[op.From]
		if !ok {
			return fmt.Errorf("store source address %d is not initialized", op.From)
		}
		if op.Slot < 0 {
			return fmt.Errorf("negative temp slot %d", op.Slot)
		}
		s.Slots[op.Slot] = value
		return nil

	case OpLoadTemp:
		value, ok := s.Slots[op.Slot]
		if !ok {
			return fmt.Errorf("temp slot %d has no stored value", op.Slot)
		}
		if op.To < 0 {
			return fmt.Errorf("negative destination address %d", op.To)
		}
		s.Values[op.To] = value
		return nil

	default:
		return fmt.Errorf("unknown operation kind %q", op.Kind)
	}
}

// ExpectedLabels computes the semantic final label at every initialized
// address. Each row-major assignment reads the original label map (not a
// value produced by an earlier write), and later assignments overwrite earlier
// ones to the same destination.
func ExpectedLabels(pairs []Pair, original map[int]int) (map[int]int, error) {
	expected := make(map[int]int, len(original))
	for address, label := range original {
		expected[address] = label
	}
	for _, pair := range pairs {
		label, ok := original[pair.Source]
		if !ok {
			return nil, fmt.Errorf("pair source address %d has no original label", pair.Source)
		}
		expected[pair.Destination] = label
	}
	return expected, nil
}

// VerifyPlan simulates plan with distinct synthetic labels when labels is nil,
// then compares every plan address against the semantic row-major result.
func VerifyPlan(pairs []Pair, plan *Plan, labels map[int]int) (*Report, error) {
	if plan == nil {
		return nil, fmt.Errorf("%w: nil plan", ErrInvalidPlanInput)
	}
	if labels == nil {
		labels = DistinctLabels(plan.Addresses)
	}

	simulator := NewSimulator(labels)
	if err := simulator.Run(plan.Operations); err != nil {
		return nil, err
	}

	expected, err := ExpectedLabels(pairs, labels)
	if err != nil {
		return nil, err
	}

	report := &Report{OperationsApplied: len(plan.Operations), OK: true}
	addresses := append([]int(nil), plan.Addresses...)
	sort.Ints(addresses)
	for _, address := range addresses {
		got, initialized := simulator.Values[address]
		want := expected[address]
		if !initialized || got != want {
			report.OK = false
			report.Mismatches = append(report.Mismatches, Mismatch{
				Address: address,
				Got:     got,
				Want:    want,
			})
		}
	}

	// Also catch writes to addresses omitted from Plan.Addresses in a manually
	// constructed plan.
	for address, got := range simulator.Values {
		if want, ok := expected[address]; ok && got != want {
			already := false
			for _, mismatch := range report.Mismatches {
				if mismatch.Address == address {
					already = true
					break
				}
			}
			if !already {
				report.OK = false
				report.Mismatches = append(report.Mismatches, Mismatch{Address: address, Got: got, Want: want})
			}
		}
	}

	return report, nil
}
