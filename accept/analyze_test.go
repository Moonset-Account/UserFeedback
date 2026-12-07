package accept_test

import (
	"errors"
	"reflect"
	"testing"

	"issuanceaccept/accept"
)

func TestSafeLinchpinWeakestGuarantee(t *testing.T) {
	req := safeLinchpinRequest()
	r := mustAnalyze(t, req)
	checkAllWitnesses(t, req, r)

	if r.Status != accept.StatusSafe {
		t.Fatalf("status = %q, want %q; decision=%s", r.Status, accept.StatusSafe, r.Decision)
	}
	wantStrings(t, opStringsOf(r.NecessarilyHonest), []string{"op-c"}, "necessarilyHonest")

	if r.Stats.MinimalSetsA != 2 || r.Stats.MinimalSetsB != 2 {
		t.Fatalf("minimal counts A=%d B=%d, want 2/2", r.Stats.MinimalSetsA, r.Stats.MinimalSetsB)
	}
	if r.Stats.LegalSetsA != 3 || r.Stats.LegalSetsB != 3 {
		t.Fatalf("legal counts A=%d B=%d, want 3/3 (AC, BC, ABC)", r.Stats.LegalSetsA, r.Stats.LegalSetsB)
	}
	if r.Stats.PairsEvaluated != 4 {
		t.Fatalf("pairs evaluated = %d, want 4", r.Stats.PairsEvaluated)
	}
	wantStrings(t, memberKeys(r.MinimalSetsA), []string{"m-a,m-c", "m-b,m-c"}, "minimalA keys")

	if r.Weakest == nil {
		t.Fatal("safe report must carry Weakest guarantee")
	}
	g := r.Weakest
	if g.Count != 1 {
		t.Errorf("weakest count = %d, want 1", g.Count)
	}
	wantStrings(t, opStringsOf(g.Operators), []string{"op-c"}, "weakest operators")
	wantStrings(t, opStringsOf(g.IntersectionOperators), []string{"op-c"}, "weakest intersection")
	if g.ExampleA.Key != "m-a,m-c" || g.ExampleB.Key != "m-b,m-c" {
		t.Errorf("weakest example pair = %s <> %s, want m-a,m-c <> m-b,m-c",
			g.ExampleA.Key, g.ExampleB.Key)
	}
	if sum, ok := policySum(g.ExampleA, "p-weighted-3"); !ok || sum != 3 {
		t.Errorf("example A policy sum = %d ok=%v, want 3/true", sum, ok)
	}
	if g.Sensitivity == nil {
		t.Fatal("weakest guarantee must include sensitivity re-analysis")
	}
	if !g.Sensitivity.ReopensConflict || g.Sensitivity.ResultStatus != accept.StatusConflictPossible {
		t.Errorf("sensitivity = %+v, want ReopensConflict=true/status=conflict-possible", g.Sensitivity)
	}
	wantStrings(t, opStringsOf(g.Sensitivity.AddedGroup.Operators), []string{"op-c"}, "sensitivity added group")

	if len(r.AllConflicts) != 0 || r.Conflict != nil {
		t.Errorf("safe report must have no conflict witnesses, got %d", len(r.AllConflicts))
	}
	if len(r.CollusionChecks) != 1 || r.CollusionChecks[0].Conflict {
		t.Errorf("coalition-ab should not enable a covered overlap in the safe fixture: %+v", r.CollusionChecks)
	}
}

func TestUnsafeOverlapProducesTwoSignaturesAndBetrayalGroup(t *testing.T) {
	req := unsafeOverlapRequest()
	r := mustAnalyze(t, req)
	checkAllWitnesses(t, req, r)

	if r.Status != accept.StatusConflictPossible {
		t.Fatalf("status = %q, want conflict-possible; %s", r.Status, r.Decision)
	}
	if r.Conflict == nil {
		t.Fatal("conflict report must carry a top witness")
	}
	w := r.Conflict
	if w.Kind != accept.WitnessOverlapCollusion {
		t.Errorf("witness kind = %q, want %q", w.Kind, accept.WitnessOverlapCollusion)
	}
	if w.BetrayalGroup == nil || w.BetrayalGroup.ID != "coalition-ab" {
		t.Fatalf("betrayal group = %+v, want coalition-ab", w.BetrayalGroup)
	}
	wantStrings(t, opStringsOf(w.BetrayalGroup.Operators), []string{"op-a", "op-b"}, "betrayal operators")
	wantStrings(t, opStringsOf(w.IntersectionOperators), []string{"op-a", "op-b"}, "intersection operators")
	if len(w.NecessarilyHonestInIntersection) != 0 {
		t.Errorf("honest intersection must be empty for a conflict witness, got %v",
			opStringsOf(w.NecessarilyHonestInIntersection))
	}
	if w.SignatureA.Key != "m-a1,m-b,m-c" {
		t.Errorf("canonical SigA key = %q, want m-a1,m-b,m-c", w.SignatureA.Key)
	}
	if w.SignatureB.Key != "m-a1,m-b,m-d" {
		t.Errorf("canonical SigB key = %q, want m-a1,m-b,m-d", w.SignatureB.Key)
	}
	if sum, ok := policySum(w.SignatureA, "p-weighted-6"); !ok || sum != 6 ||
		!w.SignatureA.PolicySums[0].Satisfied {
		t.Errorf("SigA threshold evaluation wrong: sum=%d ok=%v sums=%+v", sum, ok, w.SignatureA.PolicySums)
	}
	if sum, ok := policySum(w.SignatureB, "p-weighted-6"); !ok || sum != 7 {
		t.Errorf("SigB weight sum = %d ok=%v, want 7", sum, ok)
	}
	if len(r.AllConflicts) != 6 {
		t.Errorf("AllConflicts count = %d, want 6 (exhaustive minimal-pair rule candidates)", len(r.AllConflicts))
	}

	// The input explicitly models one operator controlling two members; the
	// full witness list must contain a pair where op-a is crossed via
	// DIFFERENT members on the two sides (m-a1 vs m-a2).
	foundCrossMember := false
	for _, cw := range r.AllConflicts {
		am, bm, ok := crossMemberOperatorOverlap(cw, req, "op-a")
		if ok && am != bm {
			foundCrossMember = true
			t.Logf("cross-member same-operator witness: A uses %s, B uses %s; pair=%s <> %s",
				am, bm, cw.SignatureA.Key, cw.SignatureB.Key)
		}
	}
	if !foundCrossMember {
		t.Error("expected an engine witness crossing op-a through distinct members m-a1/m-a2")
	}

	// The per-collusion check must independently report the group as enabling.
	if len(r.CollusionChecks) != 1 || !r.CollusionChecks[0].Conflict || r.CollusionChecks[0].Witness == nil {
		t.Fatalf("collusion check should report coalition-ab conflict with witness: %+v", r.CollusionChecks)
	}
}

func TestDisjointOperatorGroupsConflictWithoutCollusion(t *testing.T) {
	req := accept.Request{
		Round: "test-disjoint",
		Members: []accept.Member{
			accept.NewMember("m-x", "op-x", 1, domIdentity),
			accept.NewMember("m-y", "op-y", 1, domIdentity),
		},
		Policies:   []accept.Policy{accept.NewPolicy("p1", "", 1)},
		Collusions: nil,
		ClaimA:     accept.NewClaim("a", domIdentity, ""),
		ClaimB:     accept.NewClaim("b", domIdentity, ""),
	}
	r := mustAnalyze(t, req)
	checkAllWitnesses(t, req, r)

	if r.Status != accept.StatusConflictPossible {
		t.Fatalf("status = %q, want conflict-possible (disjoint groups already double-approve)", r.Status)
	}
	w := r.Conflict
	if w.Kind != accept.WitnessDisjoint {
		t.Fatalf("kind = %q, want disjoint-operator-groups", w.Kind)
	}
	if len(w.IntersectionOperators) != 0 || w.BetrayalGroup != nil {
		t.Fatalf("disjoint witness should have empty intersection and no group, got I=%v group=%v",
			w.IntersectionOperators, w.BetrayalGroup)
	}
	if w.SignatureA.Key != "m-x" || w.SignatureB.Key != "m-y" {
		t.Errorf("canonical disjoint pair = %s <> %s, want m-x <> m-y",
			w.SignatureA.Key, w.SignatureB.Key)
	}
	if len(r.CollusionChecks) != 0 {
		t.Errorf("no collusion groups supplied, got %d checks", len(r.CollusionChecks))
	}
	if len(r.Warnings) == 0 {
		t.Error("expected the all-operators-honest model warning when collusions are empty")
	}
}

func TestSigningDomainRestrictionAndNoLegalSet(t *testing.T) {
	// Direct verification: a member outside the claim domain never counts.
	members := []accept.Member{
		accept.NewMember("m-a", "op-a", 1, "dom-a"),
		accept.NewMember("m-b", "op-b", 1, "dom-b"),
	}
	pols := []accept.Policy{accept.NewPolicy("p1", "", 1)}

	vOK, err := accept.VerifySignatureSet(members, pols, accept.NewClaim("ca", "dom-a", ""),
		[]accept.MemberID{"m-a"})
	if err != nil || !vOK.Legal {
		t.Fatalf("domain-qualified signer should be legal: err=%v ver=%+v", err, vOK)
	}
	vBad, err := accept.VerifySignatureSet(members, pols, accept.NewClaim("ca", "dom-a", ""),
		[]accept.MemberID{"m-b"})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if vBad.Legal || len(vBad.DomainViolations) != 1 || vBad.DomainViolations[0] != "m-b" {
		t.Fatalf("out-of-domain signer must be rejected: %+v", vBad)
	}
	vMixed, err := accept.VerifySignatureSet(members, pols, accept.NewClaim("ca", "dom-a", ""),
		[]accept.MemberID{"m-a", "m-b"})
	if err != nil || vMixed.Legal {
		t.Fatalf("mixed set with one out-of-domain signer must be illegal: err=%v ver=%+v", err, vMixed)
	}

	// Analyze: no member covers the claim domain -> StatusNoLegalSet.
	req := accept.Request{
		Round: "test-domain-missing",
		Members: []accept.Member{
			accept.NewMember("m-x", "op-x", 1, "some-other-domain"),
		},
		Policies:   pols,
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg-x", "op-x")},
		ClaimA:     accept.NewClaim("ca", "target-domain", ""),
		ClaimB:     accept.NewClaim("cb", "target-domain", ""),
	}
	r := mustAnalyze(t, req)
	if r.Status != accept.StatusNoLegalSet {
		t.Fatalf("status = %q, want no-legal-signature-set; decision=%s", r.Status, r.Decision)
	}
	if r.Stats.EligibleMembersA != 0 || r.Stats.EligibleMembersB != 0 {
		t.Errorf("eligible counts = %d/%d, want 0/0", r.Stats.EligibleMembersA, r.Stats.EligibleMembersB)
	}
}

func TestCrossDomainMemberSameOperatorOverlap(t *testing.T) {
	req := accept.Request{
		Round: "test-cross-domain",
		Members: []accept.Member{
			accept.NewMember("m-a", "op-a", 1, domRid),
			accept.NewMember("m-z", "op-z", 1, domRid, "other-domain"),
		},
		Policies:   []accept.Policy{accept.NewPolicy("p1", "", 1)},
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg-z", "op-z")},
		ClaimA:     accept.NewClaim("ca", domRid, ""),
		ClaimB:     accept.NewClaim("cb", domRid, ""),
	}
	r := mustAnalyze(t, req)
	checkAllWitnesses(t, req, r)
	if r.Status != accept.StatusConflictPossible {
		t.Fatalf("status = %q want conflict-possible", r.Status)
	}
	w := r.Conflict
	if w.BetrayalGroup == nil || w.BetrayalGroup.ID != "cg-z" {
		t.Fatalf("canonical witness should use cg-z for the m-z double sign: %+v", w.BetrayalGroup)
	}
	if w.SignatureA.Key != "m-z" || w.SignatureB.Key != "m-z" {
		t.Errorf("canonical pair = %s <> %s, want m-z <> m-z", w.SignatureA.Key, w.SignatureB.Key)
	}
}

func TestWeightThresholdExactBoundaryAndOverrides(t *testing.T) {
	members := []accept.Member{
		accept.NewMember("m-a", "op-a", 2, domIdentity),
		accept.NewMember("m-b", "op-b", 2, domIdentity),
	}
	claim := accept.NewClaim("c", domIdentity, "")

	vExact, err := accept.VerifySignatureSet(members, []accept.Policy{accept.NewPolicy("p", "", 4)}, claim,
		[]accept.MemberID{"m-a", "m-b"})
	if err != nil || !vExact.Legal {
		t.Fatalf("weight sum exactly threshold must be legal: err=%v ver=%+v", err, vExact)
	}
	vShort, err := accept.VerifySignatureSet(members, []accept.Policy{accept.NewPolicy("p", "", 5)}, claim,
		[]accept.MemberID{"m-a", "m-b"})
	if err != nil || vShort.Legal {
		t.Fatalf("weight sum 4 < threshold 5 must be illegal: %+v", vShort)
	}

	// Policy override map replaces Member.Weight for listed members.
	override := []accept.Policy{{
		ID:        "p-override",
		Threshold: 3,
		Weights:   map[accept.MemberID]int{"m-a": 3, "m-b": 1},
	}}
	vOv, err := accept.VerifySignatureSet(members, override, claim, []accept.MemberID{"m-a"})
	if err != nil || !vOv.Legal {
		t.Fatalf("override weight 3 meets threshold 3: err=%v ver=%+v", err, vOv)
	}
	vOv2, err := accept.VerifySignatureSet(members, override, claim, []accept.MemberID{"m-b"})
	if err != nil || vOv2.Legal {
		t.Fatalf("override weight 1 below threshold 3 must fail: %+v", vOv2)
	}

	// At threshold 5 the whole pool cannot reach the gate -> NoLegalSet.
	req := accept.Request{
		Round: "test-weight-boundary", Members: members,
		Policies:   []accept.Policy{accept.NewPolicy("p", "", 5)},
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg", "op-a", "op-b")},
		ClaimA:     claim, ClaimB: claim,
	}
	r := mustAnalyze(t, req)
	if r.Status != accept.StatusNoLegalSet {
		t.Fatalf("max weight 4 < threshold 5: status=%q want no-legal-signature-set", r.Status)
	}
}

func TestParallelPoliciesAreConjunctive(t *testing.T) {
	req := accept.Request{
		Round: "test-parallel",
		Members: []accept.Member{
			accept.NewMember("ma", "op-a", 1, domRid),
			accept.NewMember("mb", "op-b", 1, domRid),
			accept.NewMember("mc", "op-c", 1, domRid),
		},
		Policies: []accept.Policy{
			accept.NewPolicy("p-count", "", 2), // at least 2 members (unit weights)
			{
				ID:        "p-weight",
				Threshold: 4,
				Weights: map[accept.MemberID]int{
					"ma": 2, "mb": 2, "mc": 1,
				},
			},
		},
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg-ab", "op-a", "op-b")},
		ClaimA:     accept.NewClaim("ca", domRid, ""),
		ClaimB:     accept.NewClaim("cb", domRid, ""),
	}
	r := mustAnalyze(t, req)
	checkAllWitnesses(t, req, r)

	if r.Status != accept.StatusConflictPossible {
		t.Fatalf("status=%q want conflict-possible: %s", r.Status, r.Decision)
	}
	if len(r.MinimalSetsA) != 1 || r.MinimalSetsA[0].Key != "ma,mb" {
		t.Fatalf("conjunction minimal sets = %v, want only [ma,mb]", memberKeys(r.MinimalSetsA))
	}
	if r.Stats.LegalSetsA != 2 {
		t.Errorf("legal sets = %d, want 2 ({ma,mb},{ma,mb,mc})", r.Stats.LegalSetsA)
	}
	w := r.Conflict
	if w.SignatureA.Key != "ma,mb" || w.SignatureB.Key != "ma,mb" {
		t.Errorf("witness pair = %s <> %s want ma,mb", w.SignatureA.Key, w.SignatureB.Key)
	}
	if sum, ok := policySum(w.SignatureA, "p-count"); !ok || sum != 2 {
		t.Errorf("p-count sum=%d ok=%v want 2", sum, ok)
	}
	if sum, ok := policySum(w.SignatureA, "p-weight"); !ok || sum != 4 {
		t.Errorf("p-weight sum=%d ok=%v want 4", sum, ok)
	}

	// A set passing the count gate but failing the weighted gate is illegal.
	v, err := accept.VerifySignatureSet(req.Members, req.Policies, req.ClaimA,
		[]accept.MemberID{"ma", "mc"})
	if err != nil || v.Legal {
		t.Fatalf("{ma,mc} has count2 but weight3<4 and must be illegal: err=%v ver=%+v", err, v)
	}
}

func TestZeroThresholdVacuousBoundary(t *testing.T) {
	req := accept.Request{
		Round: "test-zero-threshold",
		Members: []accept.Member{
			accept.NewMember("m-a", "op-a", 1, domIdentity),
			accept.NewMember("m-b", "op-b", 1, domIdentity),
		},
		Policies:   []accept.Policy{accept.NewPolicy("p-zero", "", 0)},
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg-a", "op-a")},
		ClaimA:     accept.NewClaim("a", domIdentity, ""),
		ClaimB:     accept.NewClaim("b", domIdentity, ""),
	}
	r := mustAnalyze(t, req)
	checkAllWitnesses(t, req, r)
	if r.Status != accept.StatusConflictPossible {
		t.Fatalf("threshold 0 makes empty sets legal; status=%q want conflict-possible", r.Status)
	}
	w := r.Conflict
	if w.Kind != accept.WitnessDisjoint || len(w.SignatureA.Members) != 0 || len(w.SignatureB.Members) != 0 {
		t.Fatalf("expected empty disjoint witness, got kind=%s A=%+v B=%+v",
			w.Kind, w.SignatureA.Members, w.SignatureB.Members)
	}
}

func TestValidationErrors(t *testing.T) {
	base := safeLinchpinRequest()
	cases := []struct {
		name   string
		mutate func(*accept.Request)
		wantIs error
	}{
		{"duplicate member id", func(r *accept.Request) {
			r.Members = append(r.Members, accept.NewMember("m-a", "op-x", 1, domIdentity))
		}, accept.ErrInvalidRequest},
		{"empty claim domain", func(r *accept.Request) { r.ClaimA.Domain = "" }, accept.ErrInvalidRequest},
		{"unknown policy weight member", func(r *accept.Request) {
			r.Policies = []accept.Policy{{ID: "p", Threshold: 1, Weights: map[accept.MemberID]int{"ghost": 1}}}
		}, accept.ErrInvalidRequest},
		{"duplicate collusion id", func(r *accept.Request) {
			r.Collusions = append(r.Collusions, accept.NewCollusionGroup("coalition-ab", "op-a"))
		}, accept.ErrInvalidRequest},
		{"collusion unknown operator", func(r *accept.Request) {
			r.Collusions = []accept.CollusionGroup{accept.NewCollusionGroup("cg", "op-ghost")}
		}, accept.ErrInvalidRequest},
		{"negative threshold", func(r *accept.Request) {
			r.Policies[0].Threshold = -1
		}, accept.ErrInvalidRequest},
		{"member cap exceeded", func(r *accept.Request) { r.MaxMembers = 2 }, accept.ErrInvalidRequest},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			req := base
			tc.mutate(&req)
			_, err := accept.Analyze(req)
			if err == nil {
				t.Fatal("expected validation error, got nil")
			}
			if !errors.Is(err, tc.wantIs) {
				t.Fatalf("error %v does not wrap %v", err, tc.wantIs)
			}
		})
	}

	// Single-set verification rejects unknown/duplicate signers.
	members := base.Members
	if _, err := accept.VerifySignatureSet(members, base.Policies, base.ClaimA,
		[]accept.MemberID{"nope"}); !errors.Is(err, accept.ErrInvalidRequest) {
		t.Fatalf("unknown signer error = %v, want ErrInvalidRequest", err)
	}
	if _, err := accept.VerifySignatureSet(members, base.Policies, base.ClaimA,
		[]accept.MemberID{"m-a", "m-a"}); !errors.Is(err, accept.ErrInvalidRequest) {
		t.Fatalf("duplicate signer error = %v, want ErrInvalidRequest", err)
	}
}

func TestWitnessReviewRejectsTamperedWitness(t *testing.T) {
	req := unsafeOverlapRequest()
	r := mustAnalyze(t, req)
	tampered := *r.Conflict
	tampered.IntersectionOperators = []accept.OperatorID{"op-c"} // op-c is honest and not in the group
	if err := accept.CheckConflictWitness(req, tampered); err == nil {
		t.Fatal("tampered witness with honest intersection must fail review")
	}

	tamperedGroup := *r.Conflict
	tamperedGroup.BetrayalGroup = &accept.CollusionGroup{ID: "coalition-ab", Operators: []accept.OperatorID{"op-c"}}
	if err := accept.CheckConflictWitness(req, tamperedGroup); err == nil {
		t.Fatal("witness naming an altered/non-covering betrayal group must fail review")
	}
}

func TestAnalysisIsDeterministic(t *testing.T) {
	req := unsafeOverlapRequest()
	r1 := mustAnalyze(t, req)
	r2 := mustAnalyze(t, req)
	if !reflect.DeepEqual(r1, r2) {
		t.Fatal("two Analyze calls on the same request produced different reports")
	}

	safe := safeLinchpinRequest()
	s1 := mustAnalyze(t, safe)
	s2 := mustAnalyze(t, safe)
	if !reflect.DeepEqual(s1, s2) {
		t.Fatal("safe analysis is not deterministic across calls")
	}
}

func memberKeys(sets []accept.SignatureSet) []string {
	out := make([]string, len(sets))
	for i, s := range sets {
		out[i] = s.Key
	}
	return out
}
