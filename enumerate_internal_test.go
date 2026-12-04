package delegation

import (
	"testing"
)

// TestEnumerateSplitWildExact verifies the enumerator produces exactly the
// five branch trees and that each one is schema-valid and matches its source
// pattern.
func TestEnumerateSplitWildExact(t *testing.T) {
	sch := &Schema{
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
	p := NewPattern("wild", NewPNode("R", NoValue(),
		Required(NewPNode(Wildcard, NoValue(),
			Required(Leaf(Wildcard, AnyValue()))))))

	trees, err := enumerateAppTrees(sch, []*Pattern{p}, 1000)
	if err != nil {
		t.Fatal(err)
	}
	if len(trees) != 5 {
		t.Fatalf("enumerated %d trees, want 5", len(trees))
	}
	wantKeys := map[string]bool{
		CanonicalKey(splitLike("G1", "LA", "a1")): false,
		CanonicalKey(splitLike("G1", "LA", "a2")): false,
		CanonicalKey(splitLike("G2", "LB", "b1")): false,
		CanonicalKey(splitLike("G2", "LB", "b2")): false,
		CanonicalKey(splitLike("G3", "LC", "c1")): false,
	}
	for _, tr := range trees {
		if err := sch.ValidateTree(tr); err != nil {
			t.Errorf("enumerated tree invalid: %v\n%s", err, CanonicalKey(tr))
		}
		if !PatternMatches(sch, p, tr) {
			t.Errorf("enumerated tree does not match its source pattern: %s", CanonicalKey(tr))
		}
		k := CanonicalKey(tr)
		if _, ok := wantKeys[k]; !ok {
			t.Errorf("unexpected enumerated tree %s", k)
		}
		wantKeys[k] = true
	}
	for k, seen := range wantKeys {
		if !seen {
			t.Errorf("missing expected tree %s", k)
		}
	}
}

func splitLike(g, l, v string) *Node {
	return &Node{Type: "R", Children: []*Node{{Type: g, Children: []*Node{{Type: l, Value: v}}}}}
}

// TestEnumerateSharedVariableIntersection proves variables are assigned once
// per pattern across all occurrences: From domain has 3 values, To has 4 with
// intersection of 3, so exactly the three equal-party trees are generated.
func TestEnumerateSharedVariableIntersection(t *testing.T) {
	sch := &Schema{
		MaxDepth:  3,
		RootTypes: []string{"Tx"},
		AllowedChildren: map[string][]string{
			"Tx":      {"Payment"},
			"Payment": {"From", "To", "Amount"},
		},
		TerminalValues: map[string][]string{
			"From":   {"alice", "bob", "carol"},
			"To":     {"alice", "bob", "carol", "dave"},
			"Amount": {"1"},
		},
	}
	p := NewPattern("self", NewPNode("Tx", NoValue(),
		Required(NewPNode("Payment", NoValue(),
			Required(Leaf("From", VarValue("party"))),
			Required(Leaf("To", VarValue("party"))),
			Required(Leaf("Amount", ConstValue("1")))))))

	trees, err := enumerateAppTrees(sch, []*Pattern{p}, 1000)
	if err != nil {
		t.Fatal(err)
	}
	if len(trees) != 3 {
		t.Fatalf("shared-variable enumeration produced %d trees, want 3: %v", len(trees), treeKeys(trees))
	}
	for _, tr := range trees {
		pay := tr.Children[0]
		from := pay.Children[0].Value
		to := pay.Children[1].Value
		if from != to {
			t.Errorf("variable not shared: From=%q To=%q", from, to)
		}
		if from == "dave" {
			t.Errorf("variable picked a value outside the intersection of occurrence domains")
		}
		if !PatternMatches(sch, p, tr) {
			t.Errorf("enumerated tree fails its own pattern: %s", CanonicalKey(tr))
		}
	}
}

// TestEnumerateDisjointVariableDomainsYieldsNothing covers the impossible
// unification case: one variable on leaves with disjoint enum domains.
func TestEnumerateDisjointVariableDomainsYieldsNothing(t *testing.T) {
	sch := &Schema{
		MaxDepth:  3,
		RootTypes: []string{"R"},
		AllowedChildren: map[string][]string{
			"R":  {"G1", "G2"},
			"G1": {"LA"},
			"G2": {"LB"},
		},
		TerminalValues: map[string][]string{
			"LA": {"a1", "a2"},
			"LB": {"b1", "b2"},
		},
	}
	p := NewPattern("disjoint-var", NewPNode("R", NoValue(),
		Required(NewPNode("G1", NoValue(), Required(Leaf("LA", VarValue("x"))))),
		Required(NewPNode("G2", NoValue(), Required(Leaf("LB", VarValue("x")))))))

	trees, err := enumerateAppTrees(sch, []*Pattern{p}, 1000)
	if err != nil {
		t.Fatal(err)
	}
	if len(trees) != 0 {
		t.Fatalf("disjoint variable domains must yield no trees, got %d", len(trees))
	}
}

// TestEnumerateDepthBoundPrunesTooDeepPattern verifies a pattern whose minimum
// chain exceeds MaxDepth has no schema-valid instantiation.
func TestEnumerateDepthBoundPrunesTooDeepPattern(t *testing.T) {
	sch := &Schema{
		MaxDepth:  2,
		RootTypes: []string{"R"},
		AllowedChildren: map[string][]string{
			"R": {"A"},
			"A": {"L"},
		},
		TerminalValues: map[string][]string{"L": {"v"}},
	}
	p := NewPattern("too-deep", NewPNode("R", NoValue(),
		Required(NewPNode("A", NoValue(), Required(Leaf("L", ConstValue("v")))))))

	trees, err := enumerateAppTrees(sch, []*Pattern{p}, 1000)
	if err != nil {
		t.Fatal(err)
	}
	if len(trees) != 0 {
		t.Fatalf("pattern deeper than MaxDepth must enumerate nothing, got %d", len(trees))
	}

	// At exactly the bound it enumerates one tree.
	sch.MaxDepth = 3
	trees, err = enumerateAppTrees(sch, []*Pattern{p}, 1000)
	if err != nil {
		t.Fatal(err)
	}
	if len(trees) != 1 {
		t.Fatalf("at MaxDepth=3 want 1 tree, got %d", len(trees))
	}
}

// TestEnumerateOptionalPresenceCounts verifies optional slot expansion counts.
func TestEnumerateOptionalPresenceCounts(t *testing.T) {
	sch := &Schema{
		MaxDepth:        3,
		RootTypes:       []string{"R"},
		AllowedChildren: map[string][]string{"R": {"L", "E"}},
		TerminalValues:  map[string][]string{"L": {"bad"}, "E": {"e1", "e2"}},
	}
	p := NewPattern("opt", NewPNode("R", NoValue(),
		Required(Leaf("L", ConstValue("bad"))),
		Optional(Leaf("E", AnyValue()))))

	trees, err := enumerateAppTrees(sch, []*Pattern{p}, 1000)
	if err != nil {
		t.Fatal(err)
	}
	// Absent E (1) + E=e1 + E=e2 = 3 distinct trees.
	if len(trees) != 3 {
		t.Fatalf("optional enumeration produced %d trees, want 3: %v", len(trees), treeKeys(trees))
	}
}

func treeKeys(trees []*Node) []string {
	out := make([]string, 0, len(trees))
	for _, tr := range trees {
		out = append(out, CanonicalKey(tr))
	}
	return out
}
