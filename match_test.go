package delegation_test

import (
	"testing"

	"delegation"
)

func match(t *testing.T, sch *delegation.Schema, p *delegation.Pattern, n *delegation.Node) bool {
	t.Helper()
	return delegation.PatternMatches(sch, p, n)
}

func TestMatchExactTypeAndConstant(t *testing.T) {
	sch := paySchema()
	p := delegation.NewPattern("exact",
		delegation.NewPNode("Tx", delegation.NoValue(),
			delegation.Required(delegation.Leaf("Header", delegation.ConstValue("normal"))),
			delegation.Required(delegation.NewPNode("Payment", delegation.NoValue(),
				delegation.Required(delegation.Leaf("From", delegation.ConstValue("acct-alice"))),
				delegation.Required(delegation.Leaf("To", delegation.ConstValue("acct-bob"))),
				delegation.Required(delegation.Leaf("Amount", delegation.ConstValue("100"))),
			)),
		))

	good := txTree("normal", paymentNode("acct-alice", "acct-bob", "100"))
	if !match(t, sch, p, good) {
		t.Fatal("expected exact pattern to match the constructed request")
	}
	if match(t, sch, p, txTree("urgent", paymentNode("acct-alice", "acct-bob", "100"))) {
		t.Error("Header const normal matched urgent")
	}
	if match(t, sch, p, txTree("normal", paymentNode("acct-alice", "acct-bob", "500"))) {
		t.Error("Amount const 100 matched 500")
	}
	if match(t, sch, p, txTree("normal", paymentNode("acct-bob", "acct-alice", "100"))) {
		t.Error("swapped From/To matched fixed constants")
	}
}

func TestMatchWildcardTypeAndAnyValue(t *testing.T) {
	sch := splitSchema()
	// R -> any group -> any leaf with any enum value.
	p := delegation.NewPattern("wild",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.NewPNode(delegation.Wildcard, delegation.NoValue(),
				delegation.Required(delegation.Leaf(delegation.Wildcard, delegation.AnyValue()))))))

	for _, tc := range []struct{ g, l, v string }{
		{"G1", "LA", "a1"}, {"G1", "LA", "a2"},
		{"G2", "LB", "b1"}, {"G2", "LB", "b2"},
		{"G3", "LC", "c1"},
	} {
		tree := splitTree(tc.g, tc.l, tc.v)
		if err := sch.ValidateTree(tree); err != nil {
			t.Fatalf("fixture %s/%s/%s invalid: %v", tc.g, tc.l, tc.v, err)
		}
		if !match(t, sch, p, tree) {
			t.Errorf("wildcard pattern should match %s/%s/%s", tc.g, tc.l, tc.v)
		}
	}

	// A type wildcard does not cross schema position rules when matching a
	// concrete tree that is itself schema-valid; here a wrong root type fails
	// the exact root of the pattern.
	wrongRoot := &delegation.Node{Type: "X"}
	if match(t, sch, p, wrongRoot) {
		t.Error("pattern rooted at R matched node of type X")
	}
}

func TestMatchSharedVariableAcrossLeaves(t *testing.T) {
	sch := paySchema()
	// Self-transfer shape: From and To are the same variable "party".
	self := delegation.NewPattern("self-transfer",
		delegation.NewPNode("Tx", delegation.NoValue(),
			delegation.Required(delegation.Leaf("Header", delegation.ConstValue("normal"))),
			delegation.Required(delegation.NewPNode("Payment", delegation.NoValue(),
				delegation.Required(delegation.Leaf("From", delegation.VarValue("party"))),
				delegation.Required(delegation.Leaf("To", delegation.VarValue("party"))),
				delegation.Required(delegation.Leaf("Amount", delegation.ConstValue("100"))),
			)),
		))

	same := txTree("normal", paymentNode("acct-bob", "acct-bob", "100"))
	if err := sch.ValidateTree(same); err != nil {
		t.Fatal(err)
	}
	if !match(t, sch, self, same) {
		t.Error("same From/To should bind one variable and match")
	}

	diff := txTree("normal", paymentNode("acct-bob", "acct-carol", "100"))
	if err := sch.ValidateTree(diff); err != nil {
		t.Fatal(err)
	}
	if match(t, sch, self, diff) {
		t.Error("different From/To must violate the shared variable equality")
	}

	// A variable used once is unconstrained (binds any legal value).
	once := delegation.NewPattern("once",
		delegation.NewPNode("Tx", delegation.NoValue(),
			delegation.Required(delegation.Leaf("Header", delegation.VarValue("h"))),
			delegation.Required(delegation.NewPNode("Payment", delegation.NoValue(),
				delegation.Required(delegation.Leaf("From", delegation.ConstValue("acct-alice"))),
				delegation.Required(delegation.Leaf("To", delegation.ConstValue("acct-bob"))),
				delegation.Required(delegation.Leaf("Amount", delegation.ConstValue("100"))),
			)),
		))
	for _, h := range []string{"normal", "urgent"} {
		if !match(t, sch, once, txTree(h, paymentNode("acct-alice", "acct-bob", "100"))) {
			t.Errorf("single-occurrence variable should accept header %q", h)
		}
	}
}

func TestMatchOptionalSubtree(t *testing.T) {
	sch := paySchema()
	p := delegation.NewPattern("with-optional-memo",
		delegation.NewPNode("Payment", delegation.NoValue(),
			delegation.Required(delegation.Leaf("From", delegation.ConstValue("acct-alice"))),
			delegation.Required(delegation.Leaf("To", delegation.ConstValue("acct-bob"))),
			delegation.Required(delegation.Leaf("Amount", delegation.ConstValue("100"))),
			delegation.Optional(delegation.Leaf("Memo", delegation.ConstValue("gift"))),
		))

	if !match(t, sch, p, paymentNode("acct-alice", "acct-bob", "100")) {
		t.Error("optional Memo absent should match")
	}
	if !match(t, sch, p, paymentNode("acct-alice", "acct-bob", "100", memoNode("gift"))) {
		t.Error("optional Memo present with const value should match")
	}
	if match(t, sch, p, paymentNode("acct-alice", "acct-bob", "100", memoNode("rent"))) {
		t.Error("optional Memo present with wrong const value must not match")
	}
}

func TestMatchOrderedExactCover(t *testing.T) {
	sch := paySchema()
	p := delegation.NewPattern("ordered",
		delegation.NewPNode("Payment", delegation.NoValue(),
			delegation.Required(delegation.Leaf("From", delegation.AnyValue())),
			delegation.Required(delegation.Leaf("To", delegation.AnyValue())),
			delegation.Required(delegation.Leaf("Amount", delegation.AnyValue())),
		))

	// Correct order matches.
	if !match(t, sch, p, paymentNode("acct-alice", "acct-bob", "100")) {
		t.Error("ordered children should match")
	}

	// Reordered children must not match (order is significant).
	reordered := &delegation.Node{Type: "Payment", Children: []*delegation.Node{
		amountNode("100"), accountNode("From", "acct-alice"), accountNode("To", "acct-bob"),
	}}
	if match(t, sch, p, reordered) {
		t.Error("reordered children matched an order-sensitive pattern")
	}

	// Extra request child with no corresponding slot violates exact cover.
	extra := paymentNode("acct-alice", "acct-bob", "100", memoNode("gift"))
	if match(t, sch, p, extra) {
		t.Error("extra unmatched child must fail exact-cover matching")
	}

	// Missing child fails.
	missing := &delegation.Node{Type: "Payment", Children: []*delegation.Node{
		accountNode("From", "acct-alice"), accountNode("To", "acct-bob"),
	}}
	if match(t, sch, p, missing) {
		t.Error("missing required child matched")
	}

	// Nil inputs are safe.
	if delegation.PatternMatches(sch, p, nil) {
		t.Error("nil request matched")
	}
	if delegation.PatternMatches(sch, nil, paymentNode("a", "b", "1")) {
		t.Error("nil pattern matched")
	}
}

// interleaveSch drives the alignment/backtracking tests with a small custom
// vocabulary.
func interleaveSch() *delegation.Schema {
	return &delegation.Schema{
		MaxDepth:  4,
		RootTypes: []string{"D"},
		AllowedChildren: map[string][]string{
			"D": {"A", "M", "B", "T"},
		},
		TerminalValues: map[string][]string{
			"A": {"a", "b"},
			"B": {"a", "b"},
			"M": {"m"},
			"T": {"q", "r"},
		},
	}
}

func dNode(kids ...*delegation.Node) *delegation.Node {
	return &delegation.Node{Type: "D", Children: kids}
}

func term(typ, v string) *delegation.Node { return &delegation.Node{Type: typ, Value: v} }

func TestMatchVariableInterleavedWithOptionalSlot(t *testing.T) {
	sch := interleaveSch()
	// Shared variable x on required A and B leaves, with an optional M slot
	// physically between them.
	p := delegation.NewPattern("interleave-var",
		delegation.NewPNode("D", delegation.NoValue(),
			delegation.Required(delegation.Leaf("A", delegation.VarValue("x"))),
			delegation.Optional(delegation.Leaf("M", delegation.ConstValue("m"))),
			delegation.Required(delegation.Leaf("B", delegation.VarValue("x"))),
		))

	cases := []struct {
		name string
		tree *delegation.Node
		want bool
	}{
		{"optional absent, equal", dNode(term("A", "a"), term("B", "a")), true},
		{"optional absent, conflict", dNode(term("A", "a"), term("B", "b")), false},
		{"optional present, equal", dNode(term("A", "a"), term("M", "m"), term("B", "a")), true},
		{"optional present, conflict", dNode(term("A", "a"), term("M", "m"), term("B", "b")), false},
		{"optional present wrong value", dNode(term("A", "a"), term("M", "other"), term("B", "a")), false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			// "other" is outside the fixture enum; the matcher itself is
			// schema-independent, but CheckRequest would reject it.
			if tc.name != "optional present wrong value" {
				if err := sch.ValidateTree(tc.tree); err != nil {
					t.Fatalf("fixture invalid: %v", err)
				}
			}
			if got := match(t, sch, p, tc.tree); got != tc.want {
				t.Fatalf("match = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestMatchOptionalAlignmentBacktracking(t *testing.T) {
	sch := interleaveSch()
	// Slots: broad optional leaf sharing variable x; optional exact T=q;
	// required T leaf bound to x. With two request children the matcher must
	// explore skipping one optional slot while keeping order and bindings.
	p := delegation.NewPattern("ambiguous-align",
		delegation.NewPNode("D", delegation.NoValue(),
			delegation.Optional(delegation.Leaf(delegation.Wildcard, delegation.VarValue("x"))),
			delegation.Optional(delegation.Leaf("T", delegation.ConstValue("q"))),
			delegation.Required(delegation.Leaf("T", delegation.VarValue("x"))),
		))

	cases := []struct {
		name string
		tree *delegation.Node
		want bool
	}{
		{"two q, backtrack to shared alignment", dNode(term("T", "q"), term("T", "q")), true},
		{"q then r via skipping broad slot", dNode(term("T", "q"), term("T", "r")), true},
		{"r then q: no alignment unifies", dNode(term("T", "r"), term("T", "q")), false},
		{"three q fills every slot", dNode(term("T", "q"), term("T", "q"), term("T", "q")), true},
		{"three with conflict at shared var", dNode(term("T", "q"), term("T", "q"), term("T", "r")), false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if err := sch.ValidateTree(tc.tree); err != nil {
				t.Fatalf("fixture invalid: %v", err)
			}
			if got := match(t, sch, p, tc.tree); got != tc.want {
				t.Fatalf("match = %v, want %v", got, tc.want)
			}
		})
	}
}
