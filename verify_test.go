package delegation_test

import (
	"errors"
	"testing"

	"delegation"
)

// appSplitWild is the single application pattern whose wildcard type slots can
// instantiate every branch of splitSchema.
func appSplitWild() *delegation.Pattern {
	return delegation.NewPattern("app-split-wild",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.NewPNode(delegation.Wildcard, delegation.NoValue(),
				delegation.Required(delegation.Leaf(delegation.Wildcard, delegation.AnyValue()))))))
}

func parentBranch(name, group, leaf string) *delegation.Pattern {
	return delegation.NewPattern(name,
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.NewPNode(group, delegation.NoValue(),
				delegation.Required(delegation.Leaf(leaf, delegation.AnyValue()))))))
}

// TestJointCoverageUnionPass exercises the headline interleaving: each parent
// pattern covers only one branch of the application's wildcard language, and
// only their union covers the whole application.
func TestJointCoverageUnionPass(t *testing.T) {
	sch := splitSchema()
	parent := []*delegation.Pattern{
		parentBranch("parent-g1", "G1", "LA"),
		parentBranch("parent-g2", "G2", "LB"),
		parentBranch("parent-g3", "G3", "LC"),
	}
	v, err := delegation.NewVerifier(sch, parent, []*delegation.Pattern{appSplitWild()})
	if err != nil {
		t.Fatalf("NewVerifier: %v", err)
	}
	rep, err := v.Verify()
	if err != nil {
		t.Fatalf("Verify: %v", err)
	}
	if !rep.OK {
		t.Fatalf("union of three branch parents should cover the app; counterexample=%s",
			rep.CounterexampleKey)
	}
	if rep.AppTreeCount != 5 {
		t.Errorf("AppTreeCount = %d, want 5 (2+2+1 branch values)", rep.AppTreeCount)
	}
	if rep.ViolatingCount != 0 || rep.Counterexample != nil {
		t.Errorf("expected zero violations, got %+v", rep)
	}

	// No single parent pattern contains the whole application language: the
	// pairwise-subsumption shortcut would wrongly reject this delegation.
	g1Tree := splitTree("G1", "LA", "a1")
	g2Tree := splitTree("G2", "LB", "b1")
	g3Tree := splitTree("G3", "LC", "c1")
	if delegation.PatternMatches(sch, parent[0], g2Tree) || delegation.PatternMatches(sch, parent[0], g3Tree) {
		t.Error("parent-g1 unexpectedly matches non-G1 branches")
	}
	if !v.AppSigns(g1Tree) || !v.AppSigns(g2Tree) || !v.AppSigns(g3Tree) {
		t.Error("verifier AppSigns must accept every enumerated branch")
	}
	if !v.ParentAllows(g1Tree) || !v.ParentAllows(g2Tree) || !v.ParentAllows(g3Tree) {
		t.Error("parent union must allow every branch")
	}

	// CheckRequest uses the same semantics for a live local request.
	rc := v.CheckRequest(g2Tree)
	if !rc.Valid || !rc.AppSigns || !rc.ParentAllows {
		t.Errorf("CheckRequest(g2) = %+v", rc)
	}
	if rc.MatchedAppPattern != "app-split-wild" || rc.MatchedParentPattern != "parent-g2" {
		t.Errorf("matched names app=%q parent=%q", rc.MatchedAppPattern, rc.MatchedParentPattern)
	}
}

// TestJointCoverageMissedBranchReturnsMinimalWitness is the out-of-bounds
// counterpart: the G3 branch is absent from the parent union, and the unique
// smallest violating request is returned.
func TestJointCoverageMissedBranchReturnsMinimalWitness(t *testing.T) {
	sch := splitSchema()
	parent := []*delegation.Pattern{
		parentBranch("parent-g1", "G1", "LA"),
		parentBranch("parent-g2", "G2", "LB"),
	}
	rep, err := delegation.VerifyDelegation(sch, parent, []*delegation.Pattern{appSplitWild()})
	if err != nil {
		t.Fatalf("VerifyDelegation: %v", err)
	}
	if rep.OK {
		t.Fatal("expected containment failure when G3 is not parented")
	}
	want := splitTree("G3", "LC", "c1")
	if rep.Counterexample == nil || keyOf(rep.Counterexample) != keyOf(want) {
		t.Fatalf("counterexample = %v (%s), want %s", rep.Counterexample, rep.CounterexampleKey, keyOf(want))
	}
	if rep.CounterexampleNodes != 3 {
		t.Errorf("CounterexampleNodes = %d, want 3", rep.CounterexampleNodes)
	}
	if rep.ViolatingCount != 1 || rep.AppTreeCount != 5 {
		t.Errorf("counts: violating=%d app=%d, want 1/5", rep.ViolatingCount, rep.AppTreeCount)
	}

	v, _ := delegation.NewVerifier(sch, parent, []*delegation.Pattern{appSplitWild()})
	rc := v.CheckRequest(want)
	if !rc.Valid {
		t.Fatalf("witness must be schema-valid: %v", rc.ValidationError)
	}
	if !rc.AppSigns {
		t.Error("witness must be signable by the application")
	}
	if rc.ParentAllows {
		t.Error("witness must NOT be authorized by the parent")
	}
}

// TestAppPatternsJointlyCoveredByBroadParent covers the symmetric hint: each
// application pattern covers one slice and together the set is contained by
// one broad parent pattern.
func TestAppPatternsJointlyCoveredByBroadParent(t *testing.T) {
	sch := splitSchema()
	app := []*delegation.Pattern{
		parentBranch("ws-g1", "G1", "LA"),
		parentBranch("ws-g2", "G2", "LB"),
		parentBranch("ws-g3", "G3", "LC"),
	}
	broadParent := delegation.NewPattern("parent-broad-wild", appSplitWild().Root)
	rep, err := delegation.VerifyDelegation(sch, []*delegation.Pattern{broadParent}, app)
	if err != nil {
		t.Fatalf("Verify: %v", err)
	}
	if !rep.OK {
		t.Fatalf("broad parent should cover the joint app set; witness=%s", rep.CounterexampleKey)
	}
	if rep.AppTreeCount != 5 {
		t.Errorf("AppTreeCount = %d, want 5", rep.AppTreeCount)
	}
}

// TestMinimalCounterexampleAcrossPatternsAndOptionalPruning verifies that the
// fewest-node violating request wins across app patterns and that optional
// subtrees are absent in the minimal witness.
func TestMinimalCounterexampleAcrossPatterns(t *testing.T) {
	sch := miniSchema()
	parent := []*delegation.Pattern{
		delegation.NewPattern("parent-only-ok",
			delegation.NewPNode("R", delegation.NoValue(),
				delegation.Required(delegation.Leaf("L", delegation.ConstValue("ok"))))),
	}

	appSmall := delegation.NewPattern("ws-direct-bad",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.Leaf("L", delegation.ConstValue("bad")))))

	midNode := delegation.NewPNode("Mid", delegation.NoValue(),
		delegation.Required(delegation.Leaf("L", delegation.ConstValue("bad"))),
		delegation.Optional(delegation.Leaf("E", delegation.AnyValue())),
	)
	appBig := delegation.NewPattern("ws-mid-bad-optional-e",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(midNode)))

	rep, err := delegation.VerifyDelegation(sch, parent, []*delegation.Pattern{appSmall, appBig})
	if err != nil {
		t.Fatalf("Verify: %v", err)
	}
	if rep.OK {
		t.Fatal("expected failure")
	}
	wantSmall := rLeaf("bad")
	if keyOf(rep.Counterexample) != keyOf(wantSmall) {
		t.Fatalf("minimal witness = %s, want %s (2-node direct bad)", rep.CounterexampleKey, keyOf(wantSmall))
	}
	if rep.CounterexampleNodes != 2 {
		t.Errorf("nodes = %d, want 2", rep.CounterexampleNodes)
	}
	// 1 direct + 1 mid without E + 2 mid with E values.
	if rep.ViolatingCount != 4 {
		t.Errorf("ViolatingCount = %d, want 4", rep.ViolatingCount)
	}
	if rep.AppTreeCount != 4 {
		t.Errorf("AppTreeCount = %d, want 4", rep.AppTreeCount)
	}

	// Without the small pattern, the minimal witness prunes the optional E.
	rep2, err := delegation.VerifyDelegation(sch, parent, []*delegation.Pattern{appBig})
	if err != nil {
		t.Fatalf("Verify big-only: %v", err)
	}
	wantMid := rMidBad(false, "")
	if keyOf(rep2.Counterexample) != keyOf(wantMid) {
		t.Fatalf("big-only witness = %s, want %s (3-node Mid/L/bad, E absent)",
			rep2.CounterexampleKey, keyOf(wantMid))
	}
	if rep2.CounterexampleNodes != 3 {
		t.Errorf("nodes = %d, want 3", rep2.CounterexampleNodes)
	}
}

// TestTieBreakDeterministicAndOrderIndependent checks equal-size witnesses are
// selected by canonical key and that pattern order does not change the result.
func TestTieBreakDeterministicAndOrderIndependent(t *testing.T) {
	sch := tieSchema()
	parent := []*delegation.Pattern{
		delegation.NewPattern("parent-ok-only",
			delegation.NewPNode("R", delegation.NoValue(),
				delegation.Required(delegation.Leaf("L", delegation.ConstValue("ok"))))),
	}
	appBad := delegation.NewPattern("ws-bad",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.Leaf("L", delegation.ConstValue("bad")))))
	appWorse := delegation.NewPattern("ws-worse",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.Leaf("L", delegation.ConstValue("worse")))))

	run := func(apps []*delegation.Pattern) *delegation.Report {
		rep, err := delegation.VerifyDelegation(sch, parent, apps)
		if err != nil {
			t.Fatalf("Verify: %v", err)
		}
		if rep.OK {
			t.Fatal("expected failure")
		}
		return rep
	}

	r1 := run([]*delegation.Pattern{appWorse, appBad})
	r2 := run([]*delegation.Pattern{appBad, appWorse})
	r1Bad := r1.Counterexample.Children[0].Value
	r2Bad := r2.Counterexample.Children[0].Value
	if r1Bad != "bad" || r2Bad != "bad" {
		t.Fatalf("tie-break should pick canonical-smallest 'bad', got %q / %q", r1Bad, r2Bad)
	}
	if r1.CounterexampleKey != r2.CounterexampleKey {
		t.Fatalf("pattern order changed witness: %s vs %s", r1.CounterexampleKey, r2.CounterexampleKey)
	}
	if r1.CounterexampleNodes != 2 || r1.ViolatingCount != 2 {
		t.Errorf("nodes=%d violating=%d, want 2/2", r1.CounterexampleNodes, r1.ViolatingCount)
	}

	// A single broad Any app pattern yields the same tie selection.
	appAny := delegation.NewPattern("ws-any",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.Leaf("L", delegation.AnyValue()))))
	r3 := run([]*delegation.Pattern{appAny})
	if got := r3.Counterexample.Children[0].Value; got != "bad" {
		t.Errorf("broad app tie-break picked %q, want bad", got)
	}
}

func TestEmptyPatternSets(t *testing.T) {
	sch := miniSchema()
	appBad := []*delegation.Pattern{delegation.NewPattern("a",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.Leaf("L", delegation.ConstValue("bad")))))}
	parentOK := []*delegation.Pattern{delegation.NewPattern("p",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.Leaf("L", delegation.ConstValue("ok")))))}

	// No application patterns: empty signable language -> vacuous pass.
	rep, err := delegation.VerifyDelegation(sch, parentOK, nil)
	if err != nil {
		t.Fatal(err)
	}
	if !rep.OK || rep.AppTreeCount != 0 {
		t.Fatalf("empty app should pass with 0 trees, got %+v", rep)
	}

	// No parent patterns: deny-all permission -> the app's tree is the witness.
	rep, err = delegation.VerifyDelegation(sch, nil, appBad)
	if err != nil {
		t.Fatal(err)
	}
	if rep.OK || rep.CounterexampleNodes != 2 || rep.Counterexample.Children[0].Value != "bad" {
		t.Fatalf("empty parent must deny all, got %+v", rep)
	}
}

func TestConstructorValidation(t *testing.T) {
	sch := paySchema()

	if _, err := delegation.NewVerifier(nil, nil, nil); !errors.Is(err, delegation.ErrInvalidSchema) {
		t.Fatalf("nil schema want ErrInvalidSchema, got %v", err)
	}

	badType := delegation.NewPattern("bad-type",
		delegation.NewPNode("Tx", delegation.NoValue(),
			delegation.Required(delegation.Leaf("DoesNotExist", delegation.ConstValue("x")))))
	if _, err := delegation.NewVerifier(sch, nil, []*delegation.Pattern{badType}); !errors.Is(err, delegation.ErrInvalidPattern) {
		t.Fatalf("unknown type want ErrInvalidPattern, got %v", err)
	}

	badConst := delegation.NewPattern("bad-const",
		delegation.NewPNode("Tx", delegation.NoValue(),
			delegation.Required(delegation.Leaf("Header", delegation.ConstValue("not-an-enum")))))
	if _, err := delegation.NewVerifier(sch, nil, []*delegation.Pattern{badConst}); !errors.Is(err, delegation.ErrInvalidPattern) {
		t.Fatalf("illegal constant want ErrInvalidPattern, got %v", err)
	}

	// Schema itself invalid propagates.
	if _, err := delegation.NewVerifier(&delegation.Schema{MaxDepth: 0}, nil, nil); !errors.Is(err, delegation.ErrInvalidSchema) {
		t.Fatalf("bad schema want ErrInvalidSchema, got %v", err)
	}
}

func TestEnumerationLimitIsAnErrorNotAWrongVerdict(t *testing.T) {
	sch := tieSchema()
	appAny := []*delegation.Pattern{delegation.NewPattern("any",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.Leaf("L", delegation.AnyValue()))))}
	_, err := delegation.VerifyDelegation(sch, nil, appAny, delegation.WithMaxAppTrees(1))
	if !errors.Is(err, delegation.ErrEnumerationLimit) {
		t.Fatalf("want ErrEnumerationLimit, got %v", err)
	}
}

// themedVerifier builds the realistic offline-signing delegation used by the
// live-request checks: a broad parent permission and two narrow workstation
// application patterns.
func themedVerifier(t *testing.T) *delegation.Verifier {
	t.Helper()
	sch := paySchema()

	parentPayment := delegation.NewPNode("Payment", delegation.NoValue(),
		delegation.Required(delegation.Leaf("From", delegation.AnyValue())),
		delegation.Required(delegation.Leaf("To", delegation.AnyValue())),
		delegation.Required(delegation.Leaf("Amount", delegation.AnyValue())),
		delegation.Optional(delegation.Leaf("Memo", delegation.AnyValue())),
	)
	parent := []*delegation.Pattern{
		delegation.NewPattern("parent-broad-pay",
			delegation.NewPNode("Tx", delegation.NoValue(),
				delegation.Required(delegation.Leaf("Header", delegation.AnyValue())),
				delegation.Required(parentPayment),
			)),
	}

	normalPayment := delegation.NewPNode("Payment", delegation.NoValue(),
		delegation.Required(delegation.Leaf("From", delegation.ConstValue("acct-alice"))),
		delegation.Required(delegation.Leaf("To", delegation.ConstValue("acct-bob"))),
		delegation.Required(delegation.Leaf("Amount", delegation.ConstValue("100"))),
		delegation.Optional(delegation.Leaf("Memo", delegation.ConstValue("gift"))),
	)
	urgentPayment := delegation.NewPNode("Payment", delegation.NoValue(),
		delegation.Required(delegation.Leaf("From", delegation.AnyValue())),
		delegation.Required(delegation.Leaf("To", delegation.AnyValue())),
		delegation.Required(delegation.Leaf("Amount", delegation.ConstValue("500"))),
	)
	app := []*delegation.Pattern{
		delegation.NewPattern("ws-normal-alice-bob-100",
			delegation.NewPNode("Tx", delegation.NoValue(),
				delegation.Required(delegation.Leaf("Header", delegation.ConstValue("normal"))),
				delegation.Required(normalPayment),
			)),
		delegation.NewPattern("ws-urgent-500",
			delegation.NewPNode("Tx", delegation.NoValue(),
				delegation.Required(delegation.Leaf("Header", delegation.ConstValue("urgent"))),
				delegation.Required(urgentPayment),
			)),
	}

	v, err := delegation.NewVerifier(sch, parent, app)
	if err != nil {
		t.Fatalf("NewVerifier: %v", err)
	}
	rep, err := v.Verify()
	if err != nil {
		t.Fatalf("Verify: %v", err)
	}
	if !rep.OK {
		t.Fatalf("themed delegation should be fully contained: %s", rep.CounterexampleKey)
	}
	return v
}

func TestCheckRequestUsesSameMatchingSemantics(t *testing.T) {
	v := themedVerifier(t)

	cases := []struct {
		name           string
		tree           *delegation.Node
		wantValid      bool
		wantApp        bool
		wantParent     bool
		wantAppName    string
		wantParentName string
	}{
		{
			name:           "app narrow exact request",
			tree:           txTree("normal", paymentNode("acct-alice", "acct-bob", "100")),
			wantValid:      true,
			wantApp:        true,
			wantParent:     true,
			wantAppName:    "ws-normal-alice-bob-100",
			wantParentName: "parent-broad-pay",
		},
		{
			name:           "optional memo present",
			tree:           txTree("normal", paymentNode("acct-alice", "acct-bob", "100", memoNode("gift"))),
			wantValid:      true,
			wantApp:        true,
			wantParent:     true,
			wantAppName:    "ws-normal-alice-bob-100",
			wantParentName: "parent-broad-pay",
		},
		{
			name:           "second app pattern urgent 500",
			tree:           txTree("urgent", paymentNode("acct-carol", "acct-dave", "500")),
			wantValid:      true,
			wantApp:        true,
			wantParent:     true,
			wantAppName:    "ws-urgent-500",
			wantParentName: "parent-broad-pay",
		},
		{
			name:           "schema-valid but outside workstation scope",
			tree:           txTree("normal", paymentNode("acct-carol", "acct-dave", "5000")),
			wantValid:      true,
			wantApp:        false,
			wantParent:     true,
			wantParentName: "parent-broad-pay",
		},
		{
			name:      "schema-invalid enum",
			tree:      txTree("normal", paymentNode("acct-alice", "acct-bob", "9999")),
			wantValid: false,
			wantApp:   false,
		},
		{
			name:      "schema-invalid illegal child edge",
			tree:      deepInvalidPayTree(),
			wantValid: false,
			wantApp:   false,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			rc := v.CheckRequest(tc.tree)
			if rc.Valid != tc.wantValid {
				t.Fatalf("Valid = %v (err=%v), want %v", rc.Valid, rc.ValidationError, tc.wantValid)
			}
			if rc.AppSigns != tc.wantApp {
				t.Errorf("AppSigns = %v, want %v", rc.AppSigns, tc.wantApp)
			}
			if rc.ParentAllows != tc.wantParent {
				t.Errorf("ParentAllows = %v, want %v", rc.ParentAllows, tc.wantParent)
			}
			if rc.AppSigns && rc.MatchedAppPattern != tc.wantAppName {
				t.Errorf("MatchedAppPattern = %q, want %q", rc.MatchedAppPattern, tc.wantAppName)
			}
			if rc.ParentAllows && rc.MatchedParentPattern != tc.wantParentName {
				t.Errorf("MatchedParentPattern = %q, want %q", rc.MatchedParentPattern, tc.wantParentName)
			}
			if !tc.wantValid && rc.ValidationError == nil {
				t.Error("expected ValidationError for invalid request")
			}
		})
	}
}

// deepInvalidPayTree builds a pay-schema tree containing an illegal child edge
// (an Amount node given children), so ValidateTree rejects it.
func deepInvalidPayTree() *delegation.Node {
	return &delegation.Node{Type: "Tx", Children: []*delegation.Node{
		headerNode("normal"),
		{Type: "Payment", Children: []*delegation.Node{
			accountNode("From", "acct-alice"),
			accountNode("To", "acct-bob"),
			amountNode("100"),
			{Type: "Amount", Value: "100", Children: []*delegation.Node{
				memoNode("gift"),
			}},
		}},
	}}
}

func TestCheckRequestVariableEqualityLive(t *testing.T) {
	sch := paySchema()

	selfPayment := delegation.NewPNode("Payment", delegation.NoValue(),
		delegation.Required(delegation.Leaf("From", delegation.VarValue("party"))),
		delegation.Required(delegation.Leaf("To", delegation.VarValue("party"))),
		delegation.Required(delegation.Leaf("Amount", delegation.AnyValue())),
	)
	self := delegation.NewPattern("ws-self-transfer",
		delegation.NewPNode("Tx", delegation.NoValue(),
			delegation.Required(delegation.Leaf("Header", delegation.AnyValue())),
			delegation.Required(selfPayment)))

	parentPayment := delegation.NewPNode("Payment", delegation.NoValue(),
		delegation.Required(delegation.Leaf("From", delegation.AnyValue())),
		delegation.Required(delegation.Leaf("To", delegation.AnyValue())),
		delegation.Required(delegation.Leaf("Amount", delegation.AnyValue())),
	)
	parent := []*delegation.Pattern{delegation.NewPattern("parent-all",
		delegation.NewPNode("Tx", delegation.NoValue(),
			delegation.Required(delegation.Leaf("Header", delegation.AnyValue())),
			delegation.Required(parentPayment)))}

	v, err := delegation.NewVerifier(sch, parent, []*delegation.Pattern{self})
	if err != nil {
		t.Fatal(err)
	}
	// Containment holds: every self-transfer instantiation is a normal pay
	// tree covered by the broad parent.
	rep, err := v.Verify()
	if err != nil || !rep.OK {
		t.Fatalf("self-transfer delegation should pass: err=%v rep=%+v", err, rep)
	}

	equal := txTree("normal", paymentNode("acct-carol", "acct-carol", "1000"))
	if rc := v.CheckRequest(equal); !rc.Valid || !rc.AppSigns || !rc.ParentAllows {
		t.Errorf("equal-party request: %+v", rc)
	}
	different := txTree("normal", paymentNode("acct-carol", "acct-dave", "1000"))
	if rc := v.CheckRequest(different); !rc.Valid || rc.AppSigns || !rc.ParentAllows {
		t.Errorf("different-party request should be valid and parent-allowed but not app-signable: %+v", rc)
	}
}
