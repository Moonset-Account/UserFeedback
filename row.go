package bom

// Row is one assembly-detail occurrence produced by the expansion operator.
//
// The same material reached through different parent lines produces distinct
// Rows with distinct PathID values and independently accumulated CumQty. A
// cycle-closing edge is emitted as a row with IsCycle=true and the branch is
// then stopped: the repeated ancestor is never expanded again on that path.
type Row struct {
	// RowSeq is the zero-based ordinal of this row within one full scan of
	// (Version, Root, Order). It is continuous across pages because the
	// cursor carries the emitted count.
	RowSeq int64 `json:"rowSeq"`

	// PathID is the stable identifier of this path occurrence. It is the
	// root ID followed by "/" and the unique key of every edge traversed,
	// including the cycle-closing edge. Equal-looking node chains reached
	// through different edge records still differ when edge keys differ.
	PathID string `json:"pathId"`

	// Depth is the distance from the root (root = 0).
	Depth int `json:"depth"`

	// NodeID is the material on this row (the repeated ancestor for a cycle).
	NodeID NodeID `json:"nodeId"`
	// NodeName is the material name when the version provides one.
	NodeName string `json:"nodeName"`

	// ParentID is the parent material of the entering edge (empty for root).
	ParentID NodeID `json:"parentId,omitempty"`
	// EdgeID is the unique key of the entering edge (empty for root).
	EdgeID string `json:"edgeId,omitempty"`
	// EdgeSeq is the sibling ordering number of the entering edge.
	EdgeSeq int `json:"edgeSeq"`
	// EdgeQty is the per-parent quantity multiplier of the entering edge
	// (1 for the root row).
	EdgeQty float64 `json:"edgeQty"`

	// CumQty is the product of EdgeQty along the whole root->row chain,
	// including a cycle-closing edge.
	CumQty float64 `json:"cumQty"`

	// Path is the node-id chain root ... current node. For a cycle row the
	// final element is the repeated ancestor (so the chain may contain the
	// same NodeID twice).
	Path []NodeID `json:"path"`

	// IsCycle marks a row emitted because the entering edge points at an
	// ancestor already present on the current path.
	IsCycle bool `json:"isCycle"`
	// CycleAt is the ancestor material that was encountered again.
	CycleAt NodeID `json:"cycleAt,omitempty"`
}

// buildRow assembles a Row from traversal state. It defensively copies path
// so rows never alias walker slices.
func buildRow(v *Version, seq int64, pathID string, depth int, node NodeID,
	parent NodeID, edge *Edge, path []NodeID, cumQty float64,
	isCycle bool, cycleAt NodeID) Row {

	name := string(node)
	if n, ok := v.Node(node); ok && n.Name != "" {
		name = n.Name
	}

	r := Row{
		RowSeq:   seq,
		PathID:   pathID,
		Depth:    depth,
		NodeID:   node,
		NodeName: name,
		CumQty:   cumQty,
		Path:     append([]NodeID(nil), path...),
		IsCycle:  isCycle,
		CycleAt:  cycleAt,
	}
	if edge != nil {
		r.ParentID = edge.Parent
		r.EdgeID = edge.ID
		r.EdgeSeq = edge.Seq
		r.EdgeQty = edge.Qty
	} else {
		r.EdgeQty = 1
	}
	return r
}

// rootRow builds the anchor row for a query root.
func rootRow(v *Version, root NodeID) Row {
	return buildRow(v, 0, string(root), 0, root, "", nil,
		[]NodeID{root}, 1, false, "")
}
