// Command seamcheck runs offline seam-feasibility analyses for two segments of
// adaptive differential code.
//
// With no arguments it runs a built-in, fully synthetic forensic storyline
// (hand-computed IMA ADPCM vectors plus an unknown-index discontinuity demo).
// With -case path.json it loads a JSON case described in the repository README
// and prints the feasible seam intervals and, when an "added" evidence list
// is present, the exclusion attribution.
//
// It uses only the Go standard library and the local adpcmseam package; no
// network access or third-party dependencies are involved.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"text/tabwriter"

	"adpcmseam"
)

// jsonCase is the on-disk case format. Rule is currently only "ima" (the
// canonical default); custom tables are supported through the Go API.
type jsonCase struct {
	Rule      string              `json:"rule"`
	First     adpcmseam.Segment   `json:"first"`
	Second    adpcmseam.Segment   `json:"second"`
	Start     adpcmseam.StartSpec `json:"start"`
	Witnesses []adpcmseam.Witness `json:"witnesses"`
	Added     []adpcmseam.Witness `json:"added"`
}

func main() {
	os.Exit(run(os.Args[1:], os.Stdout))
}

// run executes the CLI and returns a process exit code. It is split from main
// so the command can be exercised by tests without spawning a subprocess.
func run(args []string, out io.Writer) int {
	fs := flag.NewFlagSet("seamcheck", flag.ContinueOnError)
	fs.SetOutput(out)
	casePath := fs.String("case", "", "path to a JSON case file; if empty, run the built-in synthetic demo")
	if err := fs.Parse(args); err != nil {
		if err == flag.ErrHelp {
			return 0
		}
		return 2
	}
	if *casePath != "" {
		return runCaseFile(*casePath, out)
	}
	return runDemo(out)
}

func runCaseFile(path string, out io.Writer) int {
	data, err := os.ReadFile(path)
	if err != nil {
		fmt.Fprintf(out, "读取 case 文件失败 %s: %v\n", path, err)
		return 1
	}
	var cj jsonCase
	if err := json.Unmarshal(data, &cj); err != nil {
		fmt.Fprintf(out, "解析 case JSON 失败: %v\n", err)
		return 1
	}

	req := adpcmseam.Request{
		Rule:      adpcmseam.DefaultRule(),
		First:     cj.First,
		Second:    cj.Second,
		Start:     cj.Start,
		Witnesses: cj.Witnesses,
	}

	fmt.Fprintf(out, "=== seamcheck case: %s ===\n", path)
	if len(cj.Added) > 0 {
		after, ex, err := adpcmseam.ExplainAdditions(req, cj.Added)
		if err != nil {
			fmt.Fprintf(out, "分析失败: %v\n", err)
			return 1
		}
		printReport(out, after)
		fmt.Fprint(out, ex.Text())
		return 0
	}
	rep, err := adpcmseam.Analyze(req)
	if err != nil {
		fmt.Fprintf(out, "分析失败: %v\n", err)
		return 1
	}
	printReport(out, rep)
	return 0
}

// printReport renders the feasible seam intervals as a table.
func printReport(out io.Writer, rep *adpcmseam.Report) {
	if rep == nil {
		fmt.Fprintln(out, "（无报告）")
		return
	}
	fmt.Fprintf(out, "规则: 4-bit IMA/DVI ADPCM；步长表 %d 项；采样饱和 [%d,%d]；索引截断 [%d,%d]\n",
		len(rep.Rule.StepTable), rep.Rule.SampleMin, rep.Rule.SampleMax, rep.Rule.IndexMin, rep.Rule.IndexMax)
	fmt.Fprintf(out, "时间线: 第一段 %d 个码（接缝位于位置 %d），第二段 %d 个码，共 %d 个码；旁证 %d 条\n",
		rep.SeamAt, rep.SeamAt, rep.TotalCodes-rep.SeamAt, rep.TotalCodes, len(rep.Witnesses))
	for _, w := range rep.Witnesses {
		note := ""
		if w.Note != "" {
			note = "  " + w.Note
		}
		fmt.Fprintf(out, "  旁证 %-18s @At=%-3d 观测采样 %d ± %d%s\n", w.ID, w.At, w.Value, w.Error, note)
	}
	fmt.Fprintf(out, "可行接缝区间: %d 个区间，共 %d 个具体 (sample,index) 接缝状态\n",
		len(rep.Ranges), rep.CountSeamStates())
	if len(rep.Ranges) == 0 {
		fmt.Fprintln(out, "结论: 不存在同时满足起始范围与全部旁证的连续解码接缝。")
		return
	}
	tw := tabwriter.NewWriter(out, 0, 0, 2, ' ', 0)
	fmt.Fprintln(tw, "SEAM_INDEX\tSAMPLE_LO\tSAMPLE_HI\tPOINTS\tWITNESS_START(sample,index)\tWITNESS_SEAM(sample,index)\tSTART_SAMPLE_RANGE")
	for _, rg := range rep.Ranges {
		points := int64(rg.SampleHi) - int64(rg.SampleLo) + 1
		fmt.Fprintf(tw, "%d\t%d\t%d\t%d\t(%d,%d)\t(%d,%d)\t[%d,%d]\n",
			rg.Index, rg.SampleLo, rg.SampleHi, points,
			rg.Witness.Sample, rg.Witness.Index,
			rg.Seam.Sample, rg.Seam.Index,
			rg.StartLo, rg.StartHi)
	}
	tw.Flush()
	fmt.Fprintln(out, "每个区间的代表起点均可重放两段并满足全部旁证；")
	fmt.Fprintln(out, "任意区间内的具体接缝点可用 Report.WitnessForSeam / EachSeamState 逐条关联起点。")
}

// runDemo executes the offline synthetic storyline. All numbers are produced
// by the local decoder/analyzer; no external data or network is used.
func runDemo(out io.Writer) int {
	r := adpcmseam.DefaultRule()

	fmt.Fprintln(out, "==============================================================")
	fmt.Fprintln(out, " 合成证物演示：两段自适应差分码在声称接缝处的连续解码鉴定")
	fmt.Fprintln(out, " 规则: 规范 IMA/DVI ADPCM（先按当前索引更新采样并饱和，")
	fmt.Fprintln(out, "       再按 16 项索引表更新步长索引并截断到 [0,88]）")
	fmt.Fprintln(out, "==============================================================")

	// ---- 场景一：起始索引已知，基础旁证成立，新增矛盾旁证排除接缝 ----
	idx0 := 0
	base := adpcmseam.Request{
		Rule:   r,
		First:  adpcmseam.Segment{Name: "exhibit-A（接缝前段）", Codes: []int{12}},
		Second: adpcmseam.Segment{Name: "exhibit-B（接缝后段）", Codes: []int{4}},
		Start:  adpcmseam.StartSpec{SampleLo: -2, SampleHi: 2, Index: &idx0},
		Witnesses: []adpcmseam.Witness{
			{ID: "w-seam", At: 1, Value: -7, Error: 2, Note: "接缝采样旁证（带误差）"},
			{ID: "w-post-1", At: 2, Value: 3, Error: 2, Note: "接缝后首个采样旁证（带误差）"},
		},
	}
	fmt.Fprintln(out, "\n[场景一] 已知起始索引=0；手工向量: 码12(offset=-7, index 0->2)，码4@index2(offset=+10, index 2->4)")
	rep, err := adpcmseam.Analyze(base)
	if err != nil {
		fmt.Fprintf(out, "基础分析失败: %v\n", err)
		return 1
	}
	printReport(out, rep)

	added := []adpcmseam.Witness{
		{ID: "w-new-post", At: 2, Value: 100, Error: 1, Note: "新取得的接缝后高精度旁证"},
	}
	fmt.Fprintln(out, "\n[场景一·新增旁证] 加入 w-new-post: At=2 观测采样 100±1（原路径该位置只可能在 [1,5]）")
	after, ex, err := adpcmseam.ExplainAdditions(base, added)
	if err != nil {
		fmt.Fprintf(out, "排除分析失败: %v\n", err)
		return 1
	}
	printReport(out, after)
	fmt.Fprint(out, ex.Text())

	// ---- 场景二：起始索引缺省，饱和/分叉导致不连续可行区间 ----
	fmt.Fprintln(out, "\n[场景二] 起始采样范围 [-2,2]，可选索引缺省（枚举 0..88）；")
	fmt.Fprintln(out, "         第一段码 12 对不同起始索引产生差异巨大的偏移，部分轨迹饱和到 -32768。")
	openReq := adpcmseam.Request{
		Rule:   r,
		First:  adpcmseam.Segment{Name: "A", Codes: []int{12}},
		Second: adpcmseam.Segment{Name: "B", Codes: []int{4}},
		Start:  adpcmseam.StartSpec{SampleLo: -2, SampleHi: 2},
		Witnesses: []adpcmseam.Witness{
			{ID: "w-coarse-seam", At: 1, Value: -16000, Error: 16768, Note: "粗误差接缝旁证，覆盖全部候选"},
		},
	}
	openRep, err := adpcmseam.Analyze(openReq)
	if err != nil {
		fmt.Fprintf(out, "开放索引分析失败: %v\n", err)
		return 1
	}
	printReport(out, openRep)
	fmt.Fprintln(out, "  关键不连续区间（同一接缝索引 88 下保留的两个分离片段）:")
	for _, rg := range openRep.Ranges {
		if rg.Index == 88 && (rg.SampleLo == -32768 || rg.SampleLo == -30473) {
			fmt.Fprintf(out, "    index=%d sample=[%d,%d] 代表起点=(sample=%d,index=%d)\n",
				rg.Index, rg.SampleLo, rg.SampleHi, rg.Witness.Sample, rg.Witness.Index)
		}
	}

	fmt.Fprintln(out, "\n演示结束：以上全部数据均为本地合成，未访问任何外部系统。")
	return 0
}
