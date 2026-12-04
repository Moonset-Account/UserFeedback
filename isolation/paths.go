package isolation

import (
	"fmt"
	"math/big"
)

// PathContribution is one enumerated source-to-port path and its signed gain
// (the exact product of the branch coefficients along the path).
type PathContribution struct {
	Nodes []NodeID
	Edges []EdgeID
	Gain  *big.Rat
}

// PathTrace is the full path-level breakdown for one topology/port/band and
// one concrete common assignment. Sum is the signed sum of all path gains and
// must equal the DP crosstalk at the port.
type PathTrace struct {
	Topology   TopologyID
	Port       PortID
	Band       Band
	Assignment Assignment
	Paths      []PathContribution
	Sum        *big.Rat
}

// TracePaths enumerates every directed source-to-port path in the DAG for the
// given band and assignment and computes each path's signed product gain plus
// their exact sum. Paths are emitted in deterministic DFS edge order. The
// result is the evidence behind the "all paths' signed gains sum" rule and
// makes opposite-polarity cancellation directly inspectable.
func TracePaths(m *Matrix, topoID TopologyID, port PortID, band Band, asg Assignment) (*PathTrace, error) {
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
	if _, err := topologicalOrder(t); err != nil {
		return nil, err
	}

	out := make(map[NodeID][]Edge, len(t.Edges))
	for _, e := range t.Edges {
		out[e.From] = append(out[e.From], e)
	}

	tr := &PathTrace{
		Topology:   t.ID,
		Port:       port,
		Band:       band,
		Assignment: cloneAssignment(asg),
		Sum:        new(big.Rat),
	}

	var dfs func(n NodeID, nodes []NodeID, edgeIDs []EdgeID, gain *big.Rat)
	dfs = func(n NodeID, nodes []NodeID, edgeIDs []EdgeID, gain *big.Rat) {
		if n == NodeID(port) {
			// Independent copies so the retained trace does not alias DFS slices.
			pn := append([]NodeID(nil), nodes...)
			pe := append([]EdgeID(nil), edgeIDs...)
			pg := ratClone(gain)
			tr.Paths = append(tr.Paths, PathContribution{Nodes: pn, Edges: pe, Gain: pg})
			tr.Sum.Add(tr.Sum, pg)
			return
		}
		edges := out[n]
		// Deterministic edge order by EdgeID for reproducible evidence.
		sortEdgesByID(edges)
		for _, e := range edges {
			c := resolveCoeff(e, band, asg)
			nextGain := new(big.Rat).Mul(gain, c)
			nextNodes := append(append([]NodeID(nil), nodes...), e.To)
			nextEdges := append(append([]EdgeID(nil), edgeIDs...), e.ID)
			dfs(e.To, nextNodes, nextEdges, nextGain)
		}
	}

	dfs(m.Source, []NodeID{m.Source}, nil, QInt(1))
	return tr, nil
}

func sortEdgesByID(es []Edge) {
	// insertion-free sort via sort.Slice; kept local to avoid importing sort
	// in the call sites.
	for i := 1; i < len(es); i++ {
		for j := i; j > 0 && es[j-1].ID > es[j].ID; j-- {
			es[j-1], es[j] = es[j], es[j-1]
		}
	}
}
