package inplaceswap

import (
	"errors"
	"fmt"
	"math/rand"
	"testing"
)

// helper：构造两 rank 各 m 个槽的槽归属数组。
func twoRanks(m int) []Rank {
	r := make([]Rank, 2*m)
	for i := range r {
		r[i] = Rank(i / m)
	}
	return r
}

// helper：回放并断言成功。
func mustReplay(t *testing.T, l *Layout, plan *Plan) *ReplayReport {
	t.Helper()
	rep, err := Replay(l, plan)
	if err != nil {
		t.Fatalf("Replay failed: %v", err)
	}
	return rep
}

func TestIdentityNeedsNoActions(t *testing.T) {
	l := &Layout{
		SlotRank: twoRanks(2),
		Dest:     []int{0, 1, 2, 3}, // 恒等置换
		TempCaps: map[Rank]int{0: 0, 1: 0},
	}
	ok, err := Feasible(l)
	if err != nil || !ok {
		t.Fatalf("identity layout should be feasible, ok=%v err=%v", ok, err)
	}
	min, err := MinStagingWrites(l)
	if err != nil || min != 0 {
		t.Fatalf("identity min staging = %d, err=%v; want 0", min, err)
	}
	plan, err := PlanLayout(l)
	if err != nil || plan.Len() != 0 || plan.StagingWrites != 0 {
		t.Fatalf("identity plan = %+v, err=%v; want empty plan", plan, err)
	}
	rep := mustReplay(t, l, plan)
	if rep.StagingWrites != 0 || rep.CrossRankMoves != 0 {
		t.Fatalf("identity replay unexpected moves: %+v", rep)
	}
}

func TestSingleCycleWithinOneRank(t *testing.T) {
	// rank0 拥有槽 0,1,2，片段 0→1→2→0 构成 3-循环；rank1 旁观。
	l := &Layout{
		SlotRank: []Rank{0, 0, 0, 1},
		Dest:     []int{1, 2, 0, 3},
		TempCaps: map[Rank]int{0: 1, 1: 0},
	}
	min, err := MinStagingWrites(l)
	if err != nil || min != 1 {
		t.Fatalf("min staging = %d, err=%v; want 1", min, err)
	}
	plan, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	if plan.StagingWrites != 1 || plan.Len() != 4 { // 1 stage + 2 copy + 1 flush
		t.Fatalf("plan ops=%d staging=%d; want 4 ops, 1 staging", plan.Len(), plan.StagingWrites)
	}
	rep := mustReplay(t, l, plan)
	if rep.CrossRankMoves != 0 {
		t.Fatalf("intra-rank cycle should have no cross-rank moves, got %d", rep.CrossRankMoves)
	}
	// 标签核对：槽 s 最终持有来自 invDest[s] 的片段。
	for s := 0; s < 4; s++ {
		inv := -1
		for p, d := range l.Dest {
			if d == s {
				inv = p
			}
		}
		want := initialLabel(l.SlotRank, inv)
		if rep.FinalLabels[s] != want {
			t.Fatalf("slot %d label = %+v, want %+v", s, rep.FinalLabels[s], want)
		}
	}
}

func TestCrossRankTwoSlotSwap(t *testing.T) {
	// 两 rank 各一槽，0→1、1→0：最小的跨 rank 2-循环。
	l := &Layout{
		SlotRank: []Rank{0, 1},
		Dest:     []int{1, 0},
		TempCaps: map[Rank]int{0: 1, 1: 1},
	}
	plan, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	if plan.StagingWrites != 1 {
		t.Fatalf("staging = %d; want 1", plan.StagingWrites)
	}
	rep := mustReplay(t, l, plan)
	if rep.CrossRankMoves != 2 { // 一次 copy + 一次 flush 均跨 rank
		t.Fatalf("cross-rank moves = %d; want 2", rep.CrossRankMoves)
	}
	// 两条轨迹都必须保留正确的初始 rank/偏移标签。
	if rep.Trace[0].Piece != (Label{OriginSlot: 0, Rank: 0, Offset: 0}) {
		t.Fatalf("first traced piece = %+v", rep.Trace[0].Piece)
	}
}

func TestInfeasibleWhenNoCycleRankHasTemp(t *testing.T) {
	// 2-循环只涉及 rank0/rank1，二者临时槽均为 0 → 死锁，无法完成。
	l := &Layout{
		SlotRank: []Rank{0, 1, 2},
		Dest:     []int{1, 0, 2},
		TempCaps: map[Rank]int{0: 0, 1: 0, 2: 3}, // rank2 有 temp 但不在循环里，无济于事
	}
	ok, err := Feasible(l)
	if err != nil {
		t.Fatalf("Feasible error: %v", err)
	}
	if ok {
		t.Fatal("layout should be infeasible: no rank on the cycle owns a temp slot")
	}
	if _, err := MinStagingWrites(l); !errors.Is(err, ErrInfeasible) {
		t.Fatalf("MinStagingWrites err = %v; want ErrInfeasible", err)
	}
	if _, err := PlanLayout(l); !errors.Is(err, ErrInfeasible) {
		t.Fatalf("PlanLayout err = %v; want ErrInfeasible", err)
	}
	if _, err := PlanLayoutBySearch(l); !errors.Is(err, ErrInfeasible) {
		t.Fatalf("search err = %v; want ErrInfeasible", err)
	}
}

func TestCapOneIsEnoughForTwoInterleavedCycles(t *testing.T) {
	// 两个交错的 3-循环共享 rank 集合，但 rank0 只有 1 个临时槽：
	// 依次处理两个循环并复用该临时槽，仍然可行，且每循环恰好 1 次暂存写。
	l := &Layout{
		SlotRank: []Rank{0, 1, 0, 1, 0, 1},
		Dest:     []int{1, 2, 0, 4, 5, 3}, // 循环 (0 1 2) 与 (3 4 5)
		TempCaps: map[Rank]int{0: 1, 1: 1},
	}
	min, err := MinStagingWrites(l)
	if err != nil || min != 2 {
		t.Fatalf("min staging = %d err=%v; want 2", min, err)
	}
	plan, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	// 手工核对：同一时刻 rank0 临时槽占用绝不超过 1。
	if _, err := Replay(l, plan); err != nil {
		t.Fatalf("replay: %v", err)
	}
	rep := mustReplay(t, l, plan)
	if rep.StagingWrites != 2 {
		t.Fatalf("staging writes = %d; want 2", rep.StagingWrites)
	}
}

func TestInterleavedCyclesWithZeroCapRanks(t *testing.T) {
	// 3 个 rank：rank0 有 1 个临时槽，rank1/rank2 完全没有。
	// 两个循环都“经过” rank0，因此都能被 rank0 的同一个临时槽依次打破；
	// 第三个循环只涉及 rank1/rank2，没有任何可用临时槽，必须整体判为不可行。
	feasible := &Layout{
		SlotRank: []Rank{0, 1, 0, 2, 0, 1},
		Dest:     []int{1, 2, 0, 5, 3, 4}, // 循环 (0 1 2) 与 (3 4 5)，均含 rank0
		TempCaps: map[Rank]int{0: 1, 1: 0, 2: 0},
	}
	plan, err := PlanLayout(feasible)
	if err != nil {
		t.Fatalf("expected feasible via shared rank0 temp, got %v", err)
	}
	rep := mustReplay(t, feasible, plan)
	if plan.StagingWrites != 2 || rep.StagingWrites != 2 {
		t.Fatalf("staging writes = plan %d replay %d; want 2", plan.StagingWrites, rep.StagingWrites)
	}
	// 两次暂存都必须落在 rank0（唯一有临时槽的 rank）。
	stages := 0
	for _, op := range plan.Ops {
		if op.Kind == OpStage {
			stages++
			if op.Rank != 0 || op.TempIndex != 0 {
				t.Fatalf("stage must use rank0 temp0, got rank %d idx %d", op.Rank, op.TempIndex)
			}
		}
	}
	if stages != 2 {
		t.Fatalf("expected 2 stage ops, got %d", stages)
	}

	// 加入一个只在零容量 rank 之间闭合的循环 (6 7)，整体立刻不可行。
	infeasible := &Layout{
		SlotRank: append(append([]Rank(nil), feasible.SlotRank...), 1, 2),
		Dest:     []int{1, 2, 0, 5, 3, 4, 7, 6},
		TempCaps: map[Rank]int{0: 1, 1: 0, 2: 0},
	}
	ok, err := Feasible(infeasible)
	if err != nil {
		t.Fatalf("Feasible error: %v", err)
	}
	if ok {
		t.Fatal("layout with a temp-less closed cycle must be infeasible")
	}
	if _, err := PlanLayout(infeasible); !errors.Is(err, ErrInfeasible) {
		t.Fatalf("PlanLayout err = %v; want ErrInfeasible", err)
	}
	if _, err := PlanLayoutBySearch(infeasible); !errors.Is(err, ErrInfeasible) {
		t.Fatalf("search err = %v; want ErrInfeasible", err)
	}
}

func TestDuplicateValuesAreDistinguishedByLabels(t *testing.T) {
	// 四个槽业务值全部相同，但标签保证每份数据可追溯到正确 rank/偏移。
	l := &Layout{
		SlotRank: twoRanks(2),
		Dest:     []int{2, 3, 0, 1}, // 两个 2-循环：(0 2)(1 3)
		TempCaps: map[Rank]int{0: 1, 1: 1},
		Values:   []any{"x", "x", "x", "x"},
	}
	plan, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	rep := mustReplay(t, l, plan)
	// 值无法区分来源，但最终值映射必须与标签来源一致。
	for s, v := range rep.FinalValues {
		if v != "x" {
			t.Fatalf("slot %d value = %v; want x", s, v)
		}
	}
	// 标签必须逐槽精确匹配，证明每份重复数据来源正确。
	for s := 0; s < 4; s++ {
		inv := -1
		for p, d := range l.Dest {
			if d == s {
				inv = p
			}
		}
		want := initialLabel(l.SlotRank, inv)
		if rep.FinalLabels[s] != want {
			t.Fatalf("duplicate-value slot %d: got label %+v want %+v", s, rep.FinalLabels[s], want)
		}
	}
}

func TestOffsetLabelsWithinRank(t *testing.T) {
	// rank0 三槽偏移 0/1/2；一个 3-循环后，回放标签里的偏移必须仍可识别。
	l := &Layout{
		SlotRank: []Rank{0, 0, 0},
		Dest:     []int{2, 0, 1},
		TempCaps: map[Rank]int{0: 1},
	}
	plan, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	rep := mustReplay(t, l, plan)
	// 片段 p 最终落在 dest[p]，其标签的 Offset 仍是 p（rank 内原始偏移）。
	for p := 0; p < 3; p++ {
		got := rep.FinalLabels[l.Dest[p]]
		want := Label{OriginSlot: p, Rank: 0, Offset: p}
		if got != want {
			t.Fatalf("piece %d label at slot %d = %+v want %+v", p, l.Dest[p], got, want)
		}
	}
}

func TestReplayRejectsOverwriteOfLiveSource(t *testing.T) {
	l := &Layout{
		SlotRank: []Rank{0, 1},
		Dest:     []int{1, 0},
		TempCaps: map[Rank]int{0: 1},
	}
	good, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	mustReplay(t, l, good)

	// 恶意计划：跳过暂存，直接把槽 0 写进仍被占用的槽 1。
	bad := &Plan{Ops: []Op{{Kind: OpCopy, Src: 0, Dst: 1, CrossRank: true}}}
	if _, err := Replay(l, bad); err == nil {
		t.Fatal("replay must reject copying into an occupied destination")
	}
}

func TestReplayRejectsCrossRankStage(t *testing.T) {
	l := &Layout{
		SlotRank: []Rank{0, 1},
		Dest:     []int{1, 0},
		TempCaps: map[Rank]int{0: 1},
	}
	// 槽 0 属于 rank0，却试图 stage 到 rank1 的临时槽（rank1 cap 为 0，越界）。
	bad := &Plan{Ops: []Op{{Kind: OpStage, Src: 0, Rank: 1, TempIndex: 0}}}
	if _, err := Replay(l, bad); err == nil {
		t.Fatal("replay must reject staging into a different rank's temp slots")
	}
}

func TestReplayRejectsWrongDestinationPiece(t *testing.T) {
	// 3-循环布局，但伪造一条把片段送往错误目的槽的 copy。
	l := &Layout{
		SlotRank: []Rank{0, 0, 0},
		Dest:     []int{1, 2, 0},
		TempCaps: map[Rank]int{0: 1},
	}
	bad := &Plan{
		StagingWrites: 1,
		Ops: []Op{
			{Kind: OpStage, Src: 0, Rank: 0, TempIndex: 0},
			{Kind: OpCopy, Src: 2, Dst: 0},                 // 片段 2 的目的是槽 0，合法
			{Kind: OpCopy, Src: 1, Dst: 2},                 // 片段 1 的目的应是槽 2，合法
			{Kind: OpFlush, Dst: 1, Rank: 0, TempIndex: 0}, // 合法
		},
	}
	if _, err := Replay(l, bad); err != nil {
		t.Fatalf("unexpected failure of valid plan: %v", err)
	}
	// 现在篡改第二条 copy 的目的：片段 1 被送往槽 0（空闲但不是它的目的）。
	bad.Ops[2].Dst = 0
	bad.Ops[2].Src = 1
	if _, err := Replay(l, bad); err == nil {
		t.Fatal("replay must reject a piece arriving at a non-destination slot")
	}
}

func TestInvalidLayouts(t *testing.T) {
	cases := []*Layout{
		{SlotRank: []Rank{}, Dest: []int{}, TempCaps: map[Rank]int{}},                           // 空布局
		{SlotRank: make([]Rank, 13), Dest: make([]int, 13), TempCaps: map[Rank]int{}},           // 超过 12 槽
		{SlotRank: []Rank{0, 1}, Dest: []int{0, 0}, TempCaps: map[Rank]int{}},                   // 非置换：目的重复
		{SlotRank: []Rank{0, 1}, Dest: []int{1, 5}, TempCaps: map[Rank]int{}},                   // 目的越界
		{SlotRank: []Rank{0, 1}, Dest: []int{1, 0}, TempCaps: map[Rank]int{0: -1}},              // 负容量
		{SlotRank: []Rank{0, 1}, Dest: []int{1}, TempCaps: map[Rank]int{}},                      // 长度不一致
		{SlotRank: []Rank{0, 1}, Dest: []int{1, 0}, TempCaps: map[Rank]int{}, Values: []any{1}}, // Values 长度不一致
	}
	for i, l := range cases {
		// 给超长布局补一个合法置换，确保失败原因确实是槽数限制。
		if i == 1 {
			for j := range l.Dest {
				l.Dest[j] = j
			}
		}
		if _, err := Feasible(l); err == nil {
			t.Fatalf("case %d: expected validation error", i)
		}
		if _, err := PlanLayout(l); err == nil {
			t.Fatalf("case %d: PlanLayout expected error", i)
		}
		if _, err := PlanLayoutBySearch(l); err == nil {
			t.Fatalf("case %d: search expected error", i)
		}
	}
}

func TestMaxLayoutTwelveSlots(t *testing.T) {
	// 边界：恰好 12 槽，3 个 rank 各 4 槽，单条 12-循环，每 rank 仅 1 临时槽。
	const n = 12
	slotRank := make([]Rank, n)
	dest := make([]int, n)
	for i := 0; i < n; i++ {
		slotRank[i] = Rank(i % 3)
		dest[i] = (i + 1) % n
	}
	l := &Layout{
		SlotRank: slotRank,
		Dest:     dest,
		TempCaps: map[Rank]int{0: 1, 1: 1, 2: 1},
	}
	plan, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	if plan.StagingWrites != 1 || plan.Len() != n+1 {
		t.Fatalf("12-cycle plan ops=%d staging=%d; want %d ops, 1 staging", plan.Len(), plan.StagingWrites, n+1)
	}
	rep := mustReplay(t, l, plan)
	if rep.CrossRankMoves == 0 {
		t.Fatal("12-slot interleaved cycle should contain cross-rank moves")
	}
}

// TestSearchMatchesConstructor 是核心交叉验证：在大量随机小布局上，穷举搜索
// 与循环构造必须在（可行性、最少暂存写次数、回放正确性）三者上完全一致。
func TestSearchMatchesConstructor(t *testing.T) {
	rng := rand.New(rand.NewSource(20261204))
	for iter := 0; iter < 400; iter++ {
		n := 1 + rng.Intn(12)
		rankCount := 1 + rng.Intn(3)
		slotRank := make([]Rank, n)
		for i := range slotRank {
			slotRank[i] = Rank(rng.Intn(rankCount))
		}
		caps := map[Rank]int{}
		for r := Rank(0); r < Rank(rankCount); r++ {
			// 容量取 0..2，制造大量“无 temp 的 rank”边界。
			caps[r] = rng.Intn(3)
		}
		dest := rng.Perm(n)
		l := &Layout{SlotRank: slotRank, Dest: dest, TempCaps: caps}

		ok, err := Feasible(l)
		if err != nil {
			t.Fatalf("iter %d: Feasible error: %v", iter, err)
		}
		structPlan, sErr := PlanLayout(l)
		searchPlan, qErr := PlanLayoutBySearch(l)
		if ok {
			if sErr != nil || qErr != nil {
				t.Fatalf("iter %d: feasible but planners errored: %v %v", iter, sErr, qErr)
			}
			if structPlan.StagingWrites != searchPlan.StagingWrites {
				t.Fatalf("iter %d: staging mismatch constructor=%d search=%d layout=%+v",
					iter, structPlan.StagingWrites, searchPlan.StagingWrites, l)
			}
			min, _ := MinStagingWrites(l)
			if structPlan.StagingWrites != min {
				t.Fatalf("iter %d: plan staging %d != MinStagingWrites %d", iter, structPlan.StagingWrites, min)
			}
			if _, err := Replay(l, structPlan); err != nil {
				t.Fatalf("iter %d: constructor plan replay: %v", iter, err)
			}
			if _, err := Replay(l, searchPlan); err != nil {
				t.Fatalf("iter %d: search plan replay: %v", iter, err)
			}
		} else {
			if !errors.Is(sErr, ErrInfeasible) || !errors.Is(qErr, ErrInfeasible) {
				t.Fatalf("iter %d: infeasible layout not flagged, errs %v %v", iter, sErr, qErr)
			}
		}
	}
}

// TestAllPermutationsSmall 对 4 槽以内的全部置换 × 代表性容量组合做穷举对账，
// 提供无随机抽样盲区的强证据。
func TestAllPermutationsSmall(t *testing.T) {
	for n := 1; n <= 4; n++ {
		idx := make([]int, n)
		for i := range idx {
			idx[i] = i
		}
		for _, perm := range permutations(idx) {
			slotRanks := [][]Rank{}
			// 代表性 rank 划分：全在 rank0；每槽一个 rank；交替两个 rank。
			all0 := make([]Rank, n)
			uniq := make([]Rank, n)
			alt := make([]Rank, n)
			for i := 0; i < n; i++ {
				uniq[i] = Rank(i)
				alt[i] = Rank(i % 2)
			}
			slotRanks = append(slotRanks, all0, uniq, alt)
			for _, sr := range slotRanks {
				maxR := Rank(0)
				for _, r := range sr {
					if r > maxR {
						maxR = r
					}
				}
				// 容量组合：全 0；全 1；只有最大 rank 为 1。
				capSets := []map[Rank]int{{}, {}}
				full := map[Rank]int{}
				onlyMax := map[Rank]int{}
				for r := Rank(0); r <= maxR; r++ {
					full[r] = 1
				}
				onlyMax[maxR] = 1
				capSets = append(capSets, full, onlyMax)
				for ci, caps := range capSets {
					l := &Layout{SlotRank: append([]Rank(nil), sr...), Dest: append([]int(nil), perm...), TempCaps: caps}
					ok, _ := Feasible(l)
					cp, errC := PlanLayout(l)
					sp, errS := PlanLayoutBySearch(l)
					if ok {
						if errC != nil || errS != nil {
							t.Fatalf("n=%d perm=%v caps=%d: unexpected errors %v %v", n, perm, ci, errC, errS)
						}
						if cp.StagingWrites != sp.StagingWrites {
							t.Fatalf("n=%d perm=%v caps=%d: staging %d vs %d", n, perm, ci, cp.StagingWrites, sp.StagingWrites)
						}
						if _, err := Replay(l, cp); err != nil {
							t.Fatalf("n=%d perm=%v caps=%d: replay constructor: %v", n, perm, ci, err)
						}
						if _, err := Replay(l, sp); err != nil {
							t.Fatalf("n=%d perm=%v caps=%d: replay search: %v", n, perm, ci, err)
						}
					} else if errC == nil || errS == nil {
						t.Fatalf("n=%d perm=%v caps=%d: infeasible not detected", n, perm, ci)
					}
				}
			}
		}
	}
}

// permutations 返回 a 的全排列。
func permutations(a []int) [][]int {
	var out [][]int
	var rec func(int)
	rec = func(k int) {
		if k == len(a) {
			cp := make([]int, len(a))
			copy(cp, a)
			out = append(out, cp)
			return
		}
		for i := k; i < len(a); i++ {
			a[k], a[i] = a[i], a[k]
			rec(k + 1)
			a[k], a[i] = a[i], a[k]
		}
	}
	rec(0)
	return out
}

// TestSearchIndependentlyDecidesInfeasible 验证穷举搜索不借用构造器的可行
// 性结论：对所有不可行样例，搜索必须独立返回 ErrInfeasible；对可行样例，
// 搜索返回的计划同样能通过完整回放，且暂存写次数等于理论最小值。
func TestSearchIndependentlyDecidesInfeasible(t *testing.T) {
	infeasibleLayouts := []*Layout{
		// 唯一的非平凡循环完全落在零临时槽 rank 上。
		{SlotRank: []Rank{0, 1}, Dest: []int{1, 0}, TempCaps: map[Rank]int{0: 0, 1: 0}},
		// 有临时槽的 rank 不在循环内。
		{SlotRank: []Rank{0, 1, 2}, Dest: []int{1, 0, 2}, TempCaps: map[Rank]int{0: 0, 1: 0, 2: 2}},
		// 多循环中一个无药可救，整体即不可行。
		{SlotRank: []Rank{0, 1, 0, 1}, Dest: []int{2, 3, 0, 1}, TempCaps: map[Rank]int{0: 1, 1: 0}},
	}
	for i, l := range infeasibleLayouts {
		if _, err := PlanLayoutBySearch(l); !errors.Is(err, ErrInfeasible) {
			t.Fatalf("infeasible case %d: search err = %v; want ErrInfeasible", i, err)
		}
	}

	feasibleLayouts := []*Layout{
		{SlotRank: []Rank{0, 1}, Dest: []int{1, 0}, TempCaps: map[Rank]int{0: 1}},
		{SlotRank: []Rank{0, 0, 0}, Dest: []int{1, 2, 0}, TempCaps: map[Rank]int{0: 2}},
		{SlotRank: []Rank{0, 1, 0, 1, 0, 1}, Dest: []int{1, 2, 0, 4, 5, 3},
			TempCaps: map[Rank]int{0: 1, 1: 1}},
	}
	for i, l := range feasibleLayouts {
		plan, err := PlanLayoutBySearch(l)
		if err != nil {
			t.Fatalf("feasible case %d: search returned %v", i, err)
		}
		min, err := MinStagingWrites(l)
		if err != nil {
			t.Fatalf("feasible case %d: MinStagingWrites: %v", i, err)
		}
		if plan.StagingWrites != min {
			t.Fatalf("feasible case %d: search staging %d != min %d", i, plan.StagingWrites, min)
		}
		if _, err := Replay(l, plan); err != nil {
			t.Fatalf("feasible case %d: search plan replay: %v", i, err)
		}
	}
}

// TestTracePreservesEveryMoveLabel 记录逐动作轨迹的标签完整性。
func TestTracePreservesEveryMoveLabel(t *testing.T) {
	l := &Layout{
		SlotRank: twoRanks(3),
		Dest:     []int{1, 2, 0, 4, 5, 3}, // 两个 3-循环
		TempCaps: map[Rank]int{0: 1, 1: 1},
	}
	plan, err := PlanLayout(l)
	if err != nil {
		t.Fatalf("PlanLayout: %v", err)
	}
	rep := mustReplay(t, l, plan)
	if len(rep.Trace) != plan.Len() {
		t.Fatalf("trace length %d != ops %d", len(rep.Trace), plan.Len())
	}
	// 每条轨迹的标签都必须能对应到一个真实初始槽，且同一片段的搬运形成
	// “stage? → copy/flush” 的完整链：统计每个片段出现次数恰好等于它被搬运
	// 的次数（循环中每个片段被搬运 1 次，暂存片段额外多 1 次）。
	moves := map[int]int{}
	staged := map[int]bool{}
	for _, e := range rep.Trace {
		if e.Op.Kind == OpStage {
			staged[e.Piece.OriginSlot] = true
		}
		moves[e.Piece.OriginSlot]++
	}
	for p := 0; p < 6; p++ {
		want := 1
		if staged[p] {
			want = 2
		}
		if moves[p] != want {
			t.Fatalf("piece %d traced %d times, want %d (staged=%v)", p, moves[p], want, staged[p])
		}
	}
	// 防止测试本身退化为空断言。
	if len(staged) != 2 {
		t.Fatalf("expected 2 staged pieces, got %d", len(staged))
	}
}

func ExamplePlanLayout() {
	l := &Layout{
		SlotRank: []Rank{0, 1},
		Dest:     []int{1, 0},
		TempCaps: map[Rank]int{0: 1},
	}
	plan, err := PlanLayout(l)
	if err != nil {
		fmt.Println("infeasible")
		return
	}
	rep, err := Replay(l, plan)
	if err != nil {
		fmt.Println("replay error")
		return
	}
	fmt.Printf("staging=%d crossRank=%d finalLabels=%v\n",
		rep.StagingWrites, rep.CrossRankMoves, rep.FinalLabels)
	// Output: staging=1 crossRank=2 finalLabels=[{1 1 0} {0 0 0}]
}
