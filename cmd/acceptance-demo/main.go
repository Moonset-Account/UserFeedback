// Command acceptance-demo runs the policy-acceptance library against small,
// fully synthetic member/operator data and prints the two signature sets and
// betrayal-group witnesses required by the task. It is offline and uses only
// the standard library plus the local issuanceaccept/accept package.
package main

import (
	"fmt"
	"io"
	"os"
	"strings"

	"issuanceaccept/accept"
)

func main() {
	if err := run(os.Stdout); err != nil {
		fmt.Fprintf(os.Stderr, "acceptance-demo failed: %v\n", err)
		os.Exit(1)
	}
}

func run(w io.Writer) error {
	fmt.Fprintln(w, "======================================================================")
	fmt.Fprintln(w, "签发策略验收库 · 本地合成数据演示（无网络、无真实账户/设备）")
	fmt.Fprintln(w, "======================================================================")

	if err := printSafeLinchpin(w); err != nil {
		return err
	}
	if err := printUnsafeOverlap(w); err != nil {
		return err
	}
	if err := printRotation(w); err != nil {
		return err
	}
	fmt.Fprintln(w, "======================================================================")
	fmt.Fprintln(w, "演示结束：以上结论均由 accept.Analyze / accept.CrossCheckRotation 实际计算。")
	return nil
}

// scenarioSafeLinchpin: weighted threshold where the honest operator op-c is a
// mandatory intersection linchpin; op-a/op-b form an allowed betrayal group.
func scenarioSafeLinchpin() accept.Request {
	return accept.Request{
		Round: "round-demo-safe-001",
		Members: []accept.Member{
			accept.NewMember("m-c", "op-c", 2, "temporary-identity"),
			accept.NewMember("m-a", "op-a", 1, "temporary-identity"),
			accept.NewMember("m-b", "op-b", 1, "temporary-identity"),
		},
		Policies: []accept.Policy{
			accept.NewPolicy("p-weighted-3", "v1", 3),
		},
		Collusions: []accept.CollusionGroup{
			accept.NewCollusionGroup("coalition-ab", "op-a", "op-b"),
		},
		ClaimA: accept.NewClaim("claim-alpha", "temporary-identity", "互斥身份声明 Alpha"),
		ClaimB: accept.NewClaim("claim-beta", "temporary-identity", "互斥身份声明 Beta"),
	}
}

func printSafeLinchpin(w io.Writer) error {
	r, err := accept.Analyze(scenarioSafeLinchpin())
	if err != nil {
		return err
	}
	fmt.Fprintln(w)
	fmt.Fprintln(w, "【场景 1】安全：加权门限 3（权重 c=2, a=1, b=1），允许失信组 {op-a,op-b}")
	printReportHead(w, r)
	if r.Weakest != nil {
		fmt.Fprintf(w, "  最弱交集保证 G = %s（强度 %d 个必然诚实运营方）\n", fmtOps(r.Weakest.Operators), r.Weakest.Count)
		fmt.Fprintf(w, "  示例两组签名 A: %s\n", sigLine(r.Weakest.ExampleA))
		fmt.Fprintf(w, "  示例两组签名 B: %s\n", sigLine(r.Weakest.ExampleB))
		fmt.Fprintf(w, "  两组运营方交集 I = %s\n", fmtOps(r.Weakest.IntersectionOperators))
		if r.Weakest.Sensitivity != nil {
			fmt.Fprintf(w, "  敏感性复核：把 G 追加为失信组后结论 = %s（重新打开冲突=%v）\n",
				r.Weakest.Sensitivity.ResultStatus, r.Weakest.Sensitivity.ReopensConflict)
		}
	}
	return nil
}

// scenarioUnsafeOverlap: five members across four operators; op-a controls two
// members. Threshold 6; the allowed betrayal group {op-a,op-b} exactly covers
// the canonical conflict pair's operator intersection.
func scenarioUnsafeOverlap() accept.Request {
	return accept.Request{
		Round: "round-demo-unsafe-002",
		Members: []accept.Member{
			accept.NewMember("m-a1", "op-a", 2, "rid"),
			accept.NewMember("m-a2", "op-a", 1, "rid"),
			accept.NewMember("m-b", "op-b", 2, "rid"),
			accept.NewMember("m-c", "op-c", 2, "rid"),
			accept.NewMember("m-d", "op-d", 3, "rid"),
		},
		Policies: []accept.Policy{
			accept.NewPolicy("p-weighted-6", "v1", 6),
		},
		Collusions: []accept.CollusionGroup{
			accept.NewCollusionGroup("coalition-ab", "op-a", "op-b"),
		},
		ClaimA: accept.NewClaim("claim-red", "rid", "互斥身份声明 Red"),
		ClaimB: accept.NewClaim("claim-blue", "rid", "互斥身份声明 Blue"),
	}
}

func printUnsafeOverlap(w io.Writer) error {
	r, err := accept.Analyze(scenarioUnsafeOverlap())
	if err != nil {
		return err
	}
	fmt.Fprintln(w)
	fmt.Fprintln(w, "【场景 2】冲突：加权门限 6，op-a 控制 m-a1/m-a2 两个成员，允许失信组 {op-a,op-b}")
	printReportHead(w, r)
	if r.Conflict != nil {
		c := r.Conflict
		fmt.Fprintf(w, "  见证类型: %s\n", c.Kind)
		fmt.Fprintf(w, "  签名组 A（声明 %s）: %s\n", c.ClaimA.ID, sigLine(c.SignatureA))
		fmt.Fprintf(w, "  签名组 B（声明 %s）: %s\n", c.ClaimB.ID, sigLine(c.SignatureB))
		fmt.Fprintf(w, "  运营方交集 I = %s\n", fmtOps(c.IntersectionOperators))
		fmt.Fprintf(w, "  交集中必然诚实运营方 = %s\n", fmtOps(c.NecessarilyHonestInIntersection))
		if c.BetrayalGroup != nil {
			fmt.Fprintf(w, "  失信组见证: %s = %s（覆盖交集=%v）\n",
				c.BetrayalGroup.ID, fmtOps(c.BetrayalGroup.Operators), len(c.CoveringGroupIDs) > 0)
		}
	}
	for _, cc := range r.CollusionChecks {
		fmt.Fprintf(w, "  失信组核对 %s %s -> conflict=%v\n", cc.Group.ID, fmtOps(cc.Group.Operators), cc.Conflict)
	}
	return nil
}

func scenarioRotation() accept.RotationRequest {
	members := []accept.Member{
		accept.NewMember("m-c", "op-c", 2, "temporary-identity"),
		accept.NewMember("m-a", "op-a", 1, "temporary-identity"),
		accept.NewMember("m-b", "op-b", 1, "temporary-identity"),
	}
	return accept.RotationRequest{
		Round:      "round-demo-rotation-003",
		Members:    members,
		Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("coalition-ab", "op-a", "op-b")},
		ClaimA:     accept.NewClaim("claim-alpha", "temporary-identity", "互斥身份声明 Alpha"),
		ClaimB:     accept.NewClaim("claim-beta", "temporary-identity", "互斥身份声明 Beta"),
		OldPolicies: []accept.Policy{
			accept.NewPolicy("p-threshold-3", "v1", 3), // 旧策略：必须包含权重 2 的 op-c
		},
		NewPolicies: []accept.Policy{
			accept.NewPolicy("p-threshold-2", "v2", 2), // 新策略：{op-a,op-b} 权重和即可过门限
		},
	}
}

func printRotation(w io.Writer) error {
	rr, err := accept.CrossCheckRotation(scenarioRotation())
	if err != nil {
		return err
	}
	fmt.Fprintln(w)
	fmt.Fprintln(w, "【场景 3】轮换交叉核对：旧门限 3（安全，linchpin=op-c） -> 新门限 2（{op-a,op-b} 可自凑）")
	fmt.Fprintf(w, "  旧策略状态: %s\n", rr.Old.Status)
	fmt.Fprintf(w, "  新策略状态: %s\n", rr.New.Status)
	fmt.Fprintf(w, "  新旧合取（过渡窗口）状态: %s\n", rr.Combined.Status)
	fmt.Fprintf(w, "  状态一致=%v 冲突结论一致=%v 最弱保证一致=%v\n",
		rr.StatusConsistent, rr.ConflictVerdictConsistent, rr.GuaranteeComparison.Equal)
	for _, f := range rr.Findings {
		fmt.Fprintf(w, "  - %s\n", f)
	}
	for _, p := range rr.Portability {
		fmt.Fprintf(w, "  见证可移植性[%s]: 新/旧策略下仍合法=%v (%s <> %s)\n",
			p.Source, p.LegalUnderOther, p.SignatureAKey, p.SignatureBKey)
	}
	return nil
}

func printReportHead(w io.Writer, r *accept.Report) {
	fmt.Fprintf(w, "  结论状态: %s\n", r.Status)
	fmt.Fprintf(w, "  必然诚实运营方 H = %s\n", fmtOps(r.NecessarilyHonest))
	fmt.Fprintf(w, "  规模统计: 成员=%d 运营方=%d 门限=%d 失信组=%d | 极小合法组 A=%d B=%d | 配对评估=%d\n",
		r.Stats.Members, r.Stats.Operators, r.Stats.Policies, r.Stats.CollusionGroups,
		r.Stats.MinimalSetsA, r.Stats.MinimalSetsB, r.Stats.PairsEvaluated)
	fmt.Fprintf(w, "  判定说明: %s\n", r.Decision)
	for _, warn := range r.Warnings {
		fmt.Fprintf(w, "  提示: %s\n", warn)
	}
}

func sigLine(s accept.SignatureSet) string {
	var b strings.Builder
	fmt.Fprintf(&b, "members=%s operators=%s", fmtMemberIDs(s.Members), fmtOps(s.OperatorIDs))
	for _, ps := range s.PolicySums {
		fmt.Fprintf(&b, " | policy %s%s sum=%d threshold=%d satisfied=%v",
			ps.PolicyID, versionTag(ps.Version), ps.WeightSum, ps.Threshold, ps.Satisfied)
	}
	return b.String()
}

func versionTag(v string) string {
	if v == "" {
		return ""
	}
	return "@" + v
}

func opStrings(ops []accept.OperatorID) []string {
	out := make([]string, len(ops))
	for i, o := range ops {
		out[i] = string(o)
	}
	return out
}

func fmtOps(ops []accept.OperatorID) string {
	return "[" + strings.Join(opStrings(ops), ", ") + "]"
}

func memberStrings(ids []accept.MemberID) []string {
	out := make([]string, len(ids))
	for i, id := range ids {
		out[i] = string(id)
	}
	return out
}

func fmtMemberIDs(ids []accept.MemberID) string {
	return "[" + strings.Join(memberStrings(ids), ", ") + "]"
}
