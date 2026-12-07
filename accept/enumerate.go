package accept

import (
	"math/bits"
	"sort"
)

// policyWeightSum computes the resolved weight sum of selected members under
// one policy. selected indexes into eligible (which is sorted by MemberID).
func policyWeightSum(p Policy, eligible []Member, localMask uint64) int {
	sum := 0
	for j, m := range eligible {
		if localMask&(uint64(1)<<uint(j)) != 0 {
			sum += resolveWeight(p, m)
		}
	}
	return sum
}

// maskLegal reports whether a local subset satisfies every parallel policy and
// (implicitly) consists only of domain-qualified members.
func maskLegal(policies []Policy, eligible []Member, localMask uint64) bool {
	for _, p := range policies {
		if policyWeightSum(p, eligible, localMask) < p.Threshold {
			return false
		}
	}
	return true
}

// enumerateMinimalSets enumerates all subsets of the claim's domain-eligible
// members, keeps the legal ones, and returns the inclusion-minimal legal sets
// (a legal set is minimal iff deleting any single member makes it illegal;
// legality is monotone under non-negative weights, so this is equivalent to
// having no legal proper subset).
//
// It also returns the total number of legal sets (including non-minimal).
func enumerateMinimalSets(idx *modelIndex, policies []Policy, claim Claim) ([]SignatureSet, int, error) {
	eligible := make([]Member, 0, len(idx.members))
	for _, m := range idx.members {
		if domainContains(m.Domains, claim.Domain) {
			eligible = append(eligible, m)
		}
	}
	k := len(eligible)
	if k > HardMaxMembers {
		return nil, 0, ErrTooManyMembers
	}

	total := 1 << uint(k) // k <= HardMaxMembers(24), safe as int on 64-bit and even 32-bit for 24
	legalFlags := make([]bool, total)
	legalCount := 0
	for mask := uint64(0); mask < uint64(total); mask++ {
		if maskLegal(policies, eligible, mask) {
			legalFlags[mask] = true
			legalCount++
		}
	}

	var minimalMasks []uint64
	for mask := uint64(0); mask < uint64(total); mask++ {
		if !legalFlags[mask] {
			continue
		}
		isMinimal := true
		rest := mask
		for rest != 0 {
			bit := rest & (^rest + 1) // lowest set bit
			if legalFlags[mask^bit] {
				isMinimal = false
				break
			}
			rest ^= bit
		}
		if isMinimal {
			minimalMasks = append(minimalMasks, mask)
		}
	}

	sets := make([]SignatureSet, 0, len(minimalMasks))
	for _, mask := range minimalMasks {
		sets = append(sets, buildSignatureSet(idx, policies, eligible, mask))
	}
	sort.Slice(sets, func(i, j int) bool { return sets[i].Key < sets[j].Key })
	return sets, legalCount, nil
}

func buildSignatureSet(idx *modelIndex, policies []Policy, eligible []Member, localMask uint64) SignatureSet {
	var memberIDs []MemberID
	opSet := map[OperatorID]struct{}{}
	var globalMemberMask uint64
	var opMask uint64

	for j, m := range eligible {
		if localMask&(uint64(1)<<uint(j)) == 0 {
			continue
		}
		memberIDs = append(memberIDs, m.ID) // eligible follows idx.members sorted by ID
		globalMemberMask |= uint64(1) << idx.memberPos[m.ID]
		opMask |= uint64(1) << idx.opPos[m.Operator]
		opSet[m.Operator] = struct{}{}
	}

	opIDs := make([]OperatorID, 0, len(opSet))
	for o := range opSet {
		opIDs = append(opIDs, o)
	}
	sort.Slice(opIDs, func(i, j int) bool { return opIDs[i] < opIDs[j] })

	policySums := make([]PolicyWeight, 0, len(policies))
	for _, p := range policies {
		sum := policyWeightSum(p, eligible, localMask)
		policySums = append(policySums, PolicyWeight{
			PolicyID:  p.ID,
			Version:   p.Version,
			Threshold: p.Threshold,
			WeightSum: sum,
			Satisfied: sum >= p.Threshold,
		})
	}

	return SignatureSet{
		Members:      memberIDs,
		Key:          joinMemberIDs(memberIDs, ","),
		OperatorIDs:  opIDs,
		PolicySums:   policySums,
		memberMask:   globalMemberMask,
		operatorMask: opMask,
	}
}

// operatorsFromMask expands an operator bit mask into sorted OperatorIDs.
func operatorsFromMask(idx *modelIndex, mask uint64) []OperatorID {
	var out []OperatorID
	for i, o := range idx.operators {
		if mask&(uint64(1)<<uint(i)) != 0 {
			out = append(out, o)
		}
	}
	return out
}

func intersectionMembers(a, b SignatureSet) []MemberID {
	set := map[MemberID]struct{}{}
	for _, id := range b.Members {
		set[id] = struct{}{}
	}
	var out []MemberID
	for _, id := range a.Members {
		if _, ok := set[id]; ok {
			out = append(out, id)
		}
	}
	return out
}

func popcount(m uint64) int { return bits.OnesCount64(m) }
