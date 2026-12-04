package sourceverify

import (
	"math"
	"testing"
)

func defaultDevice() DeviceSpec {
	return DeviceSpec{
		MinSample: -32768,
		MaxSample: 32767,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 10}, {Index: 1, Gain: 1}},
			Threshold:     10000,
			FramesOver:    3,
			MinHoldFrames: 2,
		},
	}
}

// 正常场景：w=1 完整解释摘录，w=0.25 在第 0 帧即被排除。
func TestVerifyBasicExplanation(t *testing.T) {
	dev := defaultDevice()
	chA := []float64{1, 2, -1, 0, 4}
	chB := []float64{0, 1, 1, 2, 0}
	obs := []int64{10, 30, 0, 20, 40} // 增益 10，本段不触发换档

	rep, err := Verify(chA, chB, obs, ScalarWeights(1, 0.25), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained || rep.Rejection != nil {
		t.Fatalf("应当可解释，实际 Explained=%v", rep.Explained)
	}
	if len(rep.Explanations) != 1 {
		t.Fatalf("应只剩 1 个解释，实际 %d", len(rep.Explanations))
	}
	ex := rep.Explanations[0]
	if ex.WeightIndex != 0 || ex.StartGearIndex != 0 {
		t.Fatalf("存活候选错误: weight=%d start=%d", ex.WeightIndex, ex.StartGearIndex)
	}
	if len(ex.CertainClipAt) != 0 {
		t.Fatalf("本段不应有必定限幅，实际 %v", ex.CertainClipAt)
	}
	if len(ex.Trace) != 5 || ex.Trace[4].Predicted != 40 {
		t.Fatalf("逐帧轨迹异常: %+v", ex.Trace)
	}
}

// 无法解释：第一次所有候选均被排除的位置与各候选预测值。
func TestVerifyRejectionFrameAndPredictions(t *testing.T) {
	dev := defaultDevice()
	chA := []float64{1, 2}
	chB := []float64{1, 0}
	obs := []int64{7, 2} // 第 0 帧两个候选均不匹配，第 1 帧不再需要

	rep, err := Verify(chA, chB, obs, ScalarWeights(1, 0.5), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if rep.Explained || rep.Rejection == nil {
		t.Fatalf("应当无法解释")
	}
	rj := rep.Rejection
	if rj.Frame != 0 || rj.Observed != 7 {
		t.Fatalf("首次全排除位置错误: frame=%d obs=%d", rj.Frame, rj.Observed)
	}
	if len(rj.Candidates) != 2 {
		t.Fatalf("应记录 2 个候选，实际 %d", len(rj.Candidates))
	}
	// 增益 10：w=1 -> round(2*10)=20；w=0.5 -> round(1*10)=10
	want := map[int]int64{0: 20, 1: 10}
	for _, c := range rj.Candidates {
		if c.Frame != 0 || c.Observed != 7 {
			t.Fatalf("候选记录帧信息错误: %+v", c)
		}
		if c.Predicted != want[c.WeightIndex] {
			t.Fatalf("权重 %d 预测值错误: got %d want %d (pre=%v)",
				c.WeightIndex, c.Predicted, want[c.WeightIndex], c.PreClip)
		}
	}
}

// 必定限幅：连续值严格越过区间端点才算；恰好等于端点不算。
func TestCertainClipBoundary(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -2,
		MaxSample: 2,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 1}},
			Threshold:     math.Inf(1),
			FramesOver:    1,
			MinHoldFrames: 1,
		},
	}
	chA := []float64{2.4, -2.6, 2.0, -2.0, 1.4}
	chB := make([]float64, 5)
	obs := []int64{2, -2, 2, -2, 1}

	rep, err := Verify(chA, chB, obs, ScalarWeights(1), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained {
		t.Fatalf("限幅后观测值应当全部匹配")
	}
	got := rep.Explanations[0].CertainClipAt
	want := []int{0, 1}
	if len(got) != len(want) {
		t.Fatalf("必定限幅帧错误: got %v want %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("必定限幅帧错误: got %v want %v", got, want)
		}
	}
	if rep.Explanations[0].Trace[2].CertainClip {
		t.Fatalf("端点相等帧不应标记为必定限幅")
	}
}

// 换档交错：连续超阈值计数、降档后最短保持、最低档不再降。
func TestShiftDownWithHoldAndLowestGear(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -100,
		MaxSample: 100,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 2}, {Index: 1, Gain: 1.2}, {Index: 2, Gain: 1}},
			Threshold:     5,
			FramesOver:    2,
			MinHoldFrames: 3,
		},
	}
	chA := []float64{6, 6, 6, 6, 6, 6}
	chB := make([]float64, 6)

	trace, err := Simulate(chA, chB, Weight{A: 1, B: 0}, 0, dev)
	if err != nil {
		t.Fatalf("Simulate 返回错误: %v", err)
	}
	// 保持 3 帧：档 1 在帧 2/3/4 生效，帧 4 决策才允许第二次降档。
	wantGear := []int{0, 0, 1, 1, 1, 2}
	wantShift := []bool{false, true, false, false, true, false}
	wantPre := []float64{12, 12, 7.2, 7.2, 7.2, 6}
	wantSince := []int{0, 1, 2, 3, 1, 2}
	for i, tr := range trace {
		if tr.GearIndex != wantGear[i] {
			t.Errorf("帧 %d 档位错误: got %d want %d", i, tr.GearIndex, wantGear[i])
		}
		if tr.ShiftedDown != wantShift[i] {
			t.Errorf("帧 %d 降档标记错误: got %v want %v", i, tr.ShiftedDown, wantShift[i])
		}
		if math.Abs(tr.PreClip-wantPre[i]) > 1e-12 {
			t.Errorf("帧 %d 限幅前值错误: got %v want %v", i, tr.PreClip, wantPre[i])
		}
		if tr.FramesSince != wantSince[i] {
			t.Errorf("帧 %d 保持计数错误: got %d want %d", i, tr.FramesSince, wantSince[i])
		}
	}
	// 限幅判断发生在换档之后：降档帧输出仍按旧增益量化。
	if trace[1].Predicted != 12 || trace[4].Predicted != 7 || trace[5].Predicted != 6 {
		t.Fatalf("降档帧量化值错误: %d, %d, %d",
			trace[1].Predicted, trace[4].Predicted, trace[5].Predicted)
	}
}

// 缺失样点：不参与比较，但增益状态照常推进；观测短于原始采样时尾部按缺失处理。
func TestMissingSamplesAdvanceState(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -100,
		MaxSample: 100,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 10}, {Index: 1, Gain: 1}},
			Threshold:     5,
			FramesOver:    1,
			MinHoldFrames: 1,
		},
	}
	chA := []float64{1, 1, 1}
	chB := make([]float64, 3)
	obs := []int64{10, Missing} // 长度短于原始采样，第 2 帧也视为缺失

	rep, err := Verify(chA, chB, obs, ScalarWeights(1), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained {
		t.Fatalf("含缺失帧仍应可解释")
	}
	tr := rep.Explanations[0].Trace
	if len(tr) != 3 {
		t.Fatalf("轨迹应覆盖全部原始帧，实际 %d", len(tr))
	}
	if !tr[0].ShiftedDown || tr[0].GearIndex != 0 || tr[1].GearIndex != 1 {
		t.Fatalf("缺失帧未正确推进换档状态: %+v", tr)
	}
	if !tr[1].ObservedMiss || !tr[2].ObservedMiss {
		t.Fatalf("缺失标记错误")
	}
	if tr[1].Predicted != 1 { // 降档后增益 1
		t.Fatalf("降档后预测值错误: %d", tr[1].Predicted)
	}
}

// 起始增益档不同时，只有与观测相符的起始状态存活。
func TestStartGearDiscrimination(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -100,
		MaxSample: 100,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 10, Gain: 2}, {Index: 20, Gain: 1}},
			Threshold:     1000,
			FramesOver:    1,
			MinHoldFrames: 1,
		},
	}
	chA := []float64{5}
	chB := []float64{0}
	obs := []int64{10}

	rep, err := Verify(chA, chB, obs, ScalarWeights(1), []int{10, 20}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained || len(rep.Explanations) != 1 {
		t.Fatalf("应恰有 1 个解释，实际 %d", len(rep.Explanations))
	}
	if rep.Explanations[0].StartGearIndex != 10 {
		t.Fatalf("存活起始档错误: %d", rep.Explanations[0].StartGearIndex)
	}
}

// 阈值是严格大于：恰好等于阈值不计数。
func TestThresholdIsStrict(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -100,
		MaxSample: 100,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 1}, {Index: 1, Gain: 0.5}},
			Threshold:     10,
			FramesOver:    1,
			MinHoldFrames: 1,
		},
	}
	chA := []float64{10, 10.1}
	chB := []float64{0, 0}
	trace, err := Simulate(chA, chB, Weight{A: 1, B: 0}, 0, dev)
	if err != nil {
		t.Fatalf("Simulate 返回错误: %v", err)
	}
	if trace[0].OverCount != 0 || trace[0].ShiftedDown {
		t.Fatalf("恰好等于阈值不应触发降档: %+v", trace[0])
	}
	if trace[1].OverCount != 1 || !trace[1].ShiftedDown {
		t.Fatalf("严格超过阈值应触发降档: %+v", trace[1])
	}
	if trace[1].Predicted != 10 { // round(10.1)，降档判断之后才限幅
		t.Fatalf("降档帧输出应按换档前增益量化: %d", trace[1].Predicted)
	}
}

// 取整规则：半数远离零，正负对称。
func TestRoundHalfAwayFromZero(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -100,
		MaxSample: 100,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 1}},
			Threshold:     math.Inf(1),
			FramesOver:    1,
			MinHoldFrames: 1,
		},
	}
	chA := []float64{0.5, -0.5, 2.5, -2.5}
	chB := make([]float64, 4)
	obs := []int64{1, -1, 3, -3}
	rep, err := Verify(chA, chB, obs, ScalarWeights(1), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained {
		t.Fatalf("半数远离零取整应全部匹配")
	}
	for i, tr := range rep.Explanations[0].Trace {
		if tr.Predicted != obs[i] {
			t.Errorf("帧 %d 取整错误: got %d want %d", i, tr.Predicted, obs[i])
		}
	}
}

// 多个（权重, 起始档）组合可同时解释完整摘录。
func TestMultipleExplanations(t *testing.T) {
	dev := defaultDevice()
	chA := []float64{1, 2, 3}
	chB := []float64{0, 0, 0}
	obs := []int64{10, 20, 30}
	weights := []Weight{{A: 1, B: 0}, {A: 1, B: 5}} // chB 全零，两权重等价

	rep, err := Verify(chA, chB, obs, weights, []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained || len(rep.Explanations) != 2 {
		t.Fatalf("应有 2 个等价解释，实际 %d", len(rep.Explanations))
	}
}

// 限幅帧同时缺失：仍要在必定限幅列表中标出，且不因缺失而跳过状态推进。
func TestClipOnMissingFrame(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -2,
		MaxSample: 2,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 1}},
			Threshold:     math.Inf(1),
			FramesOver:    1,
			MinHoldFrames: 1,
		},
	}
	chA := []float64{5, 1}
	chB := []float64{0, 0}
	obs := []int64{Missing, 1}

	rep, err := Verify(chA, chB, obs, ScalarWeights(1), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained {
		t.Fatalf("缺失帧不应导致排除")
	}
	clips := rep.Explanations[0].CertainClipAt
	if len(clips) != 1 || clips[0] != 0 {
		t.Fatalf("缺失但越限的帧仍应标记必定限幅: %v", clips)
	}
}

// 交错排除：候选在不同帧先后失配，最终帧是“最后一个候选死亡”的位置，
// 各候选保留各自的首次失配帧与预测值。
func TestInterleavedRejectionKeepsFirstMismatch(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -100,
		MaxSample: 100,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 1}},
			Threshold:     math.Inf(1),
			FramesOver:    1,
			MinHoldFrames: 1,
		},
	}
	chA := []float64{2, 4, 8}
	chB := make([]float64, 3)
	obs := []int64{2, 4, 7} // w=0.5 在帧 0 死亡；w=1 在帧 2 死亡

	rep, err := Verify(chA, chB, obs, ScalarWeights(1, 0.5), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if rep.Explained {
		t.Fatalf("应当无法解释")
	}
	if rep.Rejection.Frame != 2 || rep.Rejection.Observed != 7 {
		t.Fatalf("最终全排除帧错误: %+v", rep.Rejection)
	}
	byWeight := map[int]RejectedCandidate{}
	for _, c := range rep.Rejection.Candidates {
		byWeight[c.WeightIndex] = c
	}
	early := byWeight[1] // w=0.5
	if early.Frame != 0 || early.Predicted != 1 || early.Observed != 2 {
		t.Fatalf("早死候选应保留首次失配帧记录: %+v", early)
	}
	late := byWeight[0] // w=1
	if late.Frame != 2 || late.Predicted != 8 || late.Observed != 7 {
		t.Fatalf("最后死亡候选记录错误: %+v", late)
	}
}

// 端到端：限幅、换档、缺失、多候选排除在同一条链路上，逐帧断言手工推演结果。
func TestEndToEndClipShiftMissingAndRejection(t *testing.T) {
	dev := DeviceSpec{
		MinSample: -5,
		MaxSample: 5,
		Rule: ShiftRule{
			Gears:         []GearSpec{{Index: 0, Gain: 4}, {Index: 1, Gain: 1}},
			Threshold:     10,
			FramesOver:    2,
			MinHoldFrames: 2,
		},
	}
	chA := []float64{3, 3, 3, 3}
	chB := make([]float64, 4)
	obs := []int64{5, Missing, 3, 3}

	rep, err := Verify(chA, chB, obs, ScalarWeights(1, 2), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if !rep.Explained || len(rep.Explanations) != 1 {
		t.Fatalf("应仅 w=1 存活，实际 explanations=%d", len(rep.Explanations))
	}
	ex := rep.Explanations[0]
	if ex.WeightIndex != 0 {
		t.Fatalf("存活权重错误: %d", ex.WeightIndex)
	}
	if len(ex.CertainClipAt) != 2 || ex.CertainClipAt[0] != 0 || ex.CertainClipAt[1] != 1 {
		t.Fatalf("必定限幅帧应为 0、1（含缺失帧），实际 %v", ex.CertainClipAt)
	}
	// 手工推演（处理顺序：混合->增益->换档判断->限幅取整）：
	// f0: pre=12, over=1, 仍档0, clip->5
	// f1: pre=12, over=2 触发降档（输出仍按档0）, clip->5, 缺失
	// f2: 档1 pre=3, over=0, pred=3
	// f3: 档1 pre=3, pred=3
	wantGear := []int{0, 0, 1, 1}
	wantPre := []float64{12, 12, 3, 3}
	wantPred := []int64{5, 5, 3, 3}
	wantShift := []bool{false, true, false, false}
	for i, tr := range ex.Trace {
		if tr.GearIndex != wantGear[i] || tr.Predicted != wantPred[i] ||
			tr.ShiftedDown != wantShift[i] || math.Abs(tr.PreClip-wantPre[i]) > 1e-12 {
			t.Fatalf("帧 %d 轨迹与手工推演不符: %+v", i, tr)
		}
	}
	if !ex.Trace[1].ObservedMiss || ex.Trace[1].Predicted != 5 {
		t.Fatalf("缺失帧仍应完成推演并标记缺失")
	}

	// 同一链路改为不可解释观测：两候选均在帧 0 被饱和到 5，无法产生 0。
	bad := []int64{0, 0, 0, 0}
	rep2, err := Verify(chA, chB, bad, ScalarWeights(1, 2), []int{0}, dev)
	if err != nil {
		t.Fatalf("Verify 返回错误: %v", err)
	}
	if rep2.Explained {
		t.Fatalf("应当无法解释")
	}
	if rep2.Rejection.Frame != 0 || rep2.Rejection.Observed != 0 {
		t.Fatalf("首个全排除帧应为 0，实际 %+v", rep2.Rejection)
	}
	for _, c := range rep2.Rejection.Candidates {
		if c.Frame != 0 || c.Predicted != 5 {
			t.Fatalf("候选预测值记录错误: %+v", c)
		}
	}
}

// 输入校验。
func TestValidationErrors(t *testing.T) {
	base := defaultDevice()
	good := []float64{1}
	cases := []struct {
		name   string
		chA    []float64
		chB    []float64
		obs    []int64
		w      []Weight
		starts []int
		dev    DeviceSpec
	}{
		{"空采样", nil, nil, nil, ScalarWeights(1), []int{0}, base},
		{"两路长度不一致", []float64{1}, []float64{1, 2}, nil, ScalarWeights(1), []int{0}, base},
		{"观测过长", good, good, []int64{1, 2}, ScalarWeights(1), []int{0}, base},
		{"无候选权重", good, good, nil, nil, []int{0}, base},
		{"无起始档", good, good, nil, ScalarWeights(1), nil, base},
		{"起始档不存在", good, good, nil, ScalarWeights(1), []int{9}, base},
		{"FramesOver 为 0", good, good, nil, ScalarWeights(1), []int{0}, withRule(base, func(r *ShiftRule) { r.FramesOver = 0 })},
		{"保持帧数为 0", good, good, nil, ScalarWeights(1), []int{0}, withRule(base, func(r *ShiftRule) { r.MinHoldFrames = 0 })},
		{"增益非递减", good, good, nil, ScalarWeights(1), []int{0}, withRule(base, func(r *ShiftRule) { r.Gears = []GearSpec{{0, 1}, {1, 2}} })},
		{"非正增益", good, good, nil, ScalarWeights(1), []int{0}, withRule(base, func(r *ShiftRule) { r.Gears = []GearSpec{{0, 0}} })},
		{"非法区间", good, good, nil, ScalarWeights(1), []int{0}, func() DeviceSpec { d := base; d.MinSample, d.MaxSample = 5, 5; return d }()},
		{"NaN 采样", []float64{math.NaN()}, good, nil, ScalarWeights(1), []int{0}, base},
		{"NaN 权重", good, good, nil, []Weight{{A: math.NaN(), B: 1}}, []int{0}, base},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := Verify(tc.chA, tc.chB, tc.obs, tc.w, tc.starts, tc.dev); err == nil {
				t.Fatalf("该校验场景应当报错: %s", tc.name)
			}
		})
	}
}

func withRule(d DeviceSpec, mut func(*ShiftRule)) DeviceSpec {
	mut(&d.Rule)
	return d
}
