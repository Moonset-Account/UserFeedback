// Package sourceverify 实现混音录音的同源核验。
//
// 每帧的处理顺序严格固定为：
//
//  1. 线性混合：mix = Weight.A*chA + Weight.B*chB
//  2. 施加两路共用的当前增益档：pre = mix * gains[gear]
//  3. 换档判断（数字限幅之前）：用连续域的 |pre| 与阈值比较，
//     连续超过阈值的帧数达到规则要求才允许降档；降档后在最短保持
//     时长内禁止再次降档；已经处于最低档时保持不变。
//  4. 数字限幅与量化：把连续值 pre 取整（四舍五入、半数远离零），
//     再饱和到设备整数取值区间。
//
// 当连续值 pre 严格落在整数区间之外时，该帧被标记为“必定限幅”。
// 导出样点可能缺失，缺失帧不参与观测值比较，但其增益换档状态照常推进。
package sourceverify

import (
	"errors"
	"math"
)

// Missing 标记导出混音样点中的缺失位置。
// 若设备本身允许该整数值，调用方需要把缺失信息单独编码（例如对观测
// 切片做平移），本包约定以 int64 的最小值作为缺失哨兵。
const Missing = math.MinInt64

// Weight 是一组候选混音权重，分别作用于第一路、第二路原始采样。
type Weight struct {
	A float64
	B float64
}

// ScalarWeights 为只给出单一权重 w 的场景生成候选列表，
// 即混合式 mix = w*(chA + chB)。
func ScalarWeights(ws ...float64) []Weight {
	out := make([]Weight, len(ws))
	for i, w := range ws {
		out[i] = Weight{A: w, B: w}
	}
	return out
}

// GearSpec 描述一个增益档：Index 为档位编号，Gain 为线性增益。
// 档位按增益从高到低排列，降档即向列表后方移动。
type GearSpec struct {
	Index int
	Gain  float64
}

// ShiftRule 是该设备的自动增益换档规则。
type ShiftRule struct {
	// Gears 按增益从高到低排列的全部档位。
	Gears []GearSpec
	// Threshold：连续域下，|增益后样点| 严格超过该值才算超阈值。
	Threshold float64
	// FramesOver：连续多少帧超阈值才允许降一档。
	FramesOver int
	// MinHoldFrames：每次降档后必须保持的最短帧数，保持期内不再降档。
	MinHoldFrames int
}

// DeviceSpec 描述混音设备的整数样点取值区间与换档规则。
type DeviceSpec struct {
	// MinSample、MaxSample 是限幅后的整数闭区间端点。
	MinSample int64
	MaxSample int64
	Rule      ShiftRule
}

// FrameTrace 是单个候选（权重 + 起始档）在某一帧的完整推演轨迹。
type FrameTrace struct {
	Frame        int
	GearIndex    int
	Gain         float64
	Mixed        float64
	PreClip      float64
	Predicted    int64
	CertainClip  bool
	ShiftedDown  bool
	OverCount    int
	FramesSince  int
	Observed     int64
	ObservedMiss bool
}

// Explanation 是一组能够解释完整摘录的候选。
type Explanation struct {
	WeightIndex    int
	StartGearIndex int
	CertainClipAt  []int
	Trace          []FrameTrace
}

// RejectedCandidate 记录某个候选在首次失配帧上的预测信息。
type RejectedCandidate struct {
	WeightIndex    int
	StartGearIndex int
	Frame          int
	Predicted      int64
	Observed       int64
	PreClip        float64
}

// RejectionFrame 是“第一次所有候选均被排除”的采样位置。
type RejectionFrame struct {
	Frame      int
	Observed   int64
	Candidates []RejectedCandidate
}

// Report 是核验结果。
//
// Explained 为 true 时，Explanations 列出全部可以解释完整摘录的
// （权重, 起始档）组合；为 false 时，Rejection 给出第一次所有候选
// 均被排除的采样位置，以及每个候选在该帧（或其更早的失配帧）上的预测值。
type Report struct {
	Explained    bool
	Explanations []Explanation
	Rejection    *RejectionFrame
}

type simState struct {
	gear        int
	overCount   int
	sinceShift  int
	shiftedOnce bool
}

type candKey struct {
	weightIndex int
	startGear   int
}

type alive struct {
	key   candKey
	state simState
	trace []FrameTrace
	clips []int
}

// Verify 对两路原始采样与导出的混音整数样点做同源核验。
//
// chA、chB 长度必须相等；observed 可以更短（摘录前缀），也可以等长，
// 其中值为 Missing 的元素表示该帧样点缺失。起始档 startGearIndexes
// 取自设备规则 Gears 的 Index 字段。
func Verify(chA, chB []float64, observed []int64, weights []Weight,
	startGearIndexes []int, device DeviceSpec) (*Report, error) {
	if err := validateInputs(chA, chB, observed, weights, startGearIndexes, device); err != nil {
		return nil, err
	}

	var candidates []alive
	gearByIndex := make(map[int]int, len(device.Rule.Gears))
	for pos, g := range device.Rule.Gears {
		gearByIndex[g.Index] = pos
	}
	for wi := range weights {
		for _, start := range startGearIndexes {
			candidates = append(candidates, alive{
				key:   candKey{weightIndex: wi, startGear: start},
				state: simState{gear: gearByIndex[start]},
			})
		}
	}

	rejectedAt := make(map[candKey]RejectedCandidate)

	for frame := 0; frame < len(chA); frame++ {
		var obs int64
		missing := true
		if frame < len(observed) {
			obs = observed[frame]
			missing = obs == Missing
		}

		for ci := range candidates {
			c := &candidates[ci]
			if _, dead := rejectedAt[c.key]; dead {
				continue
			}

			tr := step(chA[frame], chB[frame], weights[c.key.weightIndex],
				device, &c.state, frame)
			tr.Observed = obs
			tr.ObservedMiss = missing
			c.trace = append(c.trace, tr)
			if tr.CertainClip {
				c.clips = append(c.clips, frame)
			}

			if !missing && tr.Predicted != obs {
				rejectedAt[c.key] = RejectedCandidate{
					WeightIndex:    c.key.weightIndex,
					StartGearIndex: c.key.startGear,
					Frame:          frame,
					Predicted:      tr.Predicted,
					Observed:       obs,
					PreClip:        tr.PreClip,
				}
			}
		}

		if len(rejectedAt) == len(candidates) {
			return buildRejection(frame, candidates, rejectedAt), nil
		}
	}

	report := &Report{Explained: true}
	for _, c := range candidates {
		if _, dead := rejectedAt[c.key]; dead {
			continue
		}
		report.Explanations = append(report.Explanations, Explanation{
			WeightIndex:    c.key.weightIndex,
			StartGearIndex: c.key.startGear,
			CertainClipAt:  c.clips,
			Trace:          c.trace,
		})
	}
	return report, nil
}

// Simulate 推演单个（权重, 起始档）候选在整段原始采样上的逐帧轨迹，
// 不与任何观测值比较，便于单独检验换档与限幅行为。
func Simulate(chA, chB []float64, w Weight, startGearIndex int,
	device DeviceSpec) ([]FrameTrace, error) {
	if err := validateInputs(chA, chB, nil, []Weight{w}, []int{startGearIndex}, device); err != nil {
		return nil, err
	}
	pos := 0
	for i, g := range device.Rule.Gears {
		if g.Index == startGearIndex {
			pos = i
			break
		}
	}
	state := simState{gear: pos}
	trace := make([]FrameTrace, 0, len(chA))
	for frame := 0; frame < len(chA); frame++ {
		trace = append(trace, step(chA[frame], chB[frame], w, device, &state, frame))
	}
	return trace, nil
}

func step(a, b float64, w Weight, device DeviceSpec, st *simState, frame int) FrameTrace {
	rule := device.Rule
	gain := rule.Gears[st.gear].Gain
	mixed := w.A*a + w.B*b
	pre := mixed * gain

	pred, certain := quantizeAndClip(pre, device.MinSample, device.MaxSample)

	tr := FrameTrace{
		Frame:       frame,
		GearIndex:   rule.Gears[st.gear].Index,
		Gain:        gain,
		Mixed:       mixed,
		PreClip:     pre,
		Predicted:   pred,
		CertainClip: certain,
		OverCount:   st.overCount,
		FramesSince: st.sinceShift,
	}

	// 换档判断发生在数字限幅之后的输出之前，依据连续域幅值。
	if math.Abs(pre) > rule.Threshold {
		st.overCount++
	} else {
		st.overCount = 0
	}
	tr.OverCount = st.overCount

	holdOK := !st.shiftedOnce || st.sinceShift >= rule.MinHoldFrames
	if st.overCount >= rule.FramesOver && holdOK && st.gear < len(rule.Gears)-1 {
		st.gear++
		st.overCount = 0
		st.sinceShift = 0
		st.shiftedOnce = true
		tr.ShiftedDown = true
	}

	if st.shiftedOnce {
		st.sinceShift++
	}
	tr.FramesSince = st.sinceShift
	return tr
}

func quantizeAndClip(v float64, minV, maxV int64) (int64, bool) {
	// 连续值严格落在整数闭区间之外 => 必定限幅。
	certain := v < float64(minV) || v > float64(maxV)
	r := math.Round(v)
	if r > float64(maxV) {
		return maxV, certain
	}
	if r < float64(minV) {
		return minV, certain
	}
	return int64(r), certain
}

func buildRejection(frame int, candidates []alive,
	rejectedAt map[candKey]RejectedCandidate) *Report {
	rj := &RejectionFrame{Frame: frame, Observed: Missing}
	for _, c := range candidates {
		if r, ok := rejectedAt[c.key]; ok && r.Frame == frame {
			rj.Observed = r.Observed
			break
		}
	}
	for _, c := range candidates {
		rj.Candidates = append(rj.Candidates, rejectedAt[c.key])
	}
	return &Report{Explained: false, Rejection: rj}
}

func validateInputs(chA, chB []float64, observed []int64, weights []Weight,
	startGearIndexes []int, device DeviceSpec) error {
	if len(chA) == 0 {
		return errors.New("sourceverify: 原始采样不能为空")
	}
	if len(chA) != len(chB) {
		return errors.New("sourceverify: 两路原始采样长度不一致")
	}
	if len(observed) > len(chA) {
		return errors.New("sourceverify: 观测样点长度不能超过原始采样")
	}
	if len(weights) == 0 {
		return errors.New("sourceverify: 至少需要一个候选权重")
	}
	if len(startGearIndexes) == 0 {
		return errors.New("sourceverify: 至少需要一个起始增益档")
	}
	rule := device.Rule
	if len(rule.Gears) == 0 {
		return errors.New("sourceverify: 换档规则缺少增益档")
	}
	if device.MinSample >= device.MaxSample {
		return errors.New("sourceverify: 整数样点区间非法")
	}
	// 允许 +Inf 阈值，表示该设备不启用自动换档；拒绝 NaN、负值与 -Inf。
	if math.IsNaN(rule.Threshold) || rule.Threshold < 0 || math.IsInf(rule.Threshold, -1) {
		return errors.New("sourceverify: 阈值必须是非负有限值或 +Inf")
	}
	if rule.FramesOver < 1 {
		return errors.New("sourceverify: FramesOver 必须 >= 1")
	}
	if rule.MinHoldFrames < 1 {
		return errors.New("sourceverify: MinHoldFrames 必须 >= 1")
	}
	indexes := map[int]bool{}
	prev := math.Inf(1)
	for _, g := range rule.Gears {
		if !(g.Gain > 0) || math.IsNaN(g.Gain) || math.IsInf(g.Gain, 0) {
			return errors.New("sourceverify: 增益必须是正的有限值")
		}
		if g.Gain >= prev {
			return errors.New("sourceverify: 增益档必须严格从高到低排列")
		}
		prev = g.Gain
		if indexes[g.Index] {
			return errors.New("sourceverify: 增益档编号重复")
		}
		indexes[g.Index] = true
	}
	for _, s := range startGearIndexes {
		if !indexes[s] {
			return errors.New("sourceverify: 起始增益档编号不存在")
		}
	}
	for _, w := range weights {
		if math.IsNaN(w.A) || math.IsInf(w.A, 0) || math.IsNaN(w.B) || math.IsInf(w.B, 0) {
			return errors.New("sourceverify: 候选权重必须是有限值")
		}
	}
	for i, v := range chA {
		if math.IsNaN(v) || math.IsInf(v, 0) || math.IsNaN(chB[i]) || math.IsInf(chB[i], 0) {
			return errors.New("sourceverify: 原始采样必须是有限值")
		}
	}
	return nil
}
