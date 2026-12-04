package isolation

import (
	"fmt"
	"sort"
)

// sortNodes sorts node IDs lexicographically for deterministic traversal.
func sortNodes(ns []NodeID) {
	sort.Slice(ns, func(i, j int) bool { return ns[i] < ns[j] })
}

// cloneAssignment returns an independent copy of an assignment map.
func cloneAssignment(a Assignment) Assignment {
	out := make(Assignment, len(a))
	for k, v := range a {
		out[k] = v
	}
	return out
}

// EnumerateAssignments returns every common gear combination for the given
// components in deterministic binary-counter order: bit i of the counter is
// the gear of Components[i] (bit 0 set => Gear1). For k components there are
// 2^k assignments; the acceptance scope caps k at MaxBinaryComponents (12).
//
// The returned maps are freshly allocated and safe for the caller to retain.
func EnumerateAssignments(components []ComponentSpec) ([]Assignment, error) {
	k := len(components)
	if k > MaxBinaryComponents {
		return nil, fmt.Errorf("%w: declared %d components", ErrTooManyComponents, k)
	}
	total := 1 << k
	out := make([]Assignment, 0, total)
	for counter := 0; counter < total; counter++ {
		a := make(Assignment, k)
		for i, c := range components {
			if counter&(1<<i) != 0 {
				a[c.ID] = Gear1
			} else {
				a[c.ID] = Gear0
			}
		}
		out = append(out, a)
	}
	return out, nil
}

// MustAssignment builds an Assignment from component IDs and gears using the
// matrix's component order only for validation-free construction in tests and
// report tooling. Unknown IDs are still stored as given; Assess validation
// rejects mismatches.
func MustAssignment(pairs map[ComponentID]Gear) Assignment {
	a := make(Assignment, len(pairs))
	for id, g := range pairs {
		a[id] = g
	}
	return a
}
