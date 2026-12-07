package accept

import (
	"errors"
	"fmt"
	"sort"
	"strings"
)

// DefaultMaxMembers is the default exhaustive-enumeration cap. The task targets
// small-scale member sets; 16 members keep the subset and pair scans fast.
const DefaultMaxMembers = 16

// HardMaxMembers is the absolute cap because subsets/operator sets are packed
// into uint64 bit masks and the enumeration is 2^k.
const HardMaxMembers = 24

// ErrInvalidRequest marks malformed input.
var ErrInvalidRequest = errors.New("accept: invalid request")

// ErrTooManyMembers marks an input beyond the exhaustive small-scale cap.
var ErrTooManyMembers = errors.New("accept: too many members for exhaustive analysis")

// ValidationError collects every problem found in a request so callers can
// fix all issues at once.
type ValidationError struct {
	Problems []string
}

func (e *ValidationError) Error() string {
	return "accept: invalid request: " + strings.Join(e.Problems, "; ")
}

// Unwrap makes errors.Is(err, ErrInvalidRequest) true.
func (e *ValidationError) Unwrap() error { return ErrInvalidRequest }

func validationError(problems []string) error {
	if len(problems) == 0 {
		return nil
	}
	return &ValidationError{Problems: append([]string(nil), problems...)}
}

// modelIndex is the deterministic internal view of members/operators/groups.
type modelIndex struct {
	members    []Member // sorted by MemberID
	memberPos  map[MemberID]uint
	operators  []OperatorID // sorted unique
	opPos      map[OperatorID]uint
	groups     []CollusionGroup // sorted by CollusionID
	groupMasks []uint64
	unionMask  uint64
	honestMask uint64
	honestOps  []OperatorID
	warnings   []string
}

func domainContains(domains []Domain, d Domain) bool {
	for _, x := range domains {
		if x == d {
			return true
		}
	}
	return false
}

func resolveWeight(p Policy, m Member) int {
	if p.Weights != nil {
		if w, ok := p.Weights[m.ID]; ok {
			return w
		}
	}
	return m.Weight
}

func sortedUniqueOperators(in []OperatorID) []OperatorID {
	seen := map[OperatorID]struct{}{}
	out := make([]OperatorID, 0, len(in))
	for _, o := range in {
		if o == "" {
			continue
		}
		if _, ok := seen[o]; ok {
			continue
		}
		seen[o] = struct{}{}
		out = append(out, o)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

// buildIndex validates the member/collusion model and builds bit-indexed views.
// maxMembers <= 0 disables the count cap (used by linear Verify calls).
func buildIndex(members []Member, collusions []CollusionGroup, maxMembers int) (*modelIndex, error) {
	var problems []string

	if len(members) == 0 {
		problems = append(problems, "members must not be empty")
	}

	ms := append([]Member(nil), members...)
	sort.Slice(ms, func(i, j int) bool { return ms[i].ID < ms[j].ID })

	memberPos := make(map[MemberID]uint, len(ms))
	for i, m := range ms {
		if m.ID == "" {
			problems = append(problems, fmt.Sprintf("member at index %d has empty id", i))
			continue
		}
		if _, dup := memberPos[m.ID]; dup {
			problems = append(problems, fmt.Sprintf("duplicate member id %q", m.ID))
		}
		memberPos[m.ID] = uint(i)
		if m.Operator == "" {
			problems = append(problems, fmt.Sprintf("member %q has empty operator", m.ID))
		}
		if m.Weight < 0 {
			problems = append(problems, fmt.Sprintf("member %q has negative weight %d", m.ID, m.Weight))
		}
		if len(m.Domains) == 0 {
			// Not fatal: such a member can never be domain-qualified.
			// Warnings are attached after the index is built.
		}
	}

	if maxMembers > 0 && len(ms) > maxMembers {
		problems = append(problems, fmt.Sprintf(
			"member count %d exceeds exhaustive-analysis cap %d (use a smaller synthetic set or raise Request.MaxMembers up to %d)",
			len(ms), maxMembers, HardMaxMembers))
	}
	if len(ms) > HardMaxMembers {
		problems = append(problems, fmt.Sprintf("member count %d exceeds hard mask cap %d", len(ms), HardMaxMembers))
	}

	opSet := map[OperatorID]struct{}{}
	for _, m := range ms {
		if m.Operator != "" {
			opSet[m.Operator] = struct{}{}
		}
	}

	gs := append([]CollusionGroup(nil), collusions...)
	sort.Slice(gs, func(i, j int) bool { return gs[i].ID < gs[j].ID })
	groupIDs := map[CollusionID]struct{}{}
	for gi, g := range gs {
		if g.ID == "" {
			problems = append(problems, fmt.Sprintf("collusionGroups[%d] has empty id", gi))
		} else if _, dup := groupIDs[g.ID]; dup {
			problems = append(problems, fmt.Sprintf("duplicate collusion group id %q", g.ID))
		}
		groupIDs[g.ID] = struct{}{}

		if len(g.Operators) == 0 {
			problems = append(problems, fmt.Sprintf("collusion group %q has no operators", g.ID))
		}
		seenOp := map[OperatorID]struct{}{}
		for _, o := range g.Operators {
			if o == "" {
				problems = append(problems, fmt.Sprintf("collusion group %q contains an empty operator", g.ID))
				continue
			}
			if _, dup := seenOp[o]; dup {
				problems = append(problems, fmt.Sprintf("collusion group %q lists operator %q twice", g.ID, o))
			}
			seenOp[o] = struct{}{}
			if _, known := opSet[o]; !known {
				problems = append(problems, fmt.Sprintf("collusion group %q references unknown operator %q", g.ID, o))
			}
			opSet[o] = struct{}{}
		}
	}

	if err := validationError(problems); err != nil {
		return nil, err
	}

	ops := make([]OperatorID, 0, len(opSet))
	for o := range opSet {
		ops = append(ops, o)
	}
	sort.Slice(ops, func(i, j int) bool { return ops[i] < ops[j] })
	if len(ops) > HardMaxMembers {
		return nil, fmt.Errorf("%w: operator count %d exceeds hard mask cap %d", ErrTooManyMembers, len(ops), HardMaxMembers)
	}
	opPos := make(map[OperatorID]uint, len(ops))
	for i, o := range ops {
		opPos[o] = uint(i)
	}

	idx := &modelIndex{
		members:    ms,
		memberPos:  memberPos,
		operators:  ops,
		opPos:      opPos,
		groups:     gs,
		groupMasks: make([]uint64, len(gs)),
	}
	for gi, g := range gs {
		var mask uint64
		for _, o := range g.Operators {
			mask |= uint64(1) << opPos[o]
		}
		idx.groupMasks[gi] = mask
		idx.unionMask |= mask
	}

	var allOpsMask uint64
	if len(ops) > 0 {
		allOpsMask = uint64(1)<<uint(len(ops)) - 1
	}
	idx.honestMask = allOpsMask &^ idx.unionMask
	for i, o := range ops {
		if idx.honestMask&(uint64(1)<<uint(i)) != 0 {
			idx.honestOps = append(idx.honestOps, o)
		}
	}

	if len(collusions) == 0 {
		idx.warnings = append(idx.warnings,
			"未提供允许整组失信的运营方组合：所有运营方均按“必然独立且诚实”处理；仅当两组运营方集合完全不相交时才可能发生冲突。")
	}
	for _, m := range ms {
		if len(m.Domains) == 0 {
			idx.warnings = append(idx.warnings,
				fmt.Sprintf("成员 %q 未声明签认域，不会在任何声明域中获得资格。", m.ID))
		}
	}
	return idx, nil
}

// validatePolicies checks policy structure and weight references.
func validatePolicies(policies []Policy, idx *modelIndex) error {
	var problems []string
	seenKey := map[string]struct{}{}
	for i, p := range policies {
		if p.ID == "" {
			problems = append(problems, fmt.Sprintf("policies[%d] has empty id", i))
		}
		key := string(p.ID) + "\x00" + p.Version
		if _, dup := seenKey[key]; dup {
			problems = append(problems, fmt.Sprintf("duplicate policy id+version %q/%q", p.ID, p.Version))
		}
		seenKey[key] = struct{}{}
		if p.Threshold < 0 {
			problems = append(problems, fmt.Sprintf("policy %q has negative threshold %d", p.ID, p.Threshold))
		}
		for mid, w := range p.Weights {
			pos, ok := idx.memberPos[mid]
			_ = pos
			if !ok {
				problems = append(problems, fmt.Sprintf("policy %q weight map references unknown member %q", p.ID, mid))
				continue
			}
			if w < 0 {
				problems = append(problems, fmt.Sprintf("policy %q assigns negative weight %d to member %q", p.ID, w, mid))
			}
		}
	}
	return validationError(problems)
}

func validateClaims(a, b Claim) error {
	var problems []string
	if a.Domain == "" {
		problems = append(problems, "claimA.domain is empty")
	}
	if b.Domain == "" {
		problems = append(problems, "claimB.domain is empty")
	}
	return validationError(problems)
}

// effectiveMaxMembers resolves Request.MaxMembers against the engine default.
func effectiveMaxMembers(reqMax, engineDefault int) int {
	if reqMax > 0 {
		if reqMax > HardMaxMembers {
			return HardMaxMembers
		}
		return reqMax
	}
	if engineDefault > 0 {
		return engineDefault
	}
	return DefaultMaxMembers
}
