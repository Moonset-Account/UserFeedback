package accept

import (
	"fmt"
	"sort"
)

// CheckConflictWitness independently re-validates a reported conflict witness
// against the original request using the public verification primitive and
// set-level invariant checks. It returns nil when the witness is sound:
//
//   - both signature sets are legal for their claims under every parallel
//     policy and the signing-domain rules;
//   - the reported operator/member intersections match recomputation;
//   - the intersection contains no necessarily-honest operator under the
//     request's collusion model;
//   - when a betrayal group is named, it exists in the request and covers the
//     whole operator intersection.
//
// This is the "review the evidence" entry point used by the library's own
// tests and available to external acceptance tooling.
func CheckConflictWitness(req Request, w ConflictWitness) error {
	if err := validateClaims(req.ClaimA, req.ClaimB); err != nil {
		return err
	}
	idx, err := buildIndex(req.Members, req.Collusions, 0)
	if err != nil {
		return err
	}
	if err := validatePolicies(req.Policies, idx); err != nil {
		return err
	}

	// 1. Re-verify both concrete signature sets.
	va, err := VerifySignatureSet(req.Members, req.Policies, w.ClaimA, w.SignatureA.Members)
	if err != nil {
		return fmt.Errorf("witness signature A verification error: %w", err)
	}
	if !va.Legal {
		return fmt.Errorf("witness signature A is not legal for claim %q: %v", w.ClaimA.ID, va.Reasons)
	}
	vb, err := VerifySignatureSet(req.Members, req.Policies, w.ClaimB, w.SignatureB.Members)
	if err != nil {
		return fmt.Errorf("witness signature B verification error: %w", err)
	}
	if !vb.Legal {
		return fmt.Errorf("witness signature B is not legal for claim %q: %v", w.ClaimB.ID, vb.Reasons)
	}

	// Claims embedded in the witness must match the request pair.
	if w.ClaimA.Domain != req.ClaimA.Domain || w.ClaimA.ID != req.ClaimA.ID {
		return fmt.Errorf("witness ClaimA %+v does not match request ClaimA %+v", w.ClaimA, req.ClaimA)
	}
	if w.ClaimB.Domain != req.ClaimB.Domain || w.ClaimB.ID != req.ClaimB.ID {
		return fmt.Errorf("witness ClaimB %+v does not match request ClaimB %+v", w.ClaimB, req.ClaimB)
	}

	// 2. Recompute operator intersection from the actual member lists.
	opByMember := map[MemberID]OperatorID{}
	for _, m := range req.Members {
		opByMember[m.ID] = m.Operator
	}
	opsA := operatorSetOfMembers(opByMember, w.SignatureA.Members)
	opsB := operatorSetOfMembers(opByMember, w.SignatureB.Members)
	wantInter := intersectSorted(opsA, opsB)
	if !equalStringIDs(w.IntersectionOperators, wantInter) {
		return fmt.Errorf("operator intersection mismatch: reported %v, recomputed %v",
			w.IntersectionOperators, wantInter)
	}

	// Stored per-set operator lists must agree with recomputation too.
	if !equalStringIDs(w.SignatureA.OperatorIDs, opsA) {
		return fmt.Errorf("signature A operator list mismatch: reported %v, recomputed %v",
			w.SignatureA.OperatorIDs, opsA)
	}
	if !equalStringIDs(w.SignatureB.OperatorIDs, opsB) {
		return fmt.Errorf("signature B operator list mismatch: reported %v, recomputed %v",
			w.SignatureB.OperatorIDs, opsB)
	}

	// 3. The intersection must contain no necessarily-honest operator.
	for _, op := range w.IntersectionOperators {
		if idx.honestMask&(uint64(1)<<idx.opPos[op]) != 0 {
			return fmt.Errorf("intersection contains necessarily-honest operator %q; witness cannot be a conflict", op)
		}
	}
	wantHonest := intersectOperatorWithHonest(idx, w.IntersectionOperators)
	if !equalStringIDs(w.NecessarilyHonestInIntersection, wantHonest) {
		return fmt.Errorf("honest intersection mismatch: reported %v, recomputed %v",
			w.NecessarilyHonestInIntersection, wantHonest)
	}

	// 4. Betrayal group cover invariants.
	switch w.Kind {
	case WitnessDisjoint:
		if len(w.IntersectionOperators) != 0 {
			return fmt.Errorf("kind %q requires empty operator intersection", WitnessDisjoint)
		}
		if w.BetrayalGroup != nil {
			return fmt.Errorf("disjoint witness must not name a betrayal group")
		}
	case WitnessOverlapCollusion:
		if w.BetrayalGroup == nil {
			return fmt.Errorf("kind %q requires a named betrayal group", WitnessOverlapCollusion)
		}
		g, ok := findGroup(req.Collusions, w.BetrayalGroup.ID)
		if !ok {
			return fmt.Errorf("betrayal group %q is not part of the request input", w.BetrayalGroup.ID)
		}
		if !equalStringIDs(w.BetrayalGroup.Operators, g.Operators) {
			return fmt.Errorf("betrayal group %q operators altered: reported %v, input %v",
				g.ID, w.BetrayalGroup.Operators, g.Operators)
		}
		for _, op := range w.IntersectionOperators {
			if !containsOperator(g.Operators, op) {
				return fmt.Errorf("betrayal group %q does not cover intersection operator %q", g.ID, op)
			}
		}
		// CoveringGroupIDs must be exactly the input groups covering I.
		var wantCovering []CollusionID
		for _, cg := range req.Collusions {
			covers := true
			for _, op := range w.IntersectionOperators {
				if !containsOperator(cg.Operators, op) {
					covers = false
					break
				}
			}
			if covers && len(w.IntersectionOperators) > 0 {
				wantCovering = append(wantCovering, cg.ID)
			}
		}
		sort.Slice(wantCovering, func(i, j int) bool { return wantCovering[i] < wantCovering[j] })
		if !equalCollusionIDs(w.CoveringGroupIDs, wantCovering) {
			return fmt.Errorf("covering group ids mismatch: reported %v, expected %v",
				w.CoveringGroupIDs, wantCovering)
		}
	case WitnessSplitCollusion:
		if w.BetrayalGroup != nil {
			return fmt.Errorf("split-collusion witness must not claim a single covering group")
		}
	default:
		return fmt.Errorf("unknown witness kind %q", w.Kind)
	}
	return nil
}

func operatorSetOfMembers(opByMember map[MemberID]OperatorID, ids []MemberID) []OperatorID {
	seen := map[OperatorID]struct{}{}
	for _, id := range ids {
		if op, ok := opByMember[id]; ok {
			seen[op] = struct{}{}
		}
	}
	out := make([]OperatorID, 0, len(seen))
	for op := range seen {
		out = append(out, op)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

func intersectSorted(a, b []OperatorID) []OperatorID {
	set := map[OperatorID]struct{}{}
	for _, x := range b {
		set[x] = struct{}{}
	}
	var out []OperatorID
	for _, x := range a {
		if _, ok := set[x]; ok {
			out = append(out, x)
		}
	}
	return out // a is already sorted
}

func intersectOperatorWithHonest(idx *modelIndex, ops []OperatorID) []OperatorID {
	var out []OperatorID
	for _, op := range ops {
		if idx.honestMask&(uint64(1)<<idx.opPos[op]) != 0 {
			out = append(out, op)
		}
	}
	return out
}

func findGroup(groups []CollusionGroup, id CollusionID) (CollusionGroup, bool) {
	for _, g := range groups {
		if g.ID == id {
			return g, true
		}
	}
	return CollusionGroup{}, false
}

func containsOperator(ops []OperatorID, want OperatorID) bool {
	for _, o := range ops {
		if o == want {
			return true
		}
	}
	return false
}

func equalStringIDs(a, b []OperatorID) bool {
	if len(a) != len(b) {
		return false
	}
	aa := append([]OperatorID(nil), a...)
	bb := append([]OperatorID(nil), b...)
	sort.Slice(aa, func(i, j int) bool { return aa[i] < aa[j] })
	sort.Slice(bb, func(i, j int) bool { return bb[i] < bb[j] })
	for i := range aa {
		if aa[i] != bb[i] {
			return false
		}
	}
	return true
}

func equalCollusionIDs(a, b []CollusionID) bool {
	if len(a) != len(b) {
		return false
	}
	aa := append([]CollusionID(nil), a...)
	bb := append([]CollusionID(nil), b...)
	sort.Slice(aa, func(i, j int) bool { return aa[i] < aa[j] })
	sort.Slice(bb, func(i, j int) bool { return bb[i] < bb[j] })
	for i := range aa {
		if aa[i] != bb[i] {
			return false
		}
	}
	return true
}
