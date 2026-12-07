package accept_test

import (
	"strings"
	"testing"

	"issuanceaccept/accept"
)

func rotationSubRequest(rr accept.RotationRequest, which string) accept.Request {
	req := accept.Request{
		Round:      rr.Round,
		Members:    rr.Members,
		Collusions: rr.Collusions,
		ClaimA:     rr.ClaimA,
		ClaimB:     rr.ClaimB,
		MaxMembers: rr.MaxMembers,
	}
	if which == "old" {
		req.Policies = rr.OldPolicies
	} else {
		req.Policies = rr.NewPolicies
	}
	return req
}

func TestRotationOpenedByNewPolicyCrossCheck(t *testing.T) {
	rrReq := rotationOpenedRequest()
	rr := mustCrossCheck(t, rrReq)

	if rr.Old.Status != accept.StatusSafe {
		t.Errorf("old status = %q, want safe", rr.Old.Status)
	}
	if rr.New.Status != accept.StatusConflictPossible {
		t.Errorf("new status = %q, want conflict-possible", rr.New.Status)
	}
	if rr.Combined.Status != accept.StatusSafe {
		t.Errorf("combined overlap-window status = %q, want safe", rr.Combined.Status)
	}
	if rr.StatusConsistent {
		t.Error("StatusConsistent must be false when old safe / new conflict")
	}
	if rr.ConflictVerdictConsistent {
		t.Error("ConflictVerdictConsistent must be false")
	}
	if rr.GuaranteeComparison.NewAvailable {
		t.Error("new conflict report has no weakest guarantee")
	}
	wantStrings(t, opStringsOf(rr.GuaranteeComparison.OldOperators), []string{"op-c"}, "old guarantee")
	if rr.GuaranteeComparison.Equal {
		t.Error("guarantee comparison must not be equal when new has no guarantee")
	}

	joined := strings.Join(rr.Findings, "\n")
	for _, want := range []string{"[轮换风险]", "最弱交集保证 [op-c]", "新策略的首选冲突见证在旧策略下不合法", "[过渡窗口]"} {
		if !strings.Contains(joined, want) {
			t.Errorf("rotation findings missing %q\nfindings:\n%s", want, joined)
		}
	}

	// Exactly one portability item: the new conflict witness checked under old.
	if len(rr.Portability) != 1 {
		t.Fatalf("portability items = %d, want 1: %+v", len(rr.Portability), rr.Portability)
	}
	p := rr.Portability[0]
	if p.Source != "new" || p.LegalUnderOther {
		t.Errorf("portability = %+v, want source=new LegalUnderOther=false", p)
	}
	if p.SignatureAKey != "m-a,m-b" || p.SignatureBKey != "m-a,m-b" {
		t.Errorf("portability witness keys = %s <> %s", p.SignatureAKey, p.SignatureBKey)
	}

	// Every exposed witness must survive independent review against its own
	// generation's request.
	checkAllWitnesses(t, rotationSubRequest(rrReq, "new"), rr.New)
	checkAllWitnesses(t, rotationSubRequest(rrReq, "old"), rr.Old)
	checkAllWitnesses(t, accept.Request{
		Round: rrReq.Round, Members: rrReq.Members, Collusions: rrReq.Collusions,
		ClaimA: rrReq.ClaimA, ClaimB: rrReq.ClaimB,
		Policies: append(append([]accept.Policy{}, rrReq.OldPolicies...), rrReq.NewPolicies...),
	}, rr.Combined)

	// The combined window keeps the linchpin guarantee.
	if rr.Combined.Weakest == nil || len(rr.Combined.Weakest.Operators) != 1 ||
		rr.Combined.Weakest.Operators[0] != "op-c" {
		t.Errorf("combined weakest = %+v, want [op-c]", rr.Combined.Weakest)
	}
}

func TestRotationClosedByNewPolicy(t *testing.T) {
	req := rotationOpenedRequest()
	// Reverse generations: old is the weak threshold-2 policy, new restores 3.
	req.OldPolicies = []accept.Policy{accept.NewPolicy("p-threshold-2", "v1", 2)}
	req.NewPolicies = []accept.Policy{accept.NewPolicy("p-threshold-3", "v2", 3)}
	rr := mustCrossCheck(t, req)

	if rr.Old.Status != accept.StatusConflictPossible || rr.New.Status != accept.StatusSafe {
		t.Fatalf("statuses old=%s new=%s, want conflict-possible/safe", rr.Old.Status, rr.New.Status)
	}
	if rr.Combined.Status != accept.StatusSafe {
		t.Errorf("combined status = %s want safe", rr.Combined.Status)
	}
	joined := strings.Join(rr.Findings, "\n")
	if !strings.Contains(joined, "[轮换收敛]") ||
		!strings.Contains(joined, "旧策略的首选冲突见证在新策略下不再合法") {
		t.Errorf("expected convergence findings, got:\n%s", joined)
	}
	if len(rr.Portability) != 1 || rr.Portability[0].Source != "old" || rr.Portability[0].LegalUnderOther {
		t.Errorf("expected old witness non-portable to new, got %+v", rr.Portability)
	}
	checkAllWitnesses(t, rotationSubRequest(req, "old"), rr.Old)
}

func TestRotationConsistentSafeGuaranteeUnchanged(t *testing.T) {
	members := []accept.Member{
		accept.NewMember("m-c", "op-c", 2, domIdentity),
		accept.NewMember("m-a", "op-a", 2, domIdentity),
		accept.NewMember("m-b", "op-b", 1, domIdentity),
	}
	req := accept.RotationRequest{
		Round:      "test-rotation-consistent",
		Members:    members,
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("coalition-ab", "op-a", "op-b")},
		ClaimA:     accept.NewClaim("a", domIdentity, ""),
		ClaimB:     accept.NewClaim("b", domIdentity, ""),
		OldPolicies: []accept.Policy{
			accept.NewPolicy("p-old", "v1", 4), // minimal {m-c,m-a}
		},
		NewPolicies: []accept.Policy{
			accept.NewPolicy("p-new", "v2", 5), // only {m-c,m-a,m-b} reaches 5
		},
	}
	rr := mustCrossCheck(t, req)

	if rr.Old.Status != accept.StatusSafe || rr.New.Status != accept.StatusSafe ||
		rr.Combined.Status != accept.StatusSafe {
		t.Fatalf("all generations should be safe: old=%s new=%s combined=%s",
			rr.Old.Status, rr.New.Status, rr.Combined.Status)
	}
	if !rr.StatusConsistent || !rr.ConflictVerdictConsistent || !rr.GuaranteeComparison.Equal {
		t.Errorf("expected consistent verdicts and equal [op-c] guarantee: %+v", rr.GuaranteeComparison)
	}
	wantStrings(t, opStringsOf(rr.GuaranteeComparison.OldOperators), []string{"op-c"}, "old guarantee")
	wantStrings(t, opStringsOf(rr.GuaranteeComparison.NewOperators), []string{"op-c"}, "new guarantee")
	if len(rr.Portability) != 0 {
		t.Errorf("no conflict witnesses -> no portability items, got %+v", rr.Portability)
	}
	joined := strings.Join(rr.Findings, "\n")
	if !strings.Contains(joined, "[轮换一致]") {
		t.Errorf("expected consistency finding, got:\n%s", joined)
	}
}

func TestRotationInvalidClaimsReturnError(t *testing.T) {
	req := rotationOpenedRequest()
	req.ClaimA.Domain = ""
	if _, err := accept.CrossCheckRotation(req); err == nil {
		t.Fatal("expected error for empty claim domain in rotation request")
	}
}
