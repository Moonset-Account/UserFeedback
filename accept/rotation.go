package accept

import (
	"fmt"
	"sort"
	"strings"
)

// CrossCheckRotation runs the acceptance analysis three ways during a policy
// rotation:
//
//   - Old:  only OldPolicies (the previous generation),
//   - New:  only NewPolicies (the upcoming generation),
//   - Combined: OldPolicies and NewPolicies together (the overlap window in
//     which both generations are enforced as parallel thresholds).
//
// It then cross-checks verdicts, weakest guarantees and the portability of
// conflict witnesses between generations.
func CrossCheckRotation(req RotationRequest) (*RotationReport, error) {
	if err := validateClaims(req.ClaimA, req.ClaimB); err != nil {
		return nil, err
	}
	engine := NewEngine(req.MaxMembers)

	base := Request{
		Round:      req.Round,
		Members:    req.Members,
		Collusions: req.Collusions,
		ClaimA:     req.ClaimA,
		ClaimB:     req.ClaimB,
		MaxMembers: req.MaxMembers,
	}

	oldReq := base
	oldReq.Policies = append([]Policy(nil), req.OldPolicies...)
	oldRep, err := engine.Analyze(oldReq)
	if err != nil {
		return nil, fmt.Errorf("rotation old policy analysis: %w", err)
	}

	newReq := base
	newReq.Policies = append([]Policy(nil), req.NewPolicies...)
	newRep, err := engine.Analyze(newReq)
	if err != nil {
		return nil, fmt.Errorf("rotation new policy analysis: %w", err)
	}

	combinedReq := base
	combinedReq.Policies = make([]Policy, 0, len(req.OldPolicies)+len(req.NewPolicies))
	combinedReq.Policies = append(combinedReq.Policies, req.OldPolicies...)
	combinedReq.Policies = append(combinedReq.Policies, req.NewPolicies...)
	combinedRep, err := engine.Analyze(combinedReq)
	if err != nil {
		return nil, fmt.Errorf("rotation combined overlap-window analysis: %w", err)
	}

	rr := &RotationReport{
		Round:       req.Round,
		Old:         oldRep,
		New:         newRep,
		Combined:    combinedRep,
		Findings:    []string{},
		Portability: []PortabilityItem{},
	}

	rr.StatusConsistent = oldRep.Status == newRep.Status
	oldConflict := oldRep.Status == StatusConflictPossible
	newConflict := newRep.Status == StatusConflictPossible
	rr.ConflictVerdictConsistent = oldConflict == newConflict

	rr.GuaranteeComparison = compareGuarantees(oldRep, newRep)
	rr.Portability = append(rr.Portability,
		checkPortability("old", oldRep.Conflict, req.Members, req.NewPolicies, req.ClaimA, req.ClaimB),
		checkPortability("new", newRep.Conflict, req.Members, req.OldPolicies, req.ClaimA, req.ClaimB),
	)
	// Drop nil-source items (a generation without a conflict witness).
	kept := rr.Portability[:0]
	for _, p := range rr.Portability {
		if p.Source != "" {
			kept = append(kept, p)
		}
	}
	rr.Portability = kept

	rr.Findings = append(rr.Findings, buildRotationFindings(req, oldRep, newRep, combinedRep, rr)...)
	return rr, nil
}

func compareGuarantees(oldRep, newRep *Report) GuaranteeComparison {
	gc := GuaranteeComparison{}
	if oldRep.Weakest != nil {
		gc.OldOperators = append([]OperatorID(nil), oldRep.Weakest.Operators...)
		gc.OldAvailable = true
	}
	if newRep.Weakest != nil {
		gc.NewOperators = append([]OperatorID(nil), newRep.Weakest.Operators...)
		gc.NewAvailable = true
	}
	gc.Equal = gc.OldAvailable && gc.NewAvailable &&
		equalOperatorSets(gc.OldOperators, gc.NewOperators)
	return gc
}

func equalOperatorSets(a, b []OperatorID) bool {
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

// checkPortability verifies that a conflict witness from source generation is
// still a legal pair under otherPolicies. It returns a zero item when there is
// no witness (caller filters empty Source).
func checkPortability(source string, w *ConflictWitness, members []Member, otherPolicies []Policy, claimA, claimB Claim) PortabilityItem {
	if w == nil {
		return PortabilityItem{}
	}
	item := PortabilityItem{
		Source:        source,
		SignatureAKey: w.SignatureA.Key,
		SignatureBKey: w.SignatureB.Key,
	}
	va, errA := VerifySignatureSet(members, otherPolicies, claimA, w.SignatureA.Members)
	vb, errB := VerifySignatureSet(members, otherPolicies, claimB, w.SignatureB.Members)
	if errA != nil || errB != nil {
		item.LegalUnderOther = false
		if errA != nil {
			item.Reasons = append(item.Reasons, fmt.Sprintf("claimA re-verification error: %v", errA))
		}
		if errB != nil {
			item.Reasons = append(item.Reasons, fmt.Sprintf("claimB re-verification error: %v", errB))
		}
		return item
	}
	item.LegalUnderOther = va.Legal && vb.Legal
	item.Reasons = append(item.Reasons, va.Reasons...)
	item.Reasons = append(item.Reasons, vb.Reasons...)
	return item
}

func buildRotationFindings(req RotationRequest, oldRep, newRep, combinedRep *Report, rr *RotationReport) []string {
	var findings []string

	switch {
	case oldRep.Status == StatusConflictPossible && newRep.Status == StatusSafe:
		findings = append(findings, fmt.Sprintf(
			"[轮换收敛] 旧策略存在冲突可能（%s），新策略在同一成员/运营方/失信组模型下判定安全，最弱保证为 %s。",
			witnessPairKey(oldRep.Conflict), opsJoin(newRep.Weakest)))
	case oldRep.Status == StatusSafe && newRep.Status == StatusConflictPossible:
		findings = append(findings, fmt.Sprintf(
			"[轮换风险] 旧策略安全（最弱交集保证 %s），但新策略出现冲突路径（%s）；若旧策略立即下线，互斥声明可被双签。",
			opsJoin(oldRep.Weakest), witnessPairKey(newRep.Conflict)))
	case oldRep.Status == StatusConflictPossible && newRep.Status == StatusConflictPossible:
		findings = append(findings, "[轮换未决] 旧策略与新策略均存在冲突可能，轮换本身不消除双签风险。")
	case oldRep.Status == StatusSafe && newRep.Status == StatusSafe:
		findings = append(findings, fmt.Sprintf(
			"[轮换一致] 新旧策略均判定安全；旧最弱保证 %s，新最弱保证 %s。",
			opsJoin(oldRep.Weakest), opsJoin(newRep.Weakest)))
	default:
		findings = append(findings, fmt.Sprintf(
			"[轮换状态差异] 旧策略状态 %s，新策略状态 %s（其中一侧可能无法凑出合法签名组）。",
			oldRep.Status, newRep.Status))
	}

	if !rr.GuaranteeComparison.Equal && oldRep.Weakest != nil && newRep.Weakest != nil {
		findings = append(findings, fmt.Sprintf(
			"[保证变化] 最弱交集保证运营方集合由 %s 变为 %s，验收时应确认关键诚实运营方的权重/域权限未被新策略削弱。",
			strings.Join(opStrings(rr.GuaranteeComparison.OldOperators), ","),
			strings.Join(opStrings(rr.GuaranteeComparison.NewOperators), ",")))
	}

	// Portability findings.
	for _, p := range rr.Portability {
		switch p.Source {
		case "old":
			if p.LegalUnderOther {
				findings = append(findings, "旧策略的首选冲突见证在新策略下仍满足全部门限：该攻击路径可穿越轮换。")
			} else {
				findings = append(findings, "旧策略的首选冲突见证在新策略下不再合法：新门限/权重关闭了该具体见证路径（仍以 New 报告的全量分析为准）。")
			}
		case "new":
			if p.LegalUnderOther {
				findings = append(findings, "新策略的首选冲突见证在旧策略下同样合法：该冲突在旧策略时代即可发生。")
			} else {
				findings = append(findings, "新策略的首选冲突见证在旧策略下不合法：这是轮换引入的新风险路径。")
			}
		}
	}

	// Combined overlap-window invariant check (informational).
	switch combinedRep.Status {
	case StatusSafe:
		findings = append(findings, fmt.Sprintf(
			"[过渡窗口] 新旧门限同时生效的合取分析判定安全，最弱保证 %s；轮换窗口内若两套门限都必须满足，风险被合取约束压住。",
			opsJoin(combinedRep.Weakest)))
	case StatusConflictPossible:
		findings = append(findings, "[过渡窗口] 即使新旧门限同时生效仍存在冲突路径，轮换窗口必须额外管控签认单。")
	case StatusNoLegalSet:
		findings = append(findings, "[过渡窗口] 新旧门限合取后至少一个声明无法凑出合法组（门限叠加过严或域不匹配），需核对轮换配置。")
	}

	return findings
}

func witnessPairKey(w *ConflictWitness) string {
	if w == nil {
		return ""
	}
	return w.SignatureA.Key + " <> " + w.SignatureB.Key
}

func opsJoin(g *Guarantee) string {
	if g == nil {
		return "无"
	}
	return "[" + strings.Join(opStrings(g.Operators), ", ") + "]"
}

func opStrings(ops []OperatorID) []string {
	out := make([]string, len(ops))
	for i, o := range ops {
		out[i] = string(o)
	}
	return out
}
