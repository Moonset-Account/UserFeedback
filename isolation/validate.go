package isolation

import (
	"errors"
	"fmt"
	"math/big"
)

// Sentinel errors for the defensive input checks.
var (
	// ErrNilMatrix is returned when Assess/Evaluate is given a nil matrix.
	ErrNilMatrix = errors.New("isolation: nil matrix")
	// ErrCycle is wrapped (with topology id) when a topology is not a DAG.
	ErrCycle = errors.New("isolation: topology contains a directed cycle")
	// ErrTooManyComponents is returned when more than MaxBinaryComponents
	// two-gear components are declared for exhaustive enumeration.
	ErrTooManyComponents = fmt.Errorf("isolation: more than %d binary components", MaxBinaryComponents)
)

// Validate checks the structural and numeric well-formedness of the matrix.
// It returns an error joining every problem found (Go 1.20 errors.Join).
func (m *Matrix) Validate() error {
	if m == nil {
		return ErrNilMatrix
	}
	var errs []error

	if m.Name == "" {
		// Name is optional for the engine but useful for reports; do not fail.
		_ = m.Name
	}
	if m.Source == "" {
		errs = append(errs, errors.New("matrix: Source (confidential input node) is empty"))
	}
	if len(m.ExternalPorts) == 0 {
		errs = append(errs, errors.New("matrix: ExternalPorts is empty"))
	}

	seenPort := make(map[PortID]bool, len(m.ExternalPorts))
	for _, p := range m.ExternalPorts {
		if p == "" {
			errs = append(errs, errors.New("matrix: ExternalPorts contains an empty port id"))
			continue
		}
		if seenPort[p] {
			errs = append(errs, fmt.Errorf("matrix: duplicate external port %q", p))
		}
		seenPort[p] = true
	}

	seenBand := make(map[Band]bool, len(m.Bands))
	for _, b := range m.Bands {
		if b == "" {
			errs = append(errs, errors.New("matrix: Bands contains an empty band id"))
			continue
		}
		if seenBand[b] {
			errs = append(errs, fmt.Errorf("matrix: duplicate band %q", b))
		}
		seenBand[b] = true
	}

	components := make(map[ComponentID]*ComponentSpec, len(m.Components))
	for i := range m.Components {
		c := &m.Components[i]
		if c.ID == "" {
			errs = append(errs, fmt.Errorf("matrix: Components[%d] has empty id", i))
			continue
		}
		if _, dup := components[c.ID]; dup {
			errs = append(errs, fmt.Errorf("matrix: duplicate component %q", c.ID))
		}
		components[c.ID] = c
	}

	seenLimitKey := make(map[[2]string]bool)
	for i, l := range m.Limits {
		if l.Port == "" {
			errs = append(errs, fmt.Errorf("matrix: Limits[%d] has empty Port", i))
			continue
		}
		if !seenPort[l.Port] {
			errs = append(errs, fmt.Errorf("matrix: Limits[%d] references port %q not in ExternalPorts", i, l.Port))
		}
		if len(m.Bands) > 0 && l.Band != "" && !seenBand[l.Band] {
			errs = append(errs, fmt.Errorf("matrix: Limits[%d] references undeclared band %q", i, l.Band))
		}
		key := [2]string{string(l.Port), string(l.Band)}
		if seenLimitKey[key] {
			errs = append(errs, fmt.Errorf("matrix: duplicate limit for port %q band %q", l.Port, l.Band))
		}
		seenLimitKey[key] = true
		if l.Max == nil {
			errs = append(errs, fmt.Errorf("matrix: limit for port %q band %q has nil Max", l.Port, l.Band))
		} else if l.Max.Sign() < 0 {
			errs = append(errs, fmt.Errorf("matrix: limit for port %q band %q is negative: %s", l.Port, l.Band, l.Max.RatString()))
		}
	}

	seenTopology := make(map[TopologyID]bool, len(m.Topologies))
	for ti := range m.Topologies {
		t := &m.Topologies[ti]
		if t.ID == "" {
			errs = append(errs, fmt.Errorf("matrix: Topologies[%d] has empty ID", ti))
		} else if seenTopology[t.ID] {
			errs = append(errs, fmt.Errorf("matrix: duplicate topology ID %q", t.ID))
		}
		seenTopology[t.ID] = true

		seenEdge := make(map[EdgeID]bool, len(t.Edges))
		for ei := range t.Edges {
			e := &t.Edges[ei]
			where := fmt.Sprintf("topology %q edge %q", t.ID, e.ID)
			if e.ID == "" {
				errs = append(errs, fmt.Errorf("matrix: %s has empty ID (index %d)", where, ei))
			} else if seenEdge[e.ID] {
				errs = append(errs, fmt.Errorf("matrix: duplicate edge id %q in topology %q", e.ID, t.ID))
			}
			seenEdge[e.ID] = true
			if e.From == "" || e.To == "" {
				errs = append(errs, fmt.Errorf("matrix: %s has empty endpoint (from=%q to=%q)", where, e.From, e.To))
			}

			if e.Component != "" {
				if _, ok := components[e.Component]; !ok {
					errs = append(errs, fmt.Errorf("matrix: %s references undeclared component %q", where, e.Component))
				}
				if len(e.GearCoeff) == 0 {
					errs = append(errs, fmt.Errorf("matrix: %s is component-controlled but has no GearCoeff", where))
				}
				for g, bands := range e.GearCoeff {
					if g != Gear0 && g != Gear1 {
						errs = append(errs, fmt.Errorf("matrix: %s has unsupported gear %d (only 0 and 1)", where, g))
					}
					if bands == nil {
						errs = append(errs, fmt.Errorf("matrix: %s has nil coefficient map for gear %d", where, g))
						continue
					}
					for b, c := range bands {
						if c == nil {
							errs = append(errs, fmt.Errorf("matrix: %s has nil coefficient for gear %d band %q", where, g, b))
						}
						if b == "" {
							errs = append(errs, fmt.Errorf("matrix: %s has empty band key in gear %d coefficients", where, g))
						}
					}
				}
				for _, g := range []Gear{Gear0, Gear1} {
					if _, ok := e.GearCoeff[g]; !ok {
						errs = append(errs, fmt.Errorf("matrix: %s missing coefficient table for gear %d", where, g))
					}
				}
			} else {
				if len(e.Coeff) == 0 {
					errs = append(errs, fmt.Errorf("matrix: %s has no Coeff table (use Coeff for fixed branches or GearCoeff with Component)", where))
				}
				for b, c := range e.Coeff {
					if c == nil {
						errs = append(errs, fmt.Errorf("matrix: %s has nil coefficient for band %q", where, b))
					}
					if b == "" {
						errs = append(errs, fmt.Errorf("matrix: %s has empty band key in Coeff", where))
					}
				}
				if len(e.GearCoeff) > 0 {
					errs = append(errs, fmt.Errorf("matrix: %s has both Coeff and GearCoeff but no Component", where))
				}
			}
		}

		if _, err := topologicalOrder(t); err != nil {
			errs = append(errs, err)
		}
	}

	return errors.Join(errs...)
}

// EffectiveBands returns the evaluated band list: Matrix.Bands when given,
// otherwise the union of bands referenced by any coefficient table in
// first-seen order across topologies and edges.
func (m *Matrix) EffectiveBands() []Band {
	if len(m.Bands) > 0 {
		return append([]Band(nil), m.Bands...)
	}
	seen := make(map[Band]bool)
	var out []Band
	add := func(b Band) {
		if b == "" || seen[b] {
			return
		}
		seen[b] = true
		out = append(out, b)
	}
	for _, t := range m.Topologies {
		for _, e := range t.Edges {
			for b := range e.Coeff {
				add(b)
			}
			for _, gm := range e.GearCoeff {
				for b := range gm {
					add(b)
				}
			}
		}
	}
	return out
}

// Topology returns a pointer to the named topology, or nil if absent.
func (m *Matrix) Topology(id TopologyID) *Topology {
	for i := range m.Topologies {
		if m.Topologies[i].ID == id {
			return &m.Topologies[i]
		}
	}
	return nil
}

// limitFor returns the effective inclusive ceiling for a port/band: a
// band-specific limit wins, otherwise the generic (Band == "") limit.
func (m *Matrix) limitFor(p PortID, b Band) (*big.Rat, bool) {
	var generic *big.Rat
	for i := range m.Limits {
		l := &m.Limits[i]
		if l.Port != p {
			continue
		}
		if l.Band == b {
			return ratClone(l.Max), true
		}
		if l.Band == "" {
			generic = l.Max
		}
	}
	if generic != nil {
		return ratClone(generic), true
	}
	return nil, false
}

// topologicalOrder returns all nodes of the topology in a topological order
// (Kahn's algorithm with a deterministically sorted ready set) or an error
// wrapping ErrCycle when a cycle exists. Parallel edges are counted
// separately, as each represents a distinct branch.
func topologicalOrder(t *Topology) ([]NodeID, error) {
	indeg := make(map[NodeID]int)
	adj := make(map[NodeID][]NodeID)
	nodes := make(map[NodeID]struct{})
	for _, e := range t.Edges {
		nodes[e.From] = struct{}{}
		nodes[e.To] = struct{}{}
		if _, ok := indeg[e.From]; !ok {
			indeg[e.From] = 0
		}
		if _, ok := indeg[e.To]; !ok {
			indeg[e.To] = 0
		}
		indeg[e.To]++
		adj[e.From] = append(adj[e.From], e.To)
	}

	ready := make([]NodeID, 0, len(nodes))
	for n := range nodes {
		if indeg[n] == 0 {
			ready = append(ready, n)
		}
	}
	sortNodes(ready)

	order := make([]NodeID, 0, len(nodes))
	for len(ready) > 0 {
		n := ready[0]
		ready = ready[1:]
		order = append(order, n)
		for _, to := range adj[n] {
			indeg[to]--
			if indeg[to] == 0 {
				ready = append(ready, to)
			}
		}
		// Keep the ready set sorted so traversal/output is deterministic.
		sortNodes(ready)
	}

	if len(order) != len(nodes) {
		remaining := make([]NodeID, 0, len(nodes)-len(order))
		for n := range nodes {
			if indeg[n] > 0 {
				remaining = append(remaining, n)
			}
		}
		sortNodes(remaining)
		return nil, fmt.Errorf("%w: topology %q cycle among nodes %v", ErrCycle, t.ID, remaining)
	}
	return order, nil
}
