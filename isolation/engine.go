package isolation

import (
	"fmt"
	"math/big"
)

// resolveCoeff returns the signed rational coefficient of an edge for the
// given band and shared assignment. A missing table/key means the branch
// carries no transmission in that band/gear and contributes factor 0; the
// returned rational is always a fresh value the caller may mutate.
func resolveCoeff(e Edge, band Band, asg Assignment) *big.Rat {
	if e.Component == "" {
		if c, ok := e.Coeff[band]; ok && c != nil {
			return ratClone(c)
		}
		return new(big.Rat)
	}
	g, ok := asg[e.Component]
	if !ok {
		return new(big.Rat)
	}
	if gm, ok := e.GearCoeff[g]; ok {
		if c, ok := gm[band]; ok && c != nil {
			return ratClone(c)
		}
	}
	return new(big.Rat)
}

// evaluateGraph computes unit-injection node gains in a DAG: the source
// starts at gain 1, and every node's gain is the sum over incoming branches
// of predecessor gain times the branch coefficient. This equals the sum of
// signed products over ALL source-to-node paths (exact rational).
//
// The topological order is supplied by the caller (topologicalOrder).
func evaluateGraph(t *Topology, order []NodeID, source NodeID, band Band, asg Assignment) map[NodeID]*big.Rat {
	vals := make(map[NodeID]*big.Rat, len(order)+1)
	for _, n := range order {
		vals[n] = new(big.Rat)
	}
	if vals[source] == nil {
		vals[source] = new(big.Rat)
	}
	vals[source].SetInt64(1)

	out := make(map[NodeID][]Edge, len(order))
	for _, e := range t.Edges {
		out[e.From] = append(out[e.From], e)
	}

	for _, n := range order {
		u := vals[n]
		if u == nil {
			u = new(big.Rat)
			vals[n] = u
		}
		for _, e := range out[n] {
			c := resolveCoeff(e, band, asg)
			v := vals[e.To]
			if v == nil {
				v = new(big.Rat)
				vals[e.To] = v
			}
			// v += u * c
			product := new(big.Rat).Mul(u, c)
			v.Add(v, product)
		}
	}
	return vals
}

// EvaluateTopology runs the exact path-sum DP for one topology, band and
// concrete assignment and returns the gain at every node (in particular at
// each external port). It is the low-level entry point used by Assess and by
// acceptance re-verification tooling.
func EvaluateTopology(m *Matrix, topoID TopologyID, band Band, asg Assignment) (map[NodeID]*big.Rat, error) {
	if m == nil {
		return nil, ErrNilMatrix
	}
	if err := m.Validate(); err != nil {
		return nil, err
	}
	t := m.Topology(topoID)
	if t == nil {
		return nil, fmt.Errorf("isolation: unknown topology %q", topoID)
	}
	order, err := topologicalOrder(t)
	if err != nil {
		return nil, err
	}
	return evaluateGraph(t, order, m.Source, band, asg), nil
}

// Assess exhaustively evaluates every common gear combination (at most
// 2^MaxBinaryComponents) across every topology and band, computes per
// port/band worst and best absolute gains, the concrete over-limit
// violations, per-route feasible witness combinations and the single
// matrix-wide common combination valid across ALL route states.
//
// All comparisons are exact rational comparisons against the inclusive
// ceilings; equality with a limit passes.
func Assess(m *Matrix) (*Report, error) {
	if m == nil {
		return nil, ErrNilMatrix
	}
	if err := m.Validate(); err != nil {
		return nil, err
	}
	assignments, err := EnumerateAssignments(m.Components)
	if err != nil {
		return nil, err
	}
	bands := m.EffectiveBands()

	orders := make(map[TopologyID][]NodeID, len(m.Topologies))
	for i := range m.Topologies {
		t := &m.Topologies[i]
		order, oerr := topologicalOrder(t)
		if oerr != nil {
			return nil, oerr
		}
		orders[t.ID] = order
	}

	compOrder := make([]ComponentID, len(m.Components))
	for i, c := range m.Components {
		compOrder[i] = c.ID
	}

	rep := &Report{
		Matrix:         m,
		ComponentOrder: compOrder,
		Bands:          bands,
	}

	// globalPass[ai] is true iff assignment ai satisfies every limited cell
	// of every topology simultaneously.
	globalPass := make([]bool, len(assignments))
	for i := range globalPass {
		globalPass[i] = true
	}

	type cellKey struct {
		port PortID
		band Band
	}

	for ti := range m.Topologies {
		t := &m.Topologies[ti]
		rr := &RouteReport{
			TopologyID:      t.ID,
			Label:           t.Label,
			AssignmentCount: len(assignments),
		}

		cells := make(map[cellKey]*PortBandReport, len(m.ExternalPorts)*len(bands))
		for _, p := range m.ExternalPorts {
			for _, b := range bands {
				lim, hasLim := m.limitFor(p, b)
				cells[cellKey{p, b}] = &PortBandReport{
					Topology: t.ID,
					Port:     p,
					Band:     b,
					Limit:    lim,
					HasLimit: hasLim,
				}
			}
		}

		for ai, asg := range assignments {
			routeOK := true
			for _, b := range bands {
				vals := evaluateGraph(t, orders[t.ID], m.Source, b, asg)
				for _, p := range m.ExternalPorts {
					x := vals[p]
					if x == nil {
						x = new(big.Rat)
					}
					c := cells[cellKey{p, b}]
					ax := ratAbs(x)

					if c.WorstAbsolute == nil || ax.Cmp(c.WorstAbsolute) > 0 {
						c.WorstAbsolute = ratClone(ax)
						c.WorstSigned = ratClone(x)
						c.WorstAssignment = cloneAssignment(asg)
					}
					if c.BestAbsolute == nil || ax.Cmp(c.BestAbsolute) < 0 {
						c.BestAbsolute = ratClone(ax)
						c.BestSigned = ratClone(x)
						c.BestAssignment = cloneAssignment(asg)
					}

					if c.HasLimit && ax.Cmp(c.Limit) > 0 {
						routeOK = false
					}
				}
			}

			if routeOK {
				rr.Feasible = append(rr.Feasible, cloneAssignment(asg))
			}
			globalPass[ai] = globalPass[ai] && routeOK
		}

		// Canonical cell order plus violation materialization.
		for _, p := range m.ExternalPorts {
			for _, b := range bands {
				c := cells[cellKey{p, b}]
				if c.HasLimit && c.WorstAbsolute.Cmp(c.Limit) > 0 {
					c.WorstBreaches = true
					c.WorstExcess = new(big.Rat).Sub(c.WorstAbsolute, c.Limit)
					v := Violation{
						Topology:      t.ID,
						Port:          p,
						Band:          b,
						Limit:         ratClone(c.Limit),
						WorstAbsolute: ratClone(c.WorstAbsolute),
						WorstSigned:   ratClone(c.WorstSigned),
						Excess:        ratClone(c.WorstExcess),
						Assignment:    cloneAssignment(c.WorstAssignment),
					}
					rr.Violations = append(rr.Violations, v)
					rep.Violations = append(rep.Violations, v)
				}
				rr.Cells = append(rr.Cells, c)
			}
		}

		if len(rr.Feasible) > 0 {
			rr.HasWitness = true
			rr.Witness = cloneAssignment(rr.Feasible[0])
		}
		rr.WorstCasePass = len(rr.Violations) == 0
		rr.Robust = rr.WorstCasePass

		rep.Routes = append(rep.Routes, rr)
		switch rr.Verdict() {
		case VerdictRobust:
			rep.RobustRoutes = append(rep.RobustRoutes, t.ID)
		case VerdictConditional:
			rep.ConditionalRoutes = append(rep.ConditionalRoutes, t.ID)
		default:
			rep.BlockedRoutes = append(rep.BlockedRoutes, t.ID)
		}
	}

	// Releasable routes are those with at least one attainable witness combo
	// (robust routes have many; conditional routes have the witness).
	for _, rr := range rep.Routes {
		if rr.HasWitness {
			rep.ReleasableRoutes = append(rep.ReleasableRoutes, rr.TopologyID)
		}
	}

	for ai, asg := range assignments {
		if globalPass[ai] {
			rep.GlobalFeasible = append(rep.GlobalFeasible, cloneAssignment(asg))
		}
	}
	if len(rep.GlobalFeasible) > 0 {
		rep.HasGlobalWitness = true
		rep.GlobalWitness = cloneAssignment(rep.GlobalFeasible[0])
	}

	return rep, nil
}

// FindRoute returns the route report for id, or nil.
func (r *Report) FindRoute(id TopologyID) *RouteReport {
	if r == nil {
		return nil
	}
	for _, rr := range r.Routes {
		if rr.TopologyID == id {
			return rr
		}
	}
	return nil
}

// FindCell returns the port/band cell report, or nil.
func (r *RouteReport) FindCell(port PortID, band Band) *PortBandReport {
	if r == nil {
		return nil
	}
	for _, c := range r.Cells {
		if c.Port == port && c.Band == band {
			return c
		}
	}
	return nil
}
