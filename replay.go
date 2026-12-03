package inplaceswap

import (
	"errors"
	"fmt"
)

// TraceEntry 是回放轨迹中的一条记录，描述一次动作实际搬运的片段身份。
type TraceEntry struct {
	Op    Op
	Piece Label // 被搬运片段的初始身份标签
}

// ReplayReport 是一次完整回放的结果。
type ReplayReport struct {
	Ops            int          // 实际执行的动作数
	StagingWrites  int          // 实际发生的暂存写次数
	CrossRankMoves int          // 跨 rank 原子读-写动作数（copy/flush）
	Trace          []TraceEntry // 逐动作轨迹，保留初始槽位标签
	FinalLabels    []Label      // 回放结束后每个数据槽中片段的身份
	FinalValues    []any        // 回放结束后每个数据槽中的业务值（无 Values 时为 nil）
}

// Replay 在给定布局上就地回放一份计划，逐动作校验所有前置条件，并通过初始
// 槽位标签追踪每一份片段的来源（rank 与偏移）。任何非法动作、临时槽超限或
// 最终放置错误都会以错误返回，而不会被静默接受。
//
// 校验内容：
//   - 槽/rank/临时槽编号范围；
//   - stage 只能写本 rank 空闲临时槽，且源槽非空；
//   - copy 要求源、目的均为数据槽且不同，源槽非空、目的槽空闲；
//   - flush 要求临时槽被占用、目的数据槽空闲，且目的恰为该片段的最终槽；
//   - 每个动作搬运的片段与置换 Dest 一致；
//   - 结束后每个数据槽中的片段标签必须等于该槽（每一份都来自正确的 rank 与
//     偏移），且所有临时槽释放。
func Replay(l *Layout, plan *Plan) (*ReplayReport, error) {
	n, err := l.validate()
	if err != nil {
		return nil, err
	}
	if plan == nil {
		return nil, errors.New("cannot replay a nil plan")
	}

	labels := make([]Label, n) // 每个数据槽当前片段的身份，零值表示空闲
	occupied := make([]bool, n)
	for s := 0; s < n; s++ {
		labels[s] = initialLabel(l.SlotRank, s)
		occupied[s] = true
	}

	// 每个 rank 的临时槽：-1 表示空闲，否则存片段标签（初始槽号）。
	tempPiece := make(map[Rank][]int)
	tempLabel := make(map[Rank][]Label)
	maxRank := Rank(0)
	for _, r := range l.SlotRank {
		if r > maxRank {
			maxRank = r
		}
	}
	for r := Rank(0); r <= maxRank; r++ {
		c := l.TempCaps[r]
		tempPiece[r] = make([]int, c)
		tempLabel[r] = make([]Label, c)
		for t := range tempPiece[r] {
			tempPiece[r][t] = -1
		}
	}

	report := &ReplayReport{FinalLabels: make([]Label, n)}
	expected := make([]int, n) // expected[p] = 片段 p 的最终目的槽
	for p, d := range l.Dest {
		expected[p] = d
	}

	for step, op := range plan.Ops {
		switch op.Kind {
		case OpStage:
			if op.Src < 0 || op.Src >= n {
				return nil, fmt.Errorf("step %d stage: source slot %d out of range", step, op.Src)
			}
			if op.Rank != l.SlotRank[op.Src] {
				return nil, fmt.Errorf("step %d stage: slot %d belongs to rank %d but stage targets rank %d (temp slots are local only)",
					step, op.Src, l.SlotRank[op.Src], op.Rank)
			}
			cap := l.TempCaps[op.Rank]
			if op.TempIndex < 0 || op.TempIndex >= cap {
				return nil, fmt.Errorf("step %d stage: temp index %d exceeds rank %d cap %d",
					step, op.TempIndex, op.Rank, cap)
			}
			if !occupied[op.Src] {
				return nil, fmt.Errorf("step %d stage: source slot %d is empty", step, op.Src)
			}
			if tempPiece[op.Rank][op.TempIndex] != -1 {
				return nil, fmt.Errorf("step %d stage: rank %d temp %d is already occupied",
					step, op.Rank, op.TempIndex)
			}
			piece := labels[op.Src].OriginSlot
			tempPiece[op.Rank][op.TempIndex] = piece
			tempLabel[op.Rank][op.TempIndex] = labels[op.Src]
			occupied[op.Src] = false
			report.StagingWrites++
			report.Trace = append(report.Trace, TraceEntry{Op: op, Piece: labels[op.Src]})

		case OpCopy:
			if op.Src < 0 || op.Src >= n || op.Dst < 0 || op.Dst >= n {
				return nil, fmt.Errorf("step %d copy: slot index out of range (src=%d dst=%d)", step, op.Src, op.Dst)
			}
			if op.Src == op.Dst {
				return nil, fmt.Errorf("step %d copy: source and destination must differ", step)
			}
			if !occupied[op.Src] {
				return nil, fmt.Errorf("step %d copy: source slot %d is empty", step, op.Src)
			}
			if occupied[op.Dst] {
				return nil, fmt.Errorf("step %d copy: destination slot %d is still occupied (overwriting a live source is illegal)",
					step, op.Dst)
			}
			piece := labels[op.Src].OriginSlot
			if expected[piece] != op.Dst {
				return nil, fmt.Errorf("step %d copy: piece from slot %d belongs in slot %d, not %d",
					step, piece, expected[piece], op.Dst)
			}
			cross := l.SlotRank[op.Src] != l.SlotRank[op.Dst]
			if cross != op.CrossRank {
				return nil, fmt.Errorf("step %d copy: CrossRank flag is %v but ranks are %d -> %d",
					step, op.CrossRank, l.SlotRank[op.Src], l.SlotRank[op.Dst])
			}
			if cross {
				report.CrossRankMoves++
			}
			labels[op.Dst] = labels[op.Src]
			occupied[op.Dst] = true
			occupied[op.Src] = false
			report.Trace = append(report.Trace, TraceEntry{Op: op, Piece: labels[op.Dst]})

		case OpFlush:
			cap := l.TempCaps[op.Rank]
			if op.TempIndex < 0 || op.TempIndex >= cap {
				return nil, fmt.Errorf("step %d flush: temp index %d exceeds rank %d cap %d",
					step, op.TempIndex, op.Rank, cap)
			}
			if op.Dst < 0 || op.Dst >= n {
				return nil, fmt.Errorf("step %d flush: destination slot %d out of range", step, op.Dst)
			}
			piece := tempPiece[op.Rank][op.TempIndex]
			if piece == -1 {
				return nil, fmt.Errorf("step %d flush: rank %d temp %d is empty", step, op.Rank, op.TempIndex)
			}
			if occupied[op.Dst] {
				return nil, fmt.Errorf("step %d flush: destination slot %d is still occupied", step, op.Dst)
			}
			if expected[piece] != op.Dst {
				return nil, fmt.Errorf("step %d flush: staged piece from slot %d belongs in slot %d, not %d",
					step, piece, expected[piece], op.Dst)
			}
			cross := op.Rank != l.SlotRank[op.Dst]
			if cross != op.CrossRank {
				return nil, fmt.Errorf("step %d flush: CrossRank flag is %v but ranks are %d -> %d",
					step, op.CrossRank, op.Rank, l.SlotRank[op.Dst])
			}
			if cross {
				report.CrossRankMoves++
			}
			labels[op.Dst] = tempLabel[op.Rank][op.TempIndex]
			occupied[op.Dst] = true
			tempPiece[op.Rank][op.TempIndex] = -1
			report.Trace = append(report.Trace, TraceEntry{Op: op, Piece: labels[op.Dst]})

		default:
			return nil, fmt.Errorf("step %d: unknown op kind %d", step, op.Kind)
		}
	}

	// 最终校验：所有数据槽占用且标签正确，所有临时槽已释放。
	for s := 0; s < n; s++ {
		if !occupied[s] {
			return nil, fmt.Errorf("replay finished with data slot %d empty", s)
		}
		report.FinalLabels[s] = labels[s]
		// 目的槽 s 中的片段应来自 invDest[s]：完整核对其初始槽号、rank 与偏移。
		inv := -1
		for p, d := range l.Dest {
			if d == s {
				inv = p
				break
			}
		}
		want := initialLabel(l.SlotRank, inv)
		if labels[s].OriginSlot != inv || labels[s] != want {
			return nil, fmt.Errorf("slot %d label mismatch: got %+v want %+v", s, labels[s], want)
		}
	}
	for r, slots := range tempPiece {
		for t, p := range slots {
			if p != -1 {
				return nil, fmt.Errorf("replay finished with rank %d temp %d still occupied by piece from slot %d",
					r, t, p)
			}
		}
	}

	if l.Values != nil {
		report.FinalValues = make([]any, n)
		for s, lab := range report.FinalLabels {
			report.FinalValues[s] = l.Values[lab.OriginSlot]
		}
	}
	report.Ops = len(plan.Ops)
	if report.StagingWrites != plan.StagingWrites {
		return nil, fmt.Errorf("plan declared %d staging writes but replay observed %d",
			plan.StagingWrites, report.StagingWrites)
	}
	return report, nil
}
