package delegation_test

import "delegation"

// paySchema is the themed offline-signing domain used by the normal-scenario
// and live-request tests:
//
//	Tx (root) -> Header (terminal kind) + Payment
//	Payment   -> From / To / Amount (terminal enums) + optional-in-pattern Memo
const payMaxDepth = 4

func paySchema() *delegation.Schema {
	return &delegation.Schema{
		MaxDepth:  payMaxDepth,
		RootTypes: []string{"Tx"},
		AllowedChildren: map[string][]string{
			"Tx":      {"Header", "Payment"},
			"Header":  {},
			"Payment": {"From", "To", "Amount", "Memo"},
			"From":    {},
			"To":      {},
			"Amount":  {},
			"Memo":    {},
		},
		TerminalValues: map[string][]string{
			"Header": {"normal", "urgent"},
			"From":   {"acct-alice", "acct-bob", "acct-carol"},
			"To":     {"acct-alice", "acct-bob", "acct-carol", "acct-dave"},
			"Amount": {"100", "500", "1000", "5000"},
			"Memo":   {"gift", "rent", "salary"},
		},
	}
}

// splitSchema is the joint-coverage fixture: one wildcard application pattern
// can instantiate three branch families (G1/LA, G2/LB, G3/LC); parent patterns
// may cover the branches separately.
func splitSchema() *delegation.Schema {
	return &delegation.Schema{
		MaxDepth:  3,
		RootTypes: []string{"R"},
		AllowedChildren: map[string][]string{
			"R":  {"G1", "G2", "G3"},
			"G1": {"LA"},
			"G2": {"LB"},
			"G3": {"LC"},
		},
		TerminalValues: map[string][]string{
			"LA": {"a1", "a2"},
			"LB": {"b1", "b2"},
			"LC": {"c1"},
		},
	}
}

// miniSchema is the minimal-counterexample fixture. R may take a direct L leaf
// (a 2-node request) or a Mid branch that carries a fixed bad L leaf and an
// optional E subtree (3 or 4 nodes).
func miniSchema() *delegation.Schema {
	return &delegation.Schema{
		MaxDepth:  5,
		RootTypes: []string{"R"},
		AllowedChildren: map[string][]string{
			"R":   {"L", "Mid"},
			"Mid": {"L", "E"},
			"L":   {},
			"E":   {},
		},
		TerminalValues: map[string][]string{
			"L": {"ok", "bad"},
			"E": {"e1", "e2"},
		},
	}
}

// tieSchema has two violating enum values of identical tree size so that the
// deterministic tie-break (canonical key order) is exercised.
func tieSchema() *delegation.Schema {
	return &delegation.Schema{
		MaxDepth:        2,
		RootTypes:       []string{"R"},
		AllowedChildren: map[string][]string{"R": {"L"}},
		TerminalValues:  map[string][]string{"L": {"ok", "bad", "worse"}},
	}
}

// --- concrete tree builders ---

func headerNode(kind string) *delegation.Node {
	return &delegation.Node{Type: "Header", Value: kind}
}

func accountNode(typ, acct string) *delegation.Node {
	return &delegation.Node{Type: typ, Value: acct}
}

func amountNode(v string) *delegation.Node {
	return &delegation.Node{Type: "Amount", Value: v}
}

func memoNode(v string) *delegation.Node {
	return &delegation.Node{Type: "Memo", Value: v}
}

func paymentNode(from, to, amount string, memos ...*delegation.Node) *delegation.Node {
	kids := []*delegation.Node{
		accountNode("From", from),
		accountNode("To", to),
		amountNode(amount),
	}
	kids = append(kids, memos...)
	return &delegation.Node{Type: "Payment", Children: kids}
}

func txTree(header string, pay *delegation.Node) *delegation.Node {
	return &delegation.Node{Type: "Tx", Children: []*delegation.Node{headerNode(header), pay}}
}

// splitTree builds R(Gx(Ly(value))).
func splitTree(g, l, v string) *delegation.Node {
	return &delegation.Node{Type: "R", Children: []*delegation.Node{
		{Type: g, Children: []*delegation.Node{{Type: l, Value: v}}},
	}}
}

func rLeaf(value string) *delegation.Node {
	return &delegation.Node{Type: "R", Children: []*delegation.Node{{Type: "L", Value: value}}}
}

func rMidBad(withE bool, eValue string) *delegation.Node {
	midKids := []*delegation.Node{{Type: "L", Value: "bad"}}
	if withE {
		midKids = append(midKids, &delegation.Node{Type: "E", Value: eValue})
	}
	return &delegation.Node{Type: "R", Children: []*delegation.Node{{Type: "Mid", Children: midKids}}}
}

// keyOf is a short alias for the deterministic canonical encoding.
func keyOf(n *delegation.Node) string { return delegation.CanonicalKey(n) }
