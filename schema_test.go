package delegation_test

import (
	"errors"
	"testing"

	"delegation"
)

func TestSchemaValidateAcceptsFixtures(t *testing.T) {
	for name, sch := range map[string]*delegation.Schema{
		"pay":   paySchema(),
		"split": splitSchema(),
		"mini":  miniSchema(),
		"tie":   tieSchema(),
	} {
		if err := sch.Validate(); err != nil {
			t.Errorf("%s schema Validate: unexpected error: %v", name, err)
		}
	}
}

func TestSchemaValidateRejectsMalformed(t *testing.T) {
	cases := []struct {
		name string
		sch  *delegation.Schema
	}{
		{"nil", nil},
		{"zero depth", &delegation.Schema{MaxDepth: 0, RootTypes: []string{"R"}}},
		{"negative depth", &delegation.Schema{MaxDepth: -1, RootTypes: []string{"R"}}},
		{"no roots", &delegation.Schema{MaxDepth: 2, RootTypes: nil}},
		{"empty root type", &delegation.Schema{MaxDepth: 2, RootTypes: []string{""}}},
		{"empty child type", &delegation.Schema{MaxDepth: 2, RootTypes: []string{"R"}, AllowedChildren: map[string][]string{"R": {"L", ""}}}},
		{"empty enum domain", &delegation.Schema{MaxDepth: 2, RootTypes: []string{"R"}, TerminalValues: map[string][]string{"L": {}}}},
		{"empty enum value", &delegation.Schema{MaxDepth: 2, RootTypes: []string{"R"}, TerminalValues: map[string][]string{"L": {"ok", ""}}}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := tc.sch.Validate()
			if !errors.Is(err, delegation.ErrInvalidSchema) {
				t.Fatalf("want ErrInvalidSchema, got %v", err)
			}
		})
	}
}

func TestValidateTreeBoundaries(t *testing.T) {
	sch := paySchema()

	// Exactly MaxDepth (4): Tx(1) -> Payment(2) -> Amount(3). Add a chain to
	// hit depth 4? Pay fixture's deepest is 3; build a depth-4 legal chain via
	// the split-style? Instead assert the pay tree (depth 3) is valid and a
	// artificially deep chain is rejected.
	good := txTree("normal", paymentNode("acct-alice", "acct-bob", "100", memoNode("gift")))
	if err := sch.ValidateTree(good); err != nil {
		t.Fatalf("valid pay tree rejected: %v", err)
	}

	// Depth boundary on the mini schema (MaxDepth 5): R(1)->Mid(2)->E(3) is
	// well inside; construct a chain R->Mid->L? L is terminal with value, can't
	// have children per table. Build a dedicated depth chain schema below.
	depthSch := &delegation.Schema{
		MaxDepth:  4,
		RootTypes: []string{"D0"},
		AllowedChildren: map[string][]string{
			"D0": {"D1"},
			"D1": {"D2"},
			"D2": {"Leaf"},
		},
		TerminalValues: map[string][]string{"Leaf": {"v"}},
	}
	atLimit := &delegation.Node{Type: "D0", Children: []*delegation.Node{{
		Type: "D1", Children: []*delegation.Node{{
			Type: "D2", Children: []*delegation.Node{{Type: "Leaf", Value: "v"}},
		}},
	}}}
	if err := depthSch.ValidateTree(atLimit); err != nil {
		t.Fatalf("tree at exactly MaxDepth accepted? rejected: %v", err)
	}
	over := &delegation.Node{Type: "D0", Children: []*delegation.Node{{
		Type: "D1", Children: []*delegation.Node{{
			Type: "D2", Children: []*delegation.Node{{
				Type: "D2", Children: []*delegation.Node{{Type: "Leaf", Value: "v"}},
			}},
		}},
	}}}
	err := depthSch.ValidateTree(over)
	if !errors.Is(err, delegation.ErrInvalidTree) {
		t.Fatalf("depth-over-limit want ErrInvalidTree, got %v", err)
	}
}

func TestValidateTreeChildAndEnumBoundaries(t *testing.T) {
	sch := paySchema()

	// Illegal child type.
	badChild := txTree("normal", paymentNode("acct-alice", "acct-bob", "100"))
	badChild.Children[1].Children[0].Type = "Evil" // From slot now type Evil
	err := sch.ValidateTree(badChild)
	if !errors.Is(err, delegation.ErrInvalidTree) {
		t.Fatalf("illegal child want ErrInvalidTree, got %v", err)
	}

	// Legal child at the last table entry (Memo) and first entry (From);
	// use carol as From (in the From domain) and dave as To (To-only account).
	edge := txTree("urgent", paymentNode("acct-carol", "acct-dave", "5000", memoNode("salary")))
	if err := sch.ValidateTree(edge); err != nil {
		t.Fatalf("boundary enum/table tree rejected: %v", err)
	}

	// Enum value outside the finite domain.
	badEnum := txTree("normal", paymentNode("acct-alice", "acct-bob", "99999"))
	if err := sch.ValidateTree(badEnum); !errors.Is(err, delegation.ErrInvalidTree) {
		t.Fatalf("bad enum want ErrInvalidTree, got %v", err)
	}

	// Terminal type missing its value.
	missingValue := &delegation.Node{Type: "Tx", Children: []*delegation.Node{
		{Type: "Header"}, // Header is terminal-typed but Value == ""
		paymentNode("acct-alice", "acct-bob", "100"),
	}}
	if err := sch.ValidateTree(missingValue); !errors.Is(err, delegation.ErrInvalidTree) {
		t.Fatalf("missing terminal value want ErrInvalidTree, got %v", err)
	}

	// Non-terminal type carrying a value.
	structuralWithValue := splitTree("G1", "LA", "a1")
	structuralWithValue.Children[0].Value = "oops" // G1 is structural
	ss := splitSchema()
	if err := ss.ValidateTree(structuralWithValue); !errors.Is(err, delegation.ErrInvalidTree) {
		t.Fatalf("value on structural type want ErrInvalidTree, got %v", err)
	}

	// Wrong root type.
	wrongRoot := &delegation.Node{Type: "Nope"}
	if err := sch.ValidateTree(wrongRoot); !errors.Is(err, delegation.ErrInvalidTree) {
		t.Fatalf("wrong root want ErrInvalidTree, got %v", err)
	}

	// Nil node.
	if err := sch.ValidateTree(nil); !errors.Is(err, delegation.ErrInvalidTree) {
		t.Fatalf("nil tree want ErrInvalidTree, got %v", err)
	}
}

func TestCountNodesAndCanonicalKey(t *testing.T) {
	tree := txTree("normal", paymentNode("acct-alice", "acct-bob", "100", memoNode("gift")))
	// Tx + Header + Payment + From + To + Amount + Memo = 7.
	if got := delegation.CountNodes(tree); got != 7 {
		t.Fatalf("CountNodes = %d, want 7", got)
	}
	if delegation.CountNodes(nil) != 0 {
		t.Fatal("CountNodes(nil) = 0")
	}

	k1 := delegation.CanonicalKey(tree)
	k2 := delegation.CanonicalKey(tree)
	if k1 != k2 {
		t.Fatal("CanonicalKey not deterministic")
	}
	other := txTree("urgent", paymentNode("acct-alice", "acct-bob", "100", memoNode("gift")))
	if k1 == delegation.CanonicalKey(other) {
		t.Fatal("CanonicalKey collided for different Header value")
	}

	// Key is order sensitive.
	reordered := paymentNode("acct-bob", "acct-alice", "100")
	if keyOf(reordered) == keyOf(paymentNode("acct-alice", "acct-bob", "100")) {
		t.Fatal("CanonicalKey ignored child order")
	}

	// Clone is a deep, independent copy.
	clone := delegation.CloneNode(tree)
	clone.Children[0].Value = "urgent"
	if tree.Children[0].Value != "normal" {
		t.Fatal("CloneNode did not deep-copy terminal value")
	}
	clone.Children[1].Children[0].Type = "Mutated"
	if tree.Children[1].Children[0].Type != "From" {
		t.Fatal("CloneNode did not deep-copy children")
	}
}
