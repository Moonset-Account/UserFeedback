// Package inplaceswap 实现一个可回放的就地（in-place）数据片段交换规划器。
//
// # 问题模型
//
// 一次多卡（多 rank）交换把若干连续数据片段（piece）以整数槽（slot）表示。
// 所有数据槽由各 rank 本地持有，源与目的使用同一批缓冲，因此最终不再被需要
// 的源槽允许被覆盖。目的映射 dest 是一个置换：每个目的槽恰有一个源槽，每个
// 源槽也恰被使用一次。
//
// 每个 rank 另外拥有有限数量的临时槽（temp slot）。允许的动作只有三类：
//
//   - Stage（暂存写）：把某 rank 本地数据槽中的片段写入该 rank 的某个临时槽。
//     受该 rank 的临时槽上限约束，且仅允许写本地临时槽（临时槽不能跨 rank 访问）。
//   - Copy（直接复制）：从源槽读片段并写入另一个数据槽（目的）。当源与目的
//     分属不同 rank 时，它等价为一次“原子读源、写目的”的跨 rank 动作；同 rank
//     时就是一次本地复制。只允许把片段写入它的最终目的槽，且该目的槽当前空闲。
//   - Flush（暂存后发送）：把临时槽中的片段复制到它的最终目的槽（同样支持
//     跨 rank 原子语义）。Flush 不是暂存写，不计入暂存写入次数。
//
// 一个数据槽在其中的原始片段被搬走后即变为空闲槽，可被后续动作覆盖。临时槽
// 中的片段始终保留其原始身份，回放时据此检查每一份数据（包括值重复的片段）
// 是否来自正确的 rank 与偏移。
package inplaceswap

import (
	"errors"
	"fmt"
)

// ErrInfeasible 表示在给定的各 rank 临时槽上限下，该交换布局无法完成。
var ErrInfeasible = errors.New("in-place swap is infeasible under the given per-rank temp limits")

// Rank 标识一个训练卡（rank），从 0 开始编号。
type Rank int

// Label 是一个数据片段的不可变身份标签，记录它最初所在的槽以及该槽所属
// rank、在该 rank 本地缓冲中的偏移。值可以重复，标签始终唯一。
type Label struct {
	OriginSlot int  // 初始槽位（全局编号）
	Rank       Rank // 初始所属 rank
	Offset     int  // 在所属 rank 本地缓冲中的偏移
}

// Layout 描述一次交换的完整小布局。槽总数限制为 12。
type Layout struct {
	// SlotRank[i] 是数据槽 i 所属的 rank。所有数据槽按 rank 连续编号，
	// 同一 rank 的槽在数组中连续出现，偏移即该 rank 内的序号。
	SlotRank []Rank
	// Dest[i] 是初始位于槽 i 的片段最终要去的目的槽。必须构成 [0,n) 的置换。
	Dest []int
	// TempCaps[r] 是 rank r 的临时槽数量上限。未列出的 rank 上限按 0 处理。
	TempCaps map[Rank]int
	// Values 可选，是各槽的业务数据。可为 nil；回放时仅做标签级检查。
	// 允许出现重复值，重复值不会影响身份判定。
	Values []any
}

// n 返回数据槽数量并对布局做完整合法性校验。
func (l *Layout) validate() (int, error) {
	n := len(l.SlotRank)
	if n == 0 {
		return 0, errors.New("layout must contain at least one slot")
	}
	if n > 12 {
		return 0, fmt.Errorf("layout has %d slots, only layouts with at most 12 slots are supported", n)
	}
	if len(l.Dest) != n {
		return 0, fmt.Errorf("Dest has length %d but SlotRank has length %d", len(l.Dest), n)
	}
	if len(l.Values) != 0 && len(l.Values) != n {
		return 0, fmt.Errorf("Values has length %d but SlotRank has length %d", len(l.Values), n)
	}
	seen := make([]bool, n)
	for i, d := range l.Dest {
		if d < 0 || d >= n {
			return 0, fmt.Errorf("Dest[%d]=%d out of range [0,%d)", i, d, n)
		}
		if seen[d] {
			return 0, fmt.Errorf("Dest is not a permutation: destination slot %d has more than one source", d)
		}
		seen[d] = true
	}
	for i, r := range l.SlotRank {
		if r < 0 {
			return 0, fmt.Errorf("SlotRank[%d]=%d must be non-negative", i, r)
		}
	}
	for r, c := range l.TempCaps {
		if c < 0 {
			return 0, fmt.Errorf("TempCaps[%d]=%d must be non-negative", r, c)
		}
	}
	return n, nil
}

// initialLabel 返回槽 i 中片段的初始身份标签。槽按 rank 连续排列，偏移为该
// rank 内此前出现的同 rank 槽计数。
func initialLabel(slotRank []Rank, i int) Label {
	rank := slotRank[i]
	offset := 0
	for j := 0; j < i; j++ {
		if slotRank[j] == rank {
			offset++
		}
	}
	return Label{OriginSlot: i, Rank: rank, Offset: offset}
}

// OpKind 是动作类型。
type OpKind uint8

const (
	// OpCopy 从数据槽 Src 直接复制片段到数据槽 Dst（Dst 必须为空闲）。
	OpCopy OpKind = iota + 1
	// OpStage 把数据槽 Src 的片段暂存写入所属 rank 的临时槽 TempIndex。
	OpStage
	// OpFlush 把临时槽 TempIndex 中的片段发送到数据槽 Dst。
	OpFlush
)

// Op 是回放流中的一条原子动作。
type Op struct {
	Kind      OpKind
	Src       int // OpCopy/OpStage 时有效：源数据槽
	Dst       int // OpCopy/OpFlush 时有效：目的数据槽
	Rank      Rank
	TempIndex int  // OpStage/OpFlush 时有效：rank 内临时槽编号（从 0 开始）
	CrossRank bool // 源与目的是否分属不同 rank（跨 rank 原子读-写）
}

// Plan 是一份可回放的交换计划。
type Plan struct {
	Ops []Op
	// StagingWrites 是计划中的暂存写（OpStage）次数，即最小化目标。
	StagingWrites int
}

// Len 返回计划中的动作总数。
func (p *Plan) Len() int { return len(p.Ops) }

// cycles 对置换 dest 做循环分解。返回的每个循环都是一个槽位序列
// c[0], c[1], ..., c[k-1]，其中初始位于 c[i] 的片段要去 c[i+1]（循环意义）。
// 长度为 1 的循环（片段已在目的槽）不返回，因为它不需要任何动作。
func cycles(dest []int) [][]int {
	n := len(dest)
	visited := make([]bool, n)
	var out [][]int
	for start := 0; start < n; start++ {
		if visited[start] {
			continue
		}
		var c []int
		x := start
		for !visited[x] {
			visited[x] = true
			c = append(c, x)
			x = dest[x]
		}
		if len(c) > 1 {
			out = append(out, c)
		}
	}
	return out
}

// Feasible 判断布局在给定临时槽上限下是否可完成。
//
// 判定依据：每个非平凡置换循环必须打破一次（先暂存一份片段以腾出空闲槽）。
// 暂存只能写入片段当前所在数据槽的本地 rank 的临时槽，因此一个循环可行，
// 当且仅当循环中至少有一个槽所属 rank 拥有至少 1 个临时槽。不同循环互不
// 共享数据槽，可依次处理，因此各循环可行即整体可行。
func Feasible(l *Layout) (bool, error) {
	if _, err := l.validate(); err != nil {
		return false, err
	}
	for _, c := range cycles(l.Dest) {
		ok := false
		for _, s := range c {
			if l.TempCaps[l.SlotRank[s]] > 0 {
				ok = true
				break
			}
		}
		if !ok {
			return false, nil
		}
	}
	return true, nil
}

// MinStagingWrites 返回完成交换所需的最少暂存写入次数；布局不可行时返回
// ErrInfeasible。每个非平凡循环恰好需要一次暂存写（先存一份、其余沿循环
// 直接复制、最后 flush），所以最小值就是非平凡循环的个数。
func MinStagingWrites(l *Layout) (int, error) {
	ok, err := Feasible(l)
	if err != nil {
		return 0, err
	}
	if !ok {
		return 0, ErrInfeasible
	}
	return len(cycles(l.Dest)), nil
}

// PlanLayout 生成一份最少暂存写入次数的可回放交换计划。
//
// 对每个非平凡循环 c[0..k-1]（片段 c[i] → c[i+1]）：
//  1. 选择循环中第一个拥有临时槽的 rank 的槽 c[b]，把其中片段 stage 到该
//     rank 的 0 号临时槽，腾出 c[b]；
//  2. 沿循环反向直接复制：把 c[b-1] 的片段复制到空闲的 c[b]，再把 c[b-2]
//     的片段复制到新空闲的 c[b-1]，依此类推，共 k-1 次直接复制；
//  3. 把临时槽中的片段 flush 到最后空闲的 c[b-1]（即它的最终目的槽）。
//
// 每个循环恰好 1 次暂存写，循环间依次处理、复用同一临时槽。
func PlanLayout(l *Layout) (*Plan, error) {
	if _, err := l.validate(); err != nil {
		return nil, err
	}
	plan := &Plan{}
	for _, c := range cycles(l.Dest) {
		k := len(c)
		// 找到本循环中可用于打破循环的槽：其所属 rank 至少有一个临时槽。
		breakAt := -1
		for i, s := range c {
			if l.TempCaps[l.SlotRank[s]] > 0 {
				breakAt = i
				break
			}
		}
		if breakAt < 0 {
			return nil, fmt.Errorf("%w: cycle %v touches no rank with a free temp slot", ErrInfeasible, c)
		}
		bSlot := c[breakAt]
		bRank := l.SlotRank[bSlot]

		// 1. 暂存 c[b] 的片段，腾出 c[b]。
		plan.Ops = append(plan.Ops, Op{
			Kind:      OpStage,
			Src:       bSlot,
			Rank:      bRank,
			TempIndex: 0,
		})

		// 2. 沿循环反向做 k-1 次直接复制，每次写入当前空闲槽。
		free := bSlot
		for step := 1; step < k; step++ {
			idx := (breakAt - step + k) % k
			src := c[idx]
			plan.Ops = append(plan.Ops, Op{
				Kind:      OpCopy,
				Src:       src,
				Dst:       free,
				CrossRank: l.SlotRank[src] != l.SlotRank[free],
			})
			free = src
		}

		// 3. flush：临时槽中的片段（来自 c[b]）目的是 dest[c[b]]，
		// 此刻它正是最后剩下的空闲槽。
		dst := l.Dest[bSlot]
		if dst != free {
			// 理论上不会发生：循环旋转结束后唯一空闲槽必为 dest[c[b]]。
			return nil, fmt.Errorf("internal error: expected free slot %d, got %d", dst, free)
		}
		plan.Ops = append(plan.Ops, Op{
			Kind:      OpFlush,
			Dst:       dst,
			Rank:      bRank,
			TempIndex: 0,
			CrossRank: bRank != l.SlotRank[dst],
		})
	}
	plan.StagingWrites = 0
	for _, op := range plan.Ops {
		if op.Kind == OpStage {
			plan.StagingWrites++
		}
	}
	return plan, nil
}
