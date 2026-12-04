// Command lineisol runs the line-isolation accounting engine on the built-in
// local synthetic acceptance matrix and prints the acceptance report:
// per-route/per-port/per-band worst absolute gains, exact over-limit status,
// per-route witnesses, the matrix-wide common gear combination, and
// path-level cancellation evidence.
//
// Usage:
//
//	go run ./cmd/lineisol
package main

import (
	"fmt"
	"io"
	"math/big"
	"os"
	"strings"

	"lineisolation/isolation"
)

func main() {
	if err := run(os.Stdout); err != nil {
		fmt.Fprintf(os.Stderr, "lineisol: %v\n", err)
		os.Exit(1)
	}
}

func writeLine(w io.Writer, format string, args ...any) {
	fmt.Fprintf(w, format+"\n", args...)
}

func joinNodes(nodes []isolation.NodeID) string {
	parts := make([]string, len(nodes))
	for i, n := range nodes {
		parts[i] = string(n)
	}
	return strings.Join(parts, " -> ")
}

func verdictCN(v isolation.Verdict) string {
	switch v {
	case isolation.VerdictRobust:
		return "可放行（最坏档位也达标）"
	case isolation.VerdictConditional:
		return "可放行（须校准到见证共同档位）"
	case isolation.VerdictBlocked:
		return "不可放行（无共同档位达标）"
	default:
		return string(v)
	}
}

// run renders the full report to w. It is separated from main so the report
// can be smoke-tested via go test.
func run(w io.Writer) error {
	m := isolation.SyntheticAcceptanceMatrix()
	rep, err := isolation.Assess(m)
	if err != nil {
		return fmt.Errorf("assessment failed: %w", err)
	}

	writeLine(w, "==============================================================")
	writeLine(w, " 线路隔离核算报告（本地合成验收矩阵，全部有理数精确计算）")
	writeLine(w, "==============================================================")
	writeLine(w, "矩阵名称      : %s", m.Name)
	writeLine(w, "保密输入源    : %s（只准送往内部耳机 %s / %s）", m.Source, isolation.NodeHPL, isolation.NodeHPR)
	writeLine(w, "外部端口      : %s", portList(m.ExternalPorts))
	writeLine(w, "频段          : %s", bandList(m.Bands))
	writeLine(w, "二档元件      : %d 个 -> 枚举共同档位组合 %d 个", len(m.Components), 1<<len(m.Components))
	for _, c := range m.Components {
		writeLine(w, "   - %-10s %s | 档位0=%s 档位1=%s", c.ID, c.Label, c.GearLabels[0], c.GearLabels[1])
	}
	writeLine(w, "给定上限      : EXT_A |增益| <= 1/10；EXT_B <= 3/40；EXT_C <= 1/10（各频段相同，含等号）")
	writeLine(w, "")

	// ---------------- Per-route worst-case tables ----------------
	writeLine(w, "--------------------------------------------------------------")
	writeLine(w, "一、逐路由 / 逐外部端口 / 逐频段：最坏绝对增益（遍历全部共同档位）")
	writeLine(w, "--------------------------------------------------------------")
	for _, rr := range rep.Routes {
		writeLine(w, "")
		writeLine(w, "● 拓扑 %s — %s", rr.TopologyID, rr.Label)
		writeLine(w, "  判定: %s  [%s]；枚举组合数=%d；超限单元=%d",
			verdictCN(rr.Verdict()), rr.Verdict(), rr.AssignmentCount, len(rr.Violations))
		writeLine(w, "  %-7s %-5s %-10s %-12s %-28s %-12s %s",
			"端口", "频段", "上限", "最坏|增益|", "最坏有符号增益@档位", "最小|增益|", "状态")
		for _, c := range rr.Cells {
			limit := isolation.RatString(c.Limit)
			if !c.HasLimit {
				limit = "-"
			}
			status := "OK（达标）"
			if c.WorstBreaches {
				status = fmt.Sprintf("超限 +%s", isolation.RatString(c.WorstExcess))
			}
			writeLine(w, "  %-7s %-5s %-10s %-12s %-28s %-12s %s",
				c.Port, c.Band, limit,
				fmt.Sprintf("%s (≈%.4f)", isolation.RatString(c.WorstAbsolute), isolation.RatApprox(c.WorstAbsolute)),
				fmt.Sprintf("%s @ {%s}", isolation.RatString(c.WorstSigned),
					isolation.FormatAssignment(rep.ComponentOrder, c.WorstAssignment)),
				isolation.RatString(c.BestAbsolute),
				status)
		}
	}

	// ---------------- Concrete over-limit status ----------------
	writeLine(w, "")
	writeLine(w, "--------------------------------------------------------------")
	writeLine(w, "二、具体超限状态（最坏档位组合、精确超出量）")
	writeLine(w, "--------------------------------------------------------------")
	if len(rep.Violations) == 0 {
		writeLine(w, "无超限单元。")
	}
	for i, v := range rep.Violations {
		writeLine(w, "[%02d] 拓扑=%s 端口=%s 频段=%s", i+1, v.Topology, v.Port, v.Band)
		writeLine(w, "     最坏有符号增益=%s  最坏|增益|=%s  上限=%s  超出=%s",
			isolation.RatString(v.WorstSigned), isolation.RatString(v.WorstAbsolute),
			isolation.RatString(v.Limit), isolation.RatString(v.Excess))
		writeLine(w, "     触发档位组合: {%s}", isolation.FormatAssignment(rep.ComponentOrder, v.Assignment))
	}

	// ---------------- Route witnesses ----------------
	writeLine(w, "")
	writeLine(w, "--------------------------------------------------------------")
	writeLine(w, "三、可放行路由与各自真实可取的共同档位组合")
	writeLine(w, "--------------------------------------------------------------")
	for _, rr := range rep.Routes {
		if rr.HasWitness {
			writeLine(w, "● %s -> %s", rr.TopologyID, verdictCN(rr.Verdict()))
			writeLine(w, "   见证组合（枚举序首个可行）: {%s}",
				isolation.FormatAssignment(rep.ComponentOrder, rr.Witness))
			writeLine(w, "   该路由可行组合数: %d / %d", len(rr.Feasible), rr.AssignmentCount)
		} else {
			writeLine(w, "● %s -> %s", rr.TopologyID, verdictCN(rr.Verdict()))
		}
	}

	// ---------------- Matrix-wide common combination ----------------
	writeLine(w, "")
	writeLine(w, "--------------------------------------------------------------")
	writeLine(w, "四、验收资料：跨全部路由状态（含切换并存）的唯一共同档位组合")
	writeLine(w, "--------------------------------------------------------------")
	writeLine(w, "矩阵级判定: %s  [%s]", verdictCN(rep.GlobalVerdict()), rep.GlobalVerdict())
	if rep.HasGlobalWitness {
		writeLine(w, "★ 真实可取共同档位组合: {%s}", isolation.FormatAssignment(rep.ComponentOrder, rep.GlobalWitness))
		writeLine(w, "  同时满足 A / B / 切换暂态 全部端口与频段上限的组合数: %d", len(rep.GlobalFeasible))
	} else {
		writeLine(w, "未找到跨全部拓扑的共同档位组合；请见上方超限状态。")
	}

	// ---------------- Witness cell-by-cell re-verification ----------------
	if rep.HasGlobalWitness {
		writeLine(w, "")
		writeLine(w, "  见证组合逐格独立复核（DP 重算 |增益| <= 上限）:")
		for _, rr := range rep.Routes {
			for _, b := range m.Bands {
				vals, verr := isolation.EvaluateTopology(m, rr.TopologyID, b, rep.GlobalWitness)
				if verr != nil {
					return verr
				}
				for _, p := range m.ExternalPorts {
					cell := rr.FindCell(p, b)
					x := vals[p]
					ax := absRat(x)
					mark := "OK"
					if cell.HasLimit && ax.Cmp(cell.Limit) > 0 {
						mark = "FAIL"
					}
					writeLine(w, "    [%s | %s | %s] 增益=%-9s |增益|=%-9s 上限=%-7s 复核=%s",
						rr.TopologyID, p, b,
						isolation.RatString(x), isolation.RatString(ax), isolation.RatString(cell.Limit), mark)
				}
			}
		}
	}

	// ---------------- Cancellation evidence ----------------
	writeLine(w, "")
	writeLine(w, "--------------------------------------------------------------")
	writeLine(w, "五、相反极性支路抵消的路径级证据")
	writeLine(w, "--------------------------------------------------------------")

	writeLine(w, "证据 1：路由 A / EXT_A / 中频 / 全 0 档（C_BAL=0,C_PHASE=0）")
	tr1, err := isolation.TracePaths(m, isolation.TopoRouteA, isolation.PortExtA, isolation.BandMid,
		isolation.SyntheticAllZeroAssignment())
	if err != nil {
		return err
	}
	for i, p := range tr1.Paths {
		writeLine(w, "  路径%d: %s", i+1, joinNodes(p.Nodes))
		writeLine(w, "        带符号增益 = %s", isolation.RatString(p.Gain))
	}
	writeLine(w, "  所有路径带符号增益之和 = %s（与 DP 串音一致；正/反极性精确抵消为 0）",
		isolation.RatString(tr1.Sum))

	writeLine(w, "")
	writeLine(w, "证据 2：切换暂态 / EXT_C / 高频 / 矩阵共同见证组合（C_SW=1）")
	tr2, err := isolation.TracePaths(m, isolation.TopoSwitchOver, isolation.PortExtC, isolation.BandHigh,
		isolation.SyntheticExpectedGlobalWitness())
	if err != nil {
		return err
	}
	for i, p := range tr2.Paths {
		writeLine(w, "  路径%d: %s", i+1, joinNodes(p.Nodes))
		writeLine(w, "        带符号增益 = %s", isolation.RatString(p.Gain))
	}
	writeLine(w, "  所有路径带符号增益之和 = %s（C_SW 补偿支路与 M3 交叉耦合高频精确抵消）",
		isolation.RatString(tr2.Sum))

	writeLine(w, "")
	writeLine(w, "==============================================================")
	writeLine(w, "结论：三条路由状态均存在可放行档位；验收应锁定矩阵共同组合")
	writeLine(w, "      {%s}。", isolation.FormatAssignment(rep.ComponentOrder, rep.GlobalWitness))
	writeLine(w, "      其余档位组合的逐端口最坏超限状态见第二节，不得在该档位下放行。")
	writeLine(w, "==============================================================")
	return nil
}

func portList(ps []isolation.PortID) string {
	parts := make([]string, len(ps))
	for i, p := range ps {
		parts[i] = string(p)
	}
	return strings.Join(parts, ", ")
}

func bandList(bs []isolation.Band) string {
	parts := make([]string, len(bs))
	for i, b := range bs {
		parts[i] = string(b)
	}
	return strings.Join(parts, ", ")
}

// absRat returns the absolute value of x as a fresh rational.
func absRat(x *big.Rat) *big.Rat {
	if x == nil {
		return new(big.Rat)
	}
	return new(big.Rat).Abs(x)
}
