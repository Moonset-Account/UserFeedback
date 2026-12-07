package accept

import (
	"fmt"
	"sort"
)

// VerifySignatureSet checks one concrete signer set against a parallel policy
// set and one claim. It is the fine-grained acceptance primitive used by the
// exhaustive analyzer and is also part of the public API for callers that
// already hold a candidate signature group.
//
// The check is purely policy arithmetic: domain qualification plus every
// weighted threshold in policies (parallel-effective conjunction). It does
// not verify cryptographic signatures; in this library a signer is an
// authenticated member sign-off record represented by its MemberID.
func VerifySignatureSet(members []Member, policies []Policy, claim Claim, signers []MemberID) (*Verification, error) {
	if claim.Domain == "" {
		return nil, fmt.Errorf("%w: claim.domain is empty", ErrInvalidRequest)
	}
	idx, err := buildIndex(members, nil, 0)
	if err != nil {
		return nil, err
	}
	if err := validatePolicies(policies, idx); err != nil {
		return nil, err
	}

	ver := &Verification{Claim: claim, Signers: append([]MemberID(nil), signers...)}
	seen := map[MemberID]struct{}{}
	byID := map[MemberID]Member{}
	for _, m := range idx.members {
		byID[m.ID] = m
	}

	domainOK := true
	for _, id := range signers {
		if id == "" {
			return nil, fmt.Errorf("%w: empty member id in signature set", ErrInvalidRequest)
		}
		if _, dup := seen[id]; dup {
			return nil, fmt.Errorf("%w: duplicate signer %q in signature set", ErrInvalidRequest, id)
		}
		seen[id] = struct{}{}
		m, ok := byID[id]
		if !ok {
			return nil, fmt.Errorf("%w: signer %q is not a known member", ErrInvalidRequest, id)
		}
		if !domainContains(m.Domains, claim.Domain) {
			domainOK = false
			ver.DomainViolations = append(ver.DomainViolations, id)
			ver.Reasons = append(ver.Reasons, fmt.Sprintf(
				"成员 %q（运营方 %q）的签认域不含声明域 %q", id, m.Operator, claim.Domain))
		}
	}
	sort.Slice(ver.DomainViolations, func(i, j int) bool { return ver.DomainViolations[i] < ver.DomainViolations[j] })
	ver.DomainOK = domainOK

	allPoliciesOK := true
	for _, p := range policies {
		sum := 0
		weights := map[MemberID]int{}
		for _, id := range signers {
			w := resolveWeight(p, byID[id])
			sum += w
			weights[id] = w
		}
		satisfied := sum >= p.Threshold
		pr := PolicyResult{
			PolicyID:      p.ID,
			Version:       p.Version,
			Threshold:     p.Threshold,
			WeightSum:     sum,
			Satisfied:     satisfied,
			SignerWeights: weights,
		}
		ver.PolicyResults = append(ver.PolicyResults, pr)
		if !satisfied {
			allPoliciesOK = false
			ver.Reasons = append(ver.Reasons, fmt.Sprintf(
				"门限策略 %q%s 未满足：权重和 %d < 门限 %d",
				p.ID, versionSuffix(p.Version), sum, p.Threshold))
		}
	}

	ver.Legal = domainOK && allPoliciesOK
	if ver.Legal && len(policies) == 0 {
		ver.Reasons = append(ver.Reasons, "未配置门限策略：域内任意签认集合（含空集）均视为合法。")
	}
	return ver, nil
}

func versionSuffix(v string) string {
	if v == "" {
		return ""
	}
	return "（版本 " + v + "）"
}

// Engine is the reusable analyzer. NewEngine configures the enumeration cap.
type Engine struct {
	maxMembers int
}

// NewEngine creates an Engine with the given default member cap. A non-positive
// value selects DefaultMaxMembers; values above HardMaxMembers are clamped.
func NewEngine(maxMembers int) *Engine {
	if maxMembers <= 0 {
		maxMembers = DefaultMaxMembers
	}
	if maxMembers > HardMaxMembers {
		maxMembers = HardMaxMembers
	}
	return &Engine{maxMembers: maxMembers}
}

// DefaultEngine returns the engine with DefaultMaxMembers.
func DefaultEngine() *Engine { return NewEngine(DefaultMaxMembers) }

// VerifySignatureSet is the Engine-bound convenience wrapper. The engine cap
// does not apply to the linear single-set verification.
func (e *Engine) VerifySignatureSet(req Request, claim Claim, signers []MemberID) (*Verification, error) {
	return VerifySignatureSet(req.Members, req.Policies, claim, signers)
}

// Analyze runs the full conflict/guarantee acceptance analysis with the default
// engine.
func Analyze(req Request) (*Report, error) {
	return DefaultEngine().Analyze(req)
}
