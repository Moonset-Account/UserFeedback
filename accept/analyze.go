package accept

import (
	"fmt"
	"sort"
	"strings"
)

// pairCandidate is one evaluated pair of minimal groups.
type pairCandidate struct {
	ai, bi          int
	interMask       uint64 // I = ops(A) ∩ ops(B)
	honestInterMask uint64 // G = I ∩ H
	coverIndex      int    // best supplied group covering I, or -1
}

// witnessScore is the deterministic ranking key for conflict witnesses.
type witnessScore struct {
	covered int    // 0 if a supplied group covers the non-empty intersection, else 1
	waste   int    // |C \ I| for the chosen cover
	overlap int    // -|I| (larger intersection first)
	keyA    string // canonical key of signature A
	keyB    string // canonical key of signature B
}

func scoreFor(c pairCandidate, idx *modelIndex, minA, minB []SignatureSet, coverGI int) witnessScore {
	s := witnessScore{
		overlap: -popcount(c.interMask),
		keyA:    minA[c.ai].Key,
		keyB:    minB[c.bi].Key,
	}
	if coverGI >= 0 {
		gm := idx.groupMasks[coverGI]
		s.covered = 0
		s.waste = popcount(gm &^ c.interMask)
	} else {
		s.covered = 1
	}
	return s
}

func lessScore(a, b witnessScore) bool {
	if a.covered != b.covered {
		return a.covered < b.covered
	}
	if a.waste != b.waste {
		return a.waste < b.waste
	}
	if a.overlap != b.overlap {
		return a.overlap < b.overlap
	}
	if a.keyA != b.keyA {
		return a.keyA < b.keyA
	}
	return a.keyB < b.keyB
}

// bestCover returns the index of the supplied group with the smallest
// |C \ I| that covers a non-empty intersection I; ties break by group ID.
func bestCover(idx *modelIndex, interMask uint64) int {
	if interMask == 0 {
		return -1
	}
	best := -1
	bestWaste := 0
	for gi, gm := range idx.groupMasks {
		if interMask&^gm != 0 {
			continue
		}
		waste := popcount(gm &^ interMask)
		if best == -1 || waste < bestWaste ||
			(waste == bestWaste && idx.groups[gi].ID < idx.groups[best].ID) {
			best = gi
			bestWaste = waste
		}
	}
	return best
}

// guaranteeLess ranks weakest-guarantee candidates: smaller |G| first, then
// lexicographically smaller operator set, then stable pair keys.
func guaranteeLess(idx *modelIndex, c, b pairCandidate, minA, minB []SignatureSet) bool {
	gc := popcount(c.honestInterMask)
	gb := popcount(b.honestInterMask)
	if gc != gb {
		return gc < gb
	}
	oc := strings.Join(opIDsToStrings(operatorsFromMask(idx, c.honestInterMask)), ",")
	ob := strings.Join(opIDsToStrings(operatorsFromMask(idx, b.honestInterMask)), ",")
	if oc != ob {
		return oc < ob
	}
	// Same guarantee set: prefer the pair whose full intersection is smallest,
	// i.e. the sharpest example where the honest guarantee is the whole overlap.
	if ic, ib := popcount(c.interMask), popcount(b.interMask); ic != ib {
		return ic < ib
	}
	if minA[c.ai].Key != minA[b.ai].Key {
		return minA[c.ai].Key < minA[b.ai].Key
	}
	return minB[c.bi].Key < minB[b.bi].Key
}

// Analyze runs the full conflict/guarantee acceptance analysis for one round.
func (e *Engine) Analyze(req Request) (*Report, error) {
	if err := validateClaims(req.ClaimA, req.ClaimB); err != nil {
		return nil, err
	}
	maxMembers := effectiveMaxMembers(req.MaxMembers, e.maxMembers)
	idx, err := buildIndex(req.Members, req.Collusions, maxMembers)
	if err != nil {
		return nil, err
	}
	if err := validatePolicies(req.Policies, idx); err != nil {
		return nil, err
	}

	rep := &Report{
		Round:             req.Round,
		ClaimA:            req.ClaimA,
		ClaimB:            req.ClaimB,
		NecessarilyHonest: append([]OperatorID(nil), idx.honestOps...),
		Warnings:          append([]string(nil), idx.warnings...),
		CollusionChecks:   make([]CollusionCheck, 0, len(idx.groups)),
	}
	rep.Stats.Members = len(idx.members)
	rep.Stats.Operators = len(idx.operators)
	rep.Stats.Policies = len(req.Policies)
	rep.Stats.CollusionGroups = len(idx.groups)

	minA, legalA, err := enumerateMinimalSets(idx, req.Policies, req.ClaimA)
	if err != nil {
		return nil, err
	}
	minB, legalB, err := enumerateMinimalSets(idx, req.Policies, req.ClaimB)
	if err != nil {
		return nil, err
	}
	rep.MinimalSetsA = minA
	rep.MinimalSetsB = minB
	rep.Stats.LegalSetsA = legalA
	rep.Stats.LegalSetsB = legalB
	rep.Stats.MinimalSetsA = len(minA)
	rep.Stats.MinimalSetsB = len(minB)
	rep.Stats.EligibleMembersA = countEligible(idx, req.ClaimA.Domain)
	rep.Stats.EligibleMembersB = countEligible(idx, req.ClaimB.Domain)

	// At least one claim cannot assemble any legal group.
	if len(minA) == 0 || len(minB) == 0 {
		rep.Status = StatusNoLegalSet
		var missing []string
		if len(minA) == 0 {
			missing = append(missing, fmt.Sprintf("声明 %q（签认域 %q）", req.ClaimA.ID, req.ClaimA.Domain))
		}
		if len(minB) == 0 {
			missing = append(missing, fmt.Sprintf("声明 %q（签认域 %q）", req.ClaimB.ID, req.ClaimB.Domain))
		}
		rep.Decision = "无法为互斥声明各凑出合法签名组：以下声明没有满足全部并行门限的域内签认集合：" +
			strings.Join(missing, "；") + "。冲突在本策略下不可实例化。"
		for _, g := range idx.groups {
			rep.CollusionChecks = append(rep.CollusionChecks, CollusionCheck{Group: g, Conflict: false})
		}
		return rep, nil
	}

	// bestPerGroup[g] is the best pair whose non-empty intersection is fully
	// covered by supplied group g.
	bestPerGroup := make([]*pairCandidate, len(idx.groups))
	var conflictCands []pairCandidate
	var weakest *pairCandidate
	pairs := 0

	for ai := range minA {
		for bi := range minB {
			pairs++
			inter := minA[ai].operatorMask & minB[bi].operatorMask
			honestInter := inter & idx.honestMask
			cand := pairCandidate{ai: ai, bi: bi, interMask: inter, honestInterMask: honestInter}
			cand.coverIndex = bestCover(idx, inter)

			if honestInter == 0 {
				conflictCands = append(conflictCands, cand)
			}

			if weakest == nil || guaranteeLess(idx, cand, *weakest, minA, minB) {
				c := cand
				weakest = &c
			}

			if inter != 0 {
				for gi, gm := range idx.groupMasks {
					if inter&^gm != 0 {
						continue
					}
					if bestPerGroup[gi] == nil ||
						lessScore(scoreFor(cand, idx, minA, minB, gi),
							scoreFor(*bestPerGroup[gi], idx, minA, minB, gi)) {
						c := cand
						bestPerGroup[gi] = &c
					}
				}
			}
		}
	}
	rep.Stats.PairsEvaluated = pairs

	for gi, g := range idx.groups {
		cc := CollusionCheck{Group: g, Conflict: bestPerGroup[gi] != nil}
		if bestPerGroup[gi] != nil {
			w := buildWitness(req, idx, minA, minB, *bestPerGroup[gi], gi)
			cc.Witness = &w
		}
		rep.CollusionChecks = append(rep.CollusionChecks, cc)
	}

	if len(conflictCands) > 0 {
		type indexedWitness struct {
			w ConflictWitness
			c pairCandidate
		}
		items := make([]indexedWitness, 0, len(conflictCands))
		for _, c := range conflictCands {
			items = append(items, indexedWitness{
				w: buildWitness(req, idx, minA, minB, c, c.coverIndex),
				c: c,
			})
		}
		sort.SliceStable(items, func(i, j int) bool {
			return lessScore(
				scoreFor(items[i].c, idx, minA, minB, items[i].c.coverIndex),
				scoreFor(items[j].c, idx, minA, minB, items[j].c.coverIndex))
		})
		all := make([]ConflictWitness, len(items))
		for i, it := range items {
			all[i] = it.w
		}
		rep.AllConflicts = all
		best := all[0]
		rep.Conflict = &best
		rep.Status = StatusConflictPossible
		rep.Decision = fmt.Sprintf(
			"可能为两个互斥声明各凑出一组合法签名：首选见证对的运营方交集为 %s，其中不含任何必然独立且诚实的运营方（共枚举 %d 个冲突见证对）；同一轮内该交集运营方需为两份声明分别签认，题面“一张签认单同一轮只签一个互斥声明”的约束无法由诚实方执行。",
			joinOps(best.IntersectionOperators), len(all))
		return rep, nil
	}

	// Every pair crosses a necessarily-honest operator: the policy is safe.
	g := buildGuarantee(idx, minA, minB, *weakest)
	rep.Weakest = &g
	rep.Status = StatusSafe
	rep.Decision = fmt.Sprintf(
		"未发现冲突路径：任意两组合法签名的运营方交集都至少包含一个必然独立且诚实的运营方。最弱交集保证为 %s（%d 个运营方），示例见证对见 weakest.exampleA/exampleB。",
		joinOps(g.Operators), g.Count)

	// Sensitivity check: promote the weakest guarantee set into a permitted
	// betrayal combination and re-analyze. The minimizing pair must then open.
	sensReq := req
	sensReq.Collusions = append(append([]CollusionGroup(nil), req.Collusions...),
		NewCollusionGroup("sensitivity-weakest-guarantee", opIDsToStrings(g.Operators)...))
	sensRep, err := e.Analyze(sensReq)
	if err == nil {
		sg := sensReq.Collusions[len(sensReq.Collusions)-1]
		g.Sensitivity = &Sensitivity{
			AddedGroup:      sg,
			ReopensConflict: sensRep.Status == StatusConflictPossible,
			ResultStatus:    sensRep.Status,
			ResultMessage:   sensRep.Decision,
		}
		if sensRep.Conflict != nil {
			g.Sensitivity.ResultMessage = fmt.Sprintf(
				"把最弱保证 %s 追加为允许失信组后复分析结论变为 %s；首选见证对：%s <> %s。",
				joinOps(g.Operators), sensRep.Status,
				sensRep.Conflict.SignatureA.Key, sensRep.Conflict.SignatureB.Key)
		}
	} else {
		rep.Warnings = append(rep.Warnings, fmt.Sprintf("最弱保证敏感性复核失败：%v", err))
	}
	return rep, nil
}

// buildWitness constructs the public witness. forcedCover >= 0 pins the
// betrayal group (used by per-group CollusionCheck witnesses); otherwise the
// candidate's bestCover is used.
func buildWitness(req Request, idx *modelIndex, minA, minB []SignatureSet, c pairCandidate, forcedCover int) ConflictWitness {
	cover := c.coverIndex
	if forcedCover >= 0 {
		cover = forcedCover
	}
	w := ConflictWitness{
		ClaimA:                          req.ClaimA,
		ClaimB:                          req.ClaimB,
		SignatureA:                      minA[c.ai],
		SignatureB:                      minB[c.bi],
		IntersectionOperators:           operatorsFromMask(idx, c.interMask),
		NecessarilyHonestInIntersection: operatorsFromMask(idx, c.honestInterMask),
	}

	switch {
	case c.interMask == 0:
		w.Kind = WitnessDisjoint
	case cover >= 0:
		g := idx.groups[cover]
		cg := g
		w.BetrayalGroup = &cg
		w.Kind = WitnessOverlapCollusion
		for gi, gm := range idx.groupMasks {
			if c.interMask&^gm == 0 {
				w.CoveringGroupIDs = append(w.CoveringGroupIDs, idx.groups[gi].ID)
			}
		}
		sort.Slice(w.CoveringGroupIDs, func(i, j int) bool { return w.CoveringGroupIDs[i] < w.CoveringGroupIDs[j] })
	case c.honestInterMask == 0:
		w.Kind = WitnessSplitCollusion
	default:
		// Defensive fallback: should not happen for a conflict candidate.
		w.Kind = WitnessOverlapCollusion
	}
	return w
}

func buildGuarantee(idx *modelIndex, minA, minB []SignatureSet, c pairCandidate) Guarantee {
	return Guarantee{
		Operators:             operatorsFromMask(idx, c.honestInterMask),
		Count:                 popcount(c.honestInterMask),
		IntersectionOperators: operatorsFromMask(idx, c.interMask),
		ExampleA:              minA[c.ai],
		ExampleB:              minB[c.bi],
	}
}

func countEligible(idx *modelIndex, d Domain) int {
	n := 0
	for _, m := range idx.members {
		if domainContains(m.Domains, d) {
			n++
		}
	}
	return n
}

func joinOps(ops []OperatorID) string {
	if len(ops) == 0 {
		return "（空交集：两组运营方完全不相交）"
	}
	parts := make([]string, len(ops))
	for i, o := range ops {
		parts[i] = string(o)
	}
	return "[" + strings.Join(parts, ", ") + "]"
}

func opIDsToStrings(ops []OperatorID) []string {
	out := make([]string, len(ops))
	for i, o := range ops {
		out[i] = string(o)
	}
	return out
}

func joinMemberIDs(ids []MemberID, sep string) string {
	parts := make([]string, len(ids))
	for i, id := range ids {
		parts[i] = string(id)
	}
	return strings.Join(parts, sep)
}
