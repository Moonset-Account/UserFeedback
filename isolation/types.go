package isolation

import "math/big"

// MaxBinaryComponents is the supported exhaustive-enumeration bound from the
// acceptance scope: at most twelve two-position components, i.e. 2^12 = 4096
// common gear combinations.
const MaxBinaryComponents = 12

// NodeID identifies a mixing node (source, mixer or port).
type NodeID string

// EdgeID identifies a directed branch within a topology.
type EdgeID string

// ComponentID identifies one physical two-gear calibration component. The
// same ID may appear on several edges belonging to different paths and
// frequency bands; Assess assigns it exactly one gear per evaluation.
type ComponentID string

// Band identifies a frequency band.
type Band string

// PortID identifies an external port. External ports are nodes of the mixing
// graph, so PortID is an alias of NodeID; the distinct name documents the
// accounting role.
type PortID = NodeID

// TopologyID identifies one DAG mixing topology (a stable route or the
// switching-coexistence state).
type TopologyID string

// Gear is one of the two calibration positions of a binary component.
type Gear uint8

const (
	// Gear0 is calibration position 0 (the first/standard position).
	Gear0 Gear = 0
	// Gear1 is calibration position 1 (the second/alternate position).
	Gear1 Gear = 1
)

// Assignment is one concrete common gear combination: every physical
// component referenced by any path or band receives exactly one position.
type Assignment map[ComponentID]Gear

// Edge is a directed branch of a mixing topology.
//
// The transmission coefficient is a signed rational: a negative coefficient
// denotes reversed polarity on that branch, so summing all source-to-port
// path gains can produce exact cancellation between opposite-polarity paths.
//
// A fixed branch (Component == "") uses Coeff[band] directly. A
// component-controlled branch (Component != "") uses
// GearCoeff[gear][band]; the gear comes from the shared Assignment, so one
// physical component keeps the same position across every edge, path and
// band.
type Edge struct {
	ID   EdgeID
	From NodeID
	To   NodeID

	// Coeff holds the signed rational coefficient per band for a fixed branch.
	Coeff map[Band]*big.Rat

	// Component is the shared binary component controlling this branch, or
	// "" for a fixed branch.
	Component ComponentID

	// GearCoeff holds the signed rational coefficient per gear and band for
	// a component-controlled branch. Both Gear0 and Gear1 must be present.
	GearCoeff map[Gear]map[Band]*big.Rat

	// Transient marks branches that exist only during the brief coexistence
	// window while switching between two routes. The accounting treats them
	// as ordinary DAG edges; the flag labels acceptance evidence.
	Transient bool

	// Label is an optional human-readable description.
	Label string
}

// Topology is one directed acyclic mixing graph. Parallel edges between the
// same pair of nodes are allowed and represent distinct branches/paths.
type Topology struct {
	ID    TopologyID
	Label string
	Edges []Edge
}

// ComponentSpec declares a physical two-gear calibration component.
type ComponentSpec struct {
	ID    ComponentID
	Label string
	// GearLabels optionally names the two positions (indexed by Gear).
	GearLabels [2]string
}

// PortLimit is the inclusive ceiling on |crosstalk gain| for one external
// port. When Band is "", the limit applies to every evaluated band; a
// band-specific entry overrides the generic entry for that port and band.
// The comparison is |gain| <= Max (equality is accepted).
type PortLimit struct {
	Port PortID
	Band Band
	Max  *big.Rat
}

// Matrix is the complete acceptance input: the confidential source node,
// the external ports to protect, the evaluated bands, the shared binary
// components, several DAG topologies (routes plus switching coexistence)
// and the per-port ceilings.
type Matrix struct {
	Name string

	// Source is the single confidential input node that is only allowed to
	// reach internal headsets.
	Source NodeID

	// ExternalPorts are the external ports subject to crosstalk accounting.
	ExternalPorts []PortID

	// Bands are the frequency bands evaluated in order. If empty, the union
	// of bands referenced by edge coefficients is used in first-seen order.
	Bands []Band

	// Components are the shared two-gear calibration components in canonical
	// enumeration order; len(Components) <= MaxBinaryComponents for Assess.
	Components []ComponentSpec

	// Topologies are the DAG mixing topologies, e.g. two stable routes and
	// the transient switch-over coexistence state.
	Topologies []Topology

	// Limits are the given acceptance ceilings.
	Limits []PortLimit
}

// RouteReport is the per-topology (per-route-state) accounting result.
type RouteReport struct {
	TopologyID TopologyID
	Label      string

	// AssignmentCount is the number of common gear combinations enumerated
	// (2^len(Components)).
	AssignmentCount int

	// Cells holds one PortBandReport per external port and evaluated band,
	// in Matrix.ExternalPorts x Matrix.Bands order.
	Cells []*PortBandReport

	// Violations is the concrete over-limit status for every limited
	// port/band cell whose worst-case absolute gain exceeds its ceiling.
	Violations []Violation

	// Feasible lists every enumerated common assignment for which all
	// limited cells of this topology satisfy |gain| <= limit.
	Feasible []Assignment

	// Witness is Feasible[0], the first (deterministic binary-counter order)
	// attainable common gear combination that releases this route state.
	Witness    Assignment
	HasWitness bool

	// WorstCasePass is true exactly when every limited cell's worst-over-
	// gears absolute gain is within its ceiling (i.e. every gear combination
	// is safe). Equivalent to Robust.
	WorstCasePass bool
	Robust        bool
}

// PortBandReport is the worst/min analysis for one external port in one
// band within one topology.
type PortBandReport struct {
	Topology TopologyID
	Port     PortID
	Band     Band

	// Limit is the effective inclusive ceiling, or nil when no limit is given.
	Limit    *big.Rat
	HasLimit bool

	// WorstAbsolute is max over all gear combinations of |crosstalk|.
	WorstAbsolute *big.Rat
	// WorstSigned is the signed crosstalk at the first assignment attaining
	// WorstAbsolute (deterministic enumeration order).
	WorstSigned     *big.Rat
	WorstAssignment Assignment

	// BestAbsolute is min over all gear combinations of |crosstalk|; it
	// reaches zero when opposite-polarity branches cancel at some combo.
	BestAbsolute   *big.Rat
	BestSigned     *big.Rat
	BestAssignment Assignment

	// WorstBreaches is true when a limit exists and WorstAbsolute > Limit.
	WorstBreaches bool
	// WorstExcess is max(0, WorstAbsolute-Limit) as an exact rational.
	WorstExcess *big.Rat
}

// Violation is one concrete over-limit status entry.
type Violation struct {
	Topology      TopologyID
	Port          PortID
	Band          Band
	Limit         *big.Rat
	WorstAbsolute *big.Rat
	WorstSigned   *big.Rat
	Excess        *big.Rat
	Assignment    Assignment
}

// Verdict classifies a route/topology state.
type Verdict string

const (
	// VerdictRobust means the worst-case over every gear combination passes
	// the ceilings: release is independent of calibration.
	VerdictRobust Verdict = "RELEASED_ROBUST"
	// VerdictConditional means at least one attainable common gear combo
	// passes (a witness is provided), but some other combos exceed limits;
	// the route is releasable only when calibrated to the witness combo.
	VerdictConditional Verdict = "RELEASED_WITH_GEARS"
	// VerdictBlocked means no common gear combination satisfies all ceilings.
	VerdictBlocked Verdict = "BLOCKED"
)

// Verdict classifies the route report using its worst-case and witness data.
func (r *RouteReport) Verdict() Verdict {
	switch {
	case r.WorstCasePass:
		return VerdictRobust
	case r.HasWitness:
		return VerdictConditional
	default:
		return VerdictBlocked
	}
}

// Report is the full acceptance assessment across all topologies.
type Report struct {
	Matrix         *Matrix
	ComponentOrder []ComponentID
	Bands          []Band
	Routes         []*RouteReport

	// Violations is the flattened list of all route violations.
	Violations []Violation

	// GlobalFeasible lists assignments that satisfy every limit in EVERY
	// topology simultaneously: one common gear combination for the whole
	// communication matrix, including the switching coexistence state.
	GlobalFeasible   []Assignment
	GlobalWitness    Assignment
	HasGlobalWitness bool

	// ReleasableRoutes lists topology IDs with at least one per-route witness
	// (VerdictRobust or VerdictConditional).
	ReleasableRoutes []TopologyID
	// RobustRoutes lists topology IDs passing even the worst-case combo.
	RobustRoutes []TopologyID
	// ConditionalRoutes lists topology IDs releasable only at a witness combo.
	ConditionalRoutes []TopologyID
	// BlockedRoutes lists topology IDs with no feasible combo.
	BlockedRoutes []TopologyID
}

// GlobalVerdict summarizes the matrix-wide common-combination result.
func (r *Report) GlobalVerdict() Verdict {
	if r.HasGlobalWitness {
		// Robust only if every route is robust; otherwise the global release
		// depends on calibrating the shared components to GlobalWitness.
		for _, rr := range r.Routes {
			if rr.Verdict() != VerdictRobust {
				return VerdictConditional
			}
		}
		return VerdictRobust
	}
	return VerdictBlocked
}
