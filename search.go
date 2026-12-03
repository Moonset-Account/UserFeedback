package inplaceswap

// search.go 提供一个独立于循环构造的穷举规划器：它直接在“片段位置 + 空闲
// 数据槽 + 临时槽占用”的状态空间上做带记忆化的迭代加深搜索，以暂存写次数
// 为第一优化目标。它不依赖循环分解结论，因此可在测试中与 PlanLayout 的
// 构造式结果互相印证（可行性与最少暂存写次数必须一致）。

const emptyPos int32 = -1

// stateKey 是搜索状态的规范化快照。
type stateKey struct {
	// pieceAt[s] 是数据槽 s 中片段的标签（= 初始槽号），-1 表示空闲。
	pieceAt [12]int32
	// temps 以“临时位置*16 + 片段标签”紧凑保存所有被占用的临时槽，按位置
	// 升序排列，其余填 -1。同时处于临时槽中的片段不超过 n（≤12）个。
	temps [12]int32
}

// PlanLayoutBySearch 用穷举搜索生成最少暂存写计划。它不依赖循环分解的
// 可行性结论：以“非平凡循环数”为纯结构性上界做迭代加深——任何可行布局
// 都存在每循环至多一次暂存写的方案，因此在该上界内仍搜不到即独立判定为
// 不可行，返回 ErrInfeasible。
func PlanLayoutBySearch(l *Layout) (*Plan, error) {
	n, err := l.validate()
	if err != nil {
		return nil, err
	}
	upper := len(cycles(l.Dest))

	// 有效临时槽上限：超过 n 的容量没有意义（总共只有 n 个片段）。
	maxRank := Rank(0)
	for _, r := range l.SlotRank {
		if r > maxRank {
			maxRank = r
		}
	}
	effCaps := make(map[Rank]int)
	for r := Rank(0); r <= maxRank; r++ {
		c := l.TempCaps[r]
		if c > n {
			c = n
		}
		effCaps[r] = c
	}
	stride := n // 临时位置编码：n + int(rank)*stride + tempIndex

	invDest := make([]int, n) // invDest[d] = 目标为槽 d 的片段标签
	for p, d := range l.Dest {
		invDest[d] = p
	}

	// 初始状态：片段 p 位于数据槽 p。
	var key stateKey
	for s := 0; s < n; s++ {
		key.pieceAt[s] = int32(s)
	}
	for i := range key.temps {
		key.temps[i] = emptyPos
	}

	var best []Op
	for limit := 0; limit <= upper; limit++ {
		memo := make(map[stateKey]int)
		path := make([]Op, 0, 2*n)
		if ops, ok := dfs(l, n, stride, effCaps, invDest, key, memo, path, 0, limit); ok {
			best = ops
			break
		}
	}
	if best == nil {
		return nil, ErrInfeasible
	}
	plan := &Plan{Ops: best, StagingWrites: 0}
	for _, op := range best {
		if op.Kind == OpStage {
			plan.StagingWrites++
		}
	}
	return plan, nil
}

// dfs 在暂存写不超过 limit 的前提下搜索目标状态。返回完整动作序列（含 path
// 前缀）。memo[key] 记录到达该状态时见过的最少暂存写次数，用于剪枝。
func dfs(l *Layout, n, stride int, effCaps map[Rank]int, invDest []int, key stateKey, memo map[stateKey]int, path []Op, staging, limit int) ([]Op, bool) {
	if staging > limit {
		return nil, false
	}
	if prev, seen := memo[key]; seen && prev <= staging {
		return nil, false
	}
	memo[key] = staging

	// 目标：数据槽 s 中持有目标为 s 的片段（标签 invDest[s]），且临时槽全空。
	done := true
	for s := 0; s < n; s++ {
		if key.pieceAt[s] != int32(invDest[s]) {
			done = false
			break
		}
	}
	if done {
		for _, v := range key.temps {
			if v != emptyPos {
				done = false
				break
			}
		}
	}
	if done {
		out := make([]Op, len(path))
		copy(out, path)
		return out, true
	}

	posOf := make([]int32, n)
	for p := range posOf {
		posOf[p] = emptyPos
	}
	for s := 0; s < n; s++ {
		if p := key.pieceAt[s]; p != emptyPos {
			posOf[p] = int32(s)
		}
	}
	tempEntries := make([][2]int, 0, n) // {临时位置, 片段标签}
	usedTempPos := make(map[int]bool)
	for _, v := range key.temps {
		if v == emptyPos {
			continue
		}
		pos := int(v) / 16
		p := int(v) % 16
		tempEntries = append(tempEntries, [2]int{pos, p})
		posOf[p] = int32(pos)
		usedTempPos[pos] = true
	}

	// 分支 1（零暂存写）：把临时槽中的片段 flush 到其最终目的槽。
	for _, e := range tempEntries {
		tempPos, p := e[0], e[1]
		dst := l.Dest[p]
		if key.pieceAt[dst] != emptyPos {
			continue
		}
		tempRank := Rank((tempPos - n) / stride)
		tempIdx := (tempPos - n) % stride
		nk := key
		nk.pieceAt[dst] = int32(p)
		nk = removeTemp(nk, tempPos)
		op := Op{Kind: OpFlush, Dst: dst, Rank: tempRank, TempIndex: tempIdx,
			CrossRank: tempRank != l.SlotRank[dst]}
		if got, ok := dfs(l, n, stride, effCaps, invDest, nk, memo, append(path, op), staging, limit); ok {
			return got, true
		}
	}

	// 分支 2（零暂存写）：对每个空闲数据槽，把“目的恰为该槽”的片段从其
	// 当前所在数据槽直接复制过来。
	for d := 0; d < n; d++ {
		if key.pieceAt[d] != emptyPos {
			continue
		}
		p := invDest[d]
		srcPos := posOf[p]
		if srcPos == emptyPos || int(srcPos) >= n || int(srcPos) == d {
			continue // 片段在临时槽中（走 flush 分支）或已在目的槽
		}
		src := int(srcPos)
		nk := key
		nk.pieceAt[src] = emptyPos
		nk.pieceAt[d] = int32(p)
		op := Op{Kind: OpCopy, Src: src, Dst: d,
			CrossRank: l.SlotRank[src] != l.SlotRank[d]}
		if got, ok := dfs(l, n, stride, effCaps, invDest, nk, memo, append(path, op), staging, limit); ok {
			return got, true
		}
	}

	// 分支 3（消耗一次暂存写）：把本地数据槽中的片段写入其 rank 的最低空闲临时槽。
	if staging < limit {
		for s := 0; s < n; s++ {
			p := key.pieceAt[s]
			if p == emptyPos {
				continue
			}
			rank := l.SlotRank[s]
			cap := effCaps[rank]
			j := -1
			for t := 0; t < cap; t++ {
				pos := n + int(rank)*stride + t
				if !usedTempPos[pos] {
					j = t
					break
				}
			}
			if j < 0 {
				continue
			}
			tempPos := n + int(rank)*stride + j
			nk := key
			nk.pieceAt[s] = emptyPos
			nk = addTemp(nk, tempPos, int(p))
			op := Op{Kind: OpStage, Src: s, Rank: rank, TempIndex: j}
			if got, ok := dfs(l, n, stride, effCaps, invDest, nk, memo, append(path, op), staging+1, limit); ok {
				return got, true
			}
		}
	}
	return nil, false
}

// addTemp 返回加入一个被占用临时槽后的规范化 key（按临时位置升序）。
func addTemp(key stateKey, tempPos, piece int) stateKey {
	packed := int32(tempPos*16 + piece)
	for i := 0; i < 12; i++ {
		if key.temps[i] == emptyPos || key.temps[i] > packed {
			copy(key.temps[i+1:], key.temps[i:11])
			key.temps[i] = packed
			return key
		}
	}
	return key // 容量上不可能发生：临时片段数 ≤ n ≤ 12
}

// removeTemp 返回释放指定临时槽后的 key。
func removeTemp(key stateKey, tempPos int) stateKey {
	for i := 0; i < 12; i++ {
		v := key.temps[i]
		if v != emptyPos && int(v)/16 == tempPos {
			copy(key.temps[i:], key.temps[i+1:])
			key.temps[11] = emptyPos
			return key
		}
	}
	return key
}
