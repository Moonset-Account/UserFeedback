package framesched

import (
	"fmt"
	"sort"
	"strings"
)

// Anchor pins one synchronization slot of one station to an absolute frame
// index and a required direction. All constraints are cyclic and therefore
// invariant under a common rotation of the whole frame; the anchor is the
// only datum that fixes the frame phase, so every returned schedule must
// satisfy it exactly (including schedules found while searching shorter
// periods).
type Anchor struct {
	// StationID is the ID of the station owning the synchronization slot.
	StationID string
	// Slot is the zero-based absolute slot index inside the frame.
	Slot int
	// Dir is the direction the anchored slot must carry (Uplink/Downlink).
	Dir Direction
}

// StationSpec is the per-station planning requirements.
type StationSpec struct {
	// ID uniquely identifies the station and is referenced by Edge endpoints.
	ID string

	// MinUplink is the minimum number of Uplink slots per frame (quota).
	// The statement requires both directions to have a minimum quota, so the
	// library rejects values below 1.
	MinUplink int
	// MinDownlink is the minimum number of Downlink slots per frame.
	MinDownlink int

	// GuardSlots is the length G of the silent protection that must be
	// inserted at this station between an Uplink phase and a Downlink phase
	// (and vice versa). It is a minimum number of consecutive Idle slots
	// in the cyclic gap separating the two opposite-direction service
	// spans. Frame-end -> frame-start boundaries count as well.
	GuardSlots int

	// MaxServiceGap is the maximum allowed cyclic slot distance between two
	// consecutive service (U/D) slots of this station. Adjacent service
	// slots have distance 1; the number of Idle slots between them is
	// distance-1. Thus a guard of G idle slots needs distance >= G+1 and is
	// only feasible when GuardSlots+1 <= MaxServiceGap. Frame wrap counts.
	MaxServiceGap int

	// Anchor optionally pins one synchronization slot.
	Anchor *Anchor
}

// Edge is an undirected adjacency relation between two station IDs.
// For every frame slot the two endpoints may not be assigned opposite
// active directions (one Uplink and the other Downlink).
type Edge struct {
	A string
	B string
}

// Problem is the complete planning input for one small station group.
type Problem struct {
	// Stations lists every station; order is preserved in Solution.Stations.
	Stations []StationSpec
	// Edges is the adjacency list as undirected pairs. Duplicates and
	// reversed duplicates are harmless.
	Edges []Edge
	// MaxFrameLen is the inclusive upper bound on the frame length searched.
	// Solve returns the shortest feasible period L with 1 <= L <= MaxFrameLen.
	MaxFrameLen int
}

// NewProblem builds a Problem from a classic adjacency map
// (station ID -> neighboring station IDs). The map may be asymmetric;
// undirected edges are canonicalized and deduplicated.
func NewProblem(stations []StationSpec, adjacency map[string][]string, maxFrameLen int) Problem {
	seen := make(map[[2]string]bool)
	var edges []Edge
	add := func(a, b string) {
		if a == b {
			return
		}
		x, y := a, b
		if x > y {
			x, y = y, x
		}
		key := [2]string{x, y}
		if seen[key] {
			return
		}
		seen[key] = true
		edges = append(edges, Edge{A: x, B: y})
	}
	for a, nbrs := range adjacency {
		for _, b := range nbrs {
			add(a, b)
		}
	}
	sort.Slice(edges, func(i, j int) bool {
		if edges[i].A != edges[j].A {
			return edges[i].A < edges[j].A
		}
		return edges[i].B < edges[j].B
	})
	return Problem{Stations: stations, Edges: edges, MaxFrameLen: maxFrameLen}
}

// InvalidInputError describes a malformed Problem (or option) passed to the
// library. It is returned before any search is attempted.
type InvalidInputError struct {
	Field  string
	Value  any
	Reason string
}

func (e *InvalidInputError) Error() string {
	return fmt.Sprintf("framesched: invalid input %s=%v: %s", e.Field, e.Value, e.Reason)
}

// NoSolutionError reports that no feasible frame exists at any length in the
// searched range. Tried lists the lengths actually handed to the solver
// (ascending); LowerBound is the per-station lower bound the search started
// from.
type NoSolutionError struct {
	MaxFrameLen int
	LowerBound  int
	Tried       []int
	// Reasons records one short diagnostic per tried length (may be empty).
	Reasons []string
}

func (e *NoSolutionError) Error() string {
	var b strings.Builder
	fmt.Fprintf(&b, "framesched: no feasible frame with length <= %d (lower bound %d", e.MaxFrameLen, e.LowerBound)
	if len(e.Tried) > 0 {
		fmt.Fprintf(&b, ", tried lengths %v", e.Tried)
	}
	b.WriteString(")")
	if len(e.Reasons) > 0 {
		b.WriteString(": ")
		b.WriteString(strings.Join(e.Reasons, "; "))
	}
	return b.String()
}

// ValidateProblem checks structural validity of p. It does not decide
// feasibility (a structurally valid problem can still be infeasible).
func ValidateProblem(p Problem) error {
	if len(p.Stations) == 0 {
		return &InvalidInputError{Field: "Stations", Value: len(p.Stations), Reason: "at least one station is required"}
	}
	if p.MaxFrameLen < 1 {
		return &InvalidInputError{Field: "MaxFrameLen", Value: p.MaxFrameLen, Reason: "must be >= 1"}
	}

	ids := make(map[string]int, len(p.Stations))
	for i := range p.Stations {
		s := &p.Stations[i]
		if strings.TrimSpace(s.ID) == "" {
			return &InvalidInputError{Field: "Stations[" + itoa(i) + "].ID", Value: s.ID, Reason: "station id must not be empty"}
		}
		if _, dup := ids[s.ID]; dup {
			return &InvalidInputError{Field: "Stations[].ID", Value: s.ID, Reason: "duplicate station id"}
		}
		ids[s.ID] = i
		if s.MinUplink < 1 {
			return &InvalidInputError{Field: "Stations[" + s.ID + "].MinUplink", Value: s.MinUplink, Reason: "both direction quotas must be >= 1"}
		}
		if s.MinDownlink < 1 {
			return &InvalidInputError{Field: "Stations[" + s.ID + "].MinDownlink", Value: s.MinDownlink, Reason: "both direction quotas must be >= 1"}
		}
		if s.GuardSlots < 0 {
			return &InvalidInputError{Field: "Stations[" + s.ID + "].GuardSlots", Value: s.GuardSlots, Reason: "must be >= 0"}
		}
		if s.MaxServiceGap < 1 {
			return &InvalidInputError{Field: "Stations[" + s.ID + "].MaxServiceGap", Value: s.MaxServiceGap, Reason: "must be >= 1 (distance between consecutive service slots)"}
		}
		if s.Anchor != nil {
			a := s.Anchor
			if a.StationID != s.ID {
				return &InvalidInputError{Field: "Stations[" + s.ID + "].Anchor.StationID", Value: a.StationID, Reason: "anchor station id must match the owning station"}
			}
			if a.Slot < 0 {
				return &InvalidInputError{Field: "Stations[" + s.ID + "].Anchor.Slot", Value: a.Slot, Reason: "slot index must be >= 0"}
			}
			if a.Dir != Uplink && a.Dir != Downlink {
				return &InvalidInputError{Field: "Stations[" + s.ID + "].Anchor.Dir", Value: a.Dir, Reason: "anchor direction must be Uplink or Downlink"}
			}
		}
	}

	for i, e := range p.Edges {
		if e.A == "" || e.B == "" {
			return &InvalidInputError{Field: fmt.Sprintf("Edges[%d]", i), Value: e, Reason: "edge endpoints must be non-empty"}
		}
		if e.A == e.B {
			return &InvalidInputError{Field: fmt.Sprintf("Edges[%d]", i), Value: e, Reason: "self-edge is not a valid adjacency"}
		}
		if _, ok := ids[e.A]; !ok {
			return &InvalidInputError{Field: fmt.Sprintf("Edges[%d].A", i), Value: e.A, Reason: "unknown station id"}
		}
		if _, ok := ids[e.B]; !ok {
			return &InvalidInputError{Field: fmt.Sprintf("Edges[%d].B", i), Value: e.B, Reason: "unknown station id"}
		}
	}
	return nil
}

// lowerBound returns a proven minimum frame length for p:
// every station needs its quota slots of both directions plus two cyclic
// guard gaps (one U->D and one D->U), each containing GuardSlots idle
// slots; an anchor at slot k additionally requires L >= k+1.
func lowerBound(p Problem) int {
	lb := 1
	for i := range p.Stations {
		s := p.Stations[i]
		need := s.MinUplink + s.MinDownlink + 2*s.GuardSlots
		if need > lb {
			lb = need
		}
		if s.Anchor != nil && s.Anchor.Slot+1 > lb {
			lb = s.Anchor.Slot + 1
		}
	}
	return lb
}

func itoa(i int) string {
	if i == 0 {
		return "0"
	}
	var buf [20]byte
	pos := len(buf)
	for i > 0 {
		pos--
		buf[pos] = byte('0' + i%10)
		i /= 10
	}
	return string(buf[pos:])
}
