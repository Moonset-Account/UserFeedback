package accept_test

import (
	"testing"

	"issuanceaccept/accept"
)

const (
	domIdentity = "temporary-identity"
	domRid      = "rid"
)

// safeLinchpinRequest is the canonical SAFE fixture:
// weights op-c=2 (honest linchpin), op-a=op-b=1; threshold 3; the only
// permitted betrayal group is {op-a, op-b}, so op-c is necessarily honest and
// every minimal pair must cross op-c.
func safeLinchpinRequest() accept.Request {
	return accept.Request{
		Round: "test-safe-linchpin",
		Members: []accept.Member{
			accept.NewMember("m-c", "op-c", 2, domIdentity),
			accept.NewMember("m-a", "op-a", 1, domIdentity),
			accept.NewMember("m-b", "op-b", 1, domIdentity),
		},
		Policies: []accept.Policy{
			accept.NewPolicy("p-weighted-3", "v1", 3),
		},
		Collusions: []accept.CollusionGroup{
			accept.NewCollusionGroup("coalition-ab", "op-a", "op-b"),
		},
		ClaimA: accept.NewClaim("claim-alpha", domIdentity, "互斥身份声明 Alpha"),
		ClaimB: accept.NewClaim("claim-beta", domIdentity, "互斥身份声明 Beta"),
	}
}

// unsafeOverlapRequest is the canonical CONFLICT fixture:
// threshold 6 with weights m-a1=2,m-a2=1 (same operator op-a controls two
// members), m-b=2(op-b), m-c=2(op-c), m-d=3(op-d); permitted betrayal group
// {op-a,op-b} exactly covers the canonical witness intersection.
func unsafeOverlapRequest() accept.Request {
	return accept.Request{
		Round: "test-unsafe-overlap",
		Members: []accept.Member{
			accept.NewMember("m-a1", "op-a", 2, domRid),
			accept.NewMember("m-a2", "op-a", 1, domRid),
			accept.NewMember("m-b", "op-b", 2, domRid),
			accept.NewMember("m-c", "op-c", 2, domRid),
			accept.NewMember("m-d", "op-d", 3, domRid),
		},
		Policies: []accept.Policy{
			accept.NewPolicy("p-weighted-6", "v1", 6),
		},
		Collusions: []accept.CollusionGroup{
			accept.NewCollusionGroup("coalition-ab", "op-a", "op-b"),
		},
		ClaimA: accept.NewClaim("claim-red", domRid, "互斥身份声明 Red"),
		ClaimB: accept.NewClaim("claim-blue", domRid, "互斥身份声明 Blue"),
	}
}

// rotationOpenedRequest: old generation is the safe linchpin policy (threshold
// 3); new generation lowers the threshold to 2 so {op-a,op-b} can self-sign.
func rotationOpenedRequest() accept.RotationRequest {
	members := []accept.Member{
		accept.NewMember("m-c", "op-c", 2, domIdentity),
		accept.NewMember("m-a", "op-a", 1, domIdentity),
		accept.NewMember("m-b", "op-b", 1, domIdentity),
	}
	return accept.RotationRequest{
		Round:      "test-rotation-opened",
		Members:    members,
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("coalition-ab", "op-a", "op-b")},
		ClaimA:     accept.NewClaim("claim-alpha", domIdentity, "互斥身份声明 Alpha"),
		ClaimB:     accept.NewClaim("claim-beta", domIdentity, "互斥身份声明 Beta"),
		OldPolicies: []accept.Policy{
			accept.NewPolicy("p-threshold-3", "v1", 3),
		},
		NewPolicies: []accept.Policy{
			accept.NewPolicy("p-threshold-2", "v2", 2),
		},
	}
}

func mustAnalyze(t *testing.T, req accept.Request) *accept.Report {
	t.Helper()
	r, err := accept.Analyze(req)
	if err != nil {
		t.Fatalf("accept.Analyze(%s) returned error: %v", req.Round, err)
	}
	return r
}

// checkAllWitnesses runs the independent reviewer on every witness the report
// exposes (top, full list, per-collusion checks).
func checkAllWitnesses(t *testing.T, req accept.Request, r *accept.Report) {
	t.Helper()
	if r.Conflict != nil {
		if err := accept.CheckConflictWitness(req, *r.Conflict); err != nil {
			t.Fatalf("top conflict witness failed independent review: %v", err)
		}
	}
	for i := range r.AllConflicts {
		if err := accept.CheckConflictWitness(req, r.AllConflicts[i]); err != nil {
			t.Fatalf("AllConflicts[%d] (%s <> %s) failed review: %v",
				i, r.AllConflicts[i].SignatureA.Key, r.AllConflicts[i].SignatureB.Key, err)
		}
	}
	for _, cc := range r.CollusionChecks {
		if cc.Witness != nil {
			if err := accept.CheckConflictWitness(req, *cc.Witness); err != nil {
				t.Fatalf("collusion check %q witness failed review: %v", cc.Group.ID, err)
			}
		}
	}
}

func mustCrossCheck(t *testing.T, req accept.RotationRequest) *accept.RotationReport {
	t.Helper()
	rr, err := accept.CrossCheckRotation(req)
	if err != nil {
		t.Fatalf("CrossCheckRotation(%s) returned error: %v", req.Round, err)
	}
	return rr
}

func policySum(s accept.SignatureSet, id accept.PolicyID) (int, bool) {
	for _, ps := range s.PolicySums {
		if ps.PolicyID == id {
			return ps.WeightSum, ps.Satisfied
		}
	}
	return 0, false
}

func wantStrings(t *testing.T, got []string, want []string, label string) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("%s: got %v, want %v", label, got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("%s[%d]: got %q, want %q (full got=%v want=%v)", label, i, got[i], want[i], got, want)
		}
	}
}

func opStringsOf(ops []accept.OperatorID) []string {
	out := make([]string, len(ops))
	for i, o := range ops {
		out[i] = string(o)
	}
	return out
}

func memberOperatorMap(req accept.Request) map[accept.MemberID]accept.OperatorID {
	m := map[accept.MemberID]accept.OperatorID{}
	for _, mem := range req.Members {
		m[mem.ID] = mem.Operator
	}
	return m
}

// crossMemberOperatorOverlap reports whether operator op appears in both
// witness groups via two DIFFERENT member IDs (the same-operator-multiple-
// members case the task calls out).
func crossMemberOperatorOverlap(w accept.ConflictWitness, req accept.Request, op accept.OperatorID) (aMember, bMember accept.MemberID, ok bool) {
	opByMember := memberOperatorMap(req)
	var aOpMembers, bOpMembers []accept.MemberID
	for _, id := range w.SignatureA.Members {
		if opByMember[id] == op {
			aOpMembers = append(aOpMembers, id)
		}
	}
	for _, id := range w.SignatureB.Members {
		if opByMember[id] == op {
			bOpMembers = append(bOpMembers, id)
		}
	}
	if len(aOpMembers) == 0 || len(bOpMembers) == 0 {
		return "", "", false
	}
	for _, am := range aOpMembers {
		for _, bm := range bOpMembers {
			if am != bm {
				return am, bm, true
			}
		}
	}
	return aOpMembers[0], bOpMembers[0], false
}
