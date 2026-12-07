package accept_test

import (
	"fmt"
	"sort"
	"testing"

	"issuanceaccept/accept"
)

// bruteReport is an independent oracle computed directly from the public
// VerifySignatureSet primitive and an explicit all-subset pair scan. It does
// not share the engine's minimal-set reduction or bit-mask pairing logic.
type bruteReport struct {
	status      accept.Status
	minHonestG  int
	weakestG    []accept.OperatorID
	conflictAny bool
}

func bruteForce(t *testing.T, req accept.Request) bruteReport {
	t.Helper()
	n := len(req.Members)
	if n > 10 {
		t.Skip("brute oracle only for n<=10")
	}
	members := append([]accept.Member(nil), req.Members...)
	sort.Slice(members, func(i, j int) bool { return members[i].ID < members[j].ID })

	unionBad := map[accept.OperatorID]bool{}
	for _, g := range req.Collusions {
		for _, op := range g.Operators {
			unionBad[op] = true
		}
	}
	honest := map[accept.OperatorID]bool{}
	for _, m := range members {
		if !unionBad[m.Operator] {
			honest[m.Operator] = true
		}
	}

	legalFor := func(claim accept.Claim) [][]accept.MemberID {
		var sets [][]accept.MemberID
		for mask := uint64(0); mask < uint64(1)<<uint(n); mask++ {
			var ids []accept.MemberID
			var ops []accept.OperatorID
			opSeen := map[accept.OperatorID]bool{}
			for i, m := range members {
				if mask&(uint64(1)<<uint(i)) != 0 {
					ids = append(ids, m.ID)
					if !opSeen[m.Operator] {
						opSeen[m.Operator] = true
						ops = append(ops, m.Operator)
					}
				}
			}
			v, err := accept.VerifySignatureSet(req.Members, req.Policies, claim, ids)
			if err != nil {
				t.Fatalf("oracle VerifySignatureSet error: %v", err)
			}
			if v.Legal {
				sets = append(sets, ids)
			}
		}
		return sets
	}

	la := legalFor(req.ClaimA)
	lb := legalFor(req.ClaimB)
	if len(la) == 0 || len(lb) == 0 {
		return bruteReport{status: accept.StatusNoLegalSet}
	}

	opSet := func(ids []accept.MemberID) map[accept.OperatorID]bool {
		byID := map[accept.MemberID]accept.OperatorID{}
		for _, m := range req.Members {
			byID[m.ID] = m.Operator
		}
		out := map[accept.OperatorID]bool{}
		for _, id := range ids {
			out[byID[id]] = true
		}
		return out
	}

	br := bruteReport{status: accept.StatusSafe, minHonestG: 1 << 30}
	lexBest := ""
	for _, a := range la {
		oa := opSet(a)
		for _, b := range lb {
			ob := opSet(b)
			var g []accept.OperatorID
			for op := range oa {
				if ob[op] && honest[op] {
					g = append(g, op)
				}
			}
			sort.Slice(g, func(i, j int) bool { return g[i] < g[j] })
			if len(g) == 0 {
				br.conflictAny = true
				br.status = accept.StatusConflictPossible
			}
			if len(g) < br.minHonestG || (len(g) == br.minHonestG && joinOps(g) < lexBest) {
				br.minHonestG = len(g)
				br.weakestG = append([]accept.OperatorID(nil), g...)
				lexBest = joinOps(g)
			}
		}
	}
	return br
}

func joinOps(ops []accept.OperatorID) string {
	out := make([]string, len(ops))
	for i, o := range ops {
		out[i] = string(o)
	}
	return fmt.Sprint(out)
}

// gridRequests is a deterministic small matrix covering thresholds and
// collusion coverage shapes (none / partial / all).
func gridRequests() []accept.Request {
	var reqs []accept.Request
	for n := 2; n <= 5; n++ {
		members := make([]accept.Member, 0, n)
		for i := 0; i < n; i++ {
			members = append(members, accept.NewMember(
				fmt.Sprintf("m%02d", i), fmt.Sprintf("op%02d", i), 1, "d"))
		}
		for th := 1; th <= n; th++ {
			for cshape := 0; cshape < 3; cshape++ {
				var groups []accept.CollusionGroup
				switch cshape {
				case 1: // first two operators collude
					if n >= 2 {
						groups = append(groups, accept.NewCollusionGroup("cg-first2", "op00", "op01"))
					}
				case 2: // all operators collude as one whole group
					ops := make([]string, n)
					for i := range ops {
						ops[i] = fmt.Sprintf("op%02d", i)
					}
					groups = append(groups, accept.NewCollusionGroup("cg-all", ops...))
				}
				reqs = append(reqs, accept.Request{
					Round:      fmt.Sprintf("grid-n%d-t%d-c%d", n, th, cshape),
					Members:    members,
					Policies:   []accept.Policy{accept.NewPolicy("p", "", th)},
					Collusions: groups,
					ClaimA:     accept.NewClaim("a", "d", ""),
					ClaimB:     accept.NewClaim("b", "d", ""),
				})
			}
		}
	}
	return reqs
}

func TestAgainstIndependentBruteForceOracle(t *testing.T) {
	requests := []accept.Request{
		safeLinchpinRequest(),
		unsafeOverlapRequest(),
		rotationSubRequest(rotationOpenedRequest(), "old"),
		parallelFixtureRequest(),
		zeroThresholdRequest(),
		domainMissingRequest(),
	}
	requests = append(requests, gridRequests()...)

	for _, req := range requests {
		req := req
		t.Run(req.Round, func(t *testing.T) {
			got := mustAnalyze(t, req)
			checkAllWitnesses(t, req, got)
			want := bruteForce(t, req)

			if got.Status != want.status {
				t.Fatalf("status mismatch: engine=%s oracle=%s (oracle conflict=%v) decision=%s",
					got.Status, want.status, want.conflictAny, got.Decision)
			}
			if want.status == accept.StatusSafe {
				if got.Weakest == nil {
					t.Fatal("safe engine report missing Weakest")
				}
				if got.Weakest.Count != want.minHonestG {
					t.Errorf("weakest count engine=%d oracle=%d", got.Weakest.Count, want.minHonestG)
				}
				if !equalOpSets(got.Weakest.Operators, want.weakestG) {
					t.Errorf("weakest operators engine=%v oracle=%v",
						opStringsOf(got.Weakest.Operators), opStringsOf(want.weakestG))
				}
				assertMinimalPairsRespectHonestRule(t, req, got)
			}
			if want.status == accept.StatusConflictPossible && got.Conflict == nil {
				t.Fatal("oracle says conflict but engine produced no witness")
			}
		})
	}
}

// assertMinimalPairsRespectHonestRule recomputes the safety property directly
// from the engine's exposed minimal sets and the request's honest set.
func assertMinimalPairsRespectHonestRule(t *testing.T, req accept.Request, r *accept.Report) {
	t.Helper()
	bad := 0
	for _, a := range r.MinimalSetsA {
		aOps := map[accept.OperatorID]bool{}
		for _, o := range a.OperatorIDs {
			aOps[o] = true
		}
		for _, b := range r.MinimalSetsB {
			honestHit := false
			for _, o := range b.OperatorIDs {
				if aOps[o] && isNecessarilyHonest(req, o) {
					honestHit = true
					break
				}
			}
			if !honestHit {
				bad++
			}
		}
	}
	if bad != 0 {
		t.Errorf("found %d minimal pairs without an honest intersection although status=%s", bad, r.Status)
	}
}

func isNecessarilyHonest(req accept.Request, op accept.OperatorID) bool {
	for _, g := range req.Collusions {
		for _, o := range g.Operators {
			if o == op {
				return false
			}
		}
	}
	return true
}

func equalOpSets(a, b []accept.OperatorID) bool {
	if len(a) != len(b) {
		return false
	}
	ma := map[accept.OperatorID]int{}
	for _, o := range a {
		ma[o]++
	}
	for _, o := range b {
		ma[o]--
		if ma[o] < 0 {
			return false
		}
	}
	return true
}

// TestScaleTwelveExhaustivePairScan exercises the small-scale exhaustive path
// at 12 distinct operators with 7-of-12 unit thresholds: 792 minimal sets per
// claim and 627,264 evaluated pairs.
func TestScaleTwelveExhaustivePairScan(t *testing.T) {
	n := 12
	members := make([]accept.Member, 0, n)
	for i := 0; i < n; i++ {
		members = append(members, accept.NewMember(
			fmt.Sprintf("m%02d", i), fmt.Sprintf("op%02d", i), 1, "d"))
	}
	req := accept.Request{
		Round:      "scale-12-threshold-7",
		Members:    members,
		Policies:   []accept.Policy{accept.NewPolicy("p", "", 7)},
		Collusions: nil,
		ClaimA:     accept.NewClaim("a", "d", ""),
		ClaimB:     accept.NewClaim("b", "d", ""),
	}
	r := mustAnalyze(t, req)
	checkAllWitnesses(t, req, r)

	if r.Stats.MinimalSetsA != 792 || r.Stats.MinimalSetsB != 792 {
		t.Fatalf("minimal sets = %d/%d, want 792/792 (C(12,7))", r.Stats.MinimalSetsA, r.Stats.MinimalSetsB)
	}
	if r.Stats.PairsEvaluated != 792*792 {
		t.Fatalf("pairs = %d, want %d", r.Stats.PairsEvaluated, 792*792)
	}
	if r.Status != accept.StatusSafe {
		t.Fatalf("7-of-12 families always intersect in >=2 operators; status=%q", r.Status)
	}
	if r.Weakest == nil || r.Weakest.Count != 2 {
		t.Fatalf("weakest = %+v, want count 2", r.Weakest)
	}
	if r.Weakest.Sensitivity == nil || !r.Weakest.Sensitivity.ReopensConflict {
		t.Errorf("sensitivity should reopen conflict for the 2-operator guarantee")
	}

	// Independent recomputation of the minimum operator intersection over the
	// exposed minimal sets.
	minInter := n + 1
	for _, a := range r.MinimalSetsA {
		as := map[accept.OperatorID]bool{}
		for _, o := range a.OperatorIDs {
			as[o] = true
		}
		for _, b := range r.MinimalSetsB {
			c := 0
			for _, o := range b.OperatorIDs {
				if as[o] {
					c++
				}
			}
			if c < minInter {
				minInter = c
			}
		}
	}
	if minInter != 2 {
		t.Errorf("independent min intersection = %d, want 2", minInter)
	}
}

// helper requests reused by the oracle matrix
func parallelFixtureRequest() accept.Request {
	return accept.Request{
		Round: "oracle-parallel",
		Members: []accept.Member{
			accept.NewMember("ma", "op-a", 1, domRid),
			accept.NewMember("mb", "op-b", 1, domRid),
			accept.NewMember("mc", "op-c", 1, domRid),
		},
		Policies: []accept.Policy{
			accept.NewPolicy("p-count", "", 2),
			{ID: "p-weight", Threshold: 4, Weights: map[accept.MemberID]int{"ma": 2, "mb": 2, "mc": 1}},
		},
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg-ab", "op-a", "op-b")},
		ClaimA:     accept.NewClaim("ca", domRid, ""),
		ClaimB:     accept.NewClaim("cb", domRid, ""),
	}
}

func zeroThresholdRequest() accept.Request {
	return accept.Request{
		Round:      "oracle-zero",
		Members:    []accept.Member{accept.NewMember("m-a", "op-a", 1, domIdentity), accept.NewMember("m-b", "op-b", 1, domIdentity)},
		Policies:   []accept.Policy{accept.NewPolicy("p-zero", "", 0)},
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg-a", "op-a")},
		ClaimA:     accept.NewClaim("a", domIdentity, ""),
		ClaimB:     accept.NewClaim("b", domIdentity, ""),
	}
}

func domainMissingRequest() accept.Request {
	return accept.Request{
		Round:      "oracle-domain-missing",
		Members:    []accept.Member{accept.NewMember("m-x", "op-x", 1, "other")},
		Policies:   []accept.Policy{accept.NewPolicy("p", "", 1)},
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("cg-x", "op-x")},
		ClaimA:     accept.NewClaim("ca", "target", ""),
		ClaimB:     accept.NewClaim("cb", "target", ""),
	}
}
