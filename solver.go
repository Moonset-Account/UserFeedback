package retention

import (
	"errors"
	"fmt"
	"math/bits"
	"sort"
)

// ErrInfeasible 表示不存在满足全部查询与不可区分约束的可执行方案。
var ErrInfeasible = errors.New("retention: no feasible retention plan")

// versionSpec 是一个版本区间的静态描述。
type versionSpec struct {
	deadline  int64    // 该版本生效的截止点，首版为 -1
	active    []string // 仍有效用途 ID（字典序）
	require   uint64   // 有效用途全部查询所需项的掩码（并集）
	forbidden uint64   // 已到期用途表单对上取值不同的项掩码
	weight    int64
}

// PlanRetention 求解保留期转换问题，返回总占用最小的可执行方案。
//
// 求解方式为精确动态规划：状态空间为物理保留项的子集（掩码上限 64 项，
// 精确求解的实用上限为 24 项），对每个版本枚举可行子集，版本间施加“只能
// 依赖前一版仍保留/可重新派生值”的迁移约束，取加权总占用最小者；体积与
// 迁移历史相同时按保留项字典序打破平局，保证结果完全确定。
func PlanRetention(in Input) (*Plan, error) {
	cm, err := compile(in)
	if err != nil {
		return nil, err
	}
	if len(in.Purposes) == 0 {
		return nil, errors.New("retention: at least one purpose is required")
	}
	versions, err := cm.buildVersions(in)
	if err != nil {
		return nil, err
	}

	n := cm.n
	size := make([]int, n)
	for u := 0; u < n; u++ {
		size[u] = cm.items[u].item.Size
	}
	subsetSize := make([]int, 1<<uint(n))
	for mask := 1; mask < len(subsetSize); mask++ {
		bit := bits.TrailingZeros(uint(mask))
		subsetSize[mask] = subsetSize[mask&(mask-1)] + size[bit]
	}

	// feasible[v][mask]：保留集合在第 v 版是否可行（查询覆盖 + 不可区分）。
	// 注意各版本约束不同，可行性必须逐版本判定，不能跨版本取交集。
	feasible := make([][]bool, len(versions))
	for v, vs := range versions {
		feasible[v] = make([]bool, 1<<uint(n))
		for mask := 0; mask < 1<<uint(n); mask++ {
			m := uint64(mask)
			cl := cm.closure[m]
			feasible[v][mask] = cl&vs.require == vs.require && m&vs.forbidden == 0
		}
	}

	// dp[v]：到达第 v 版各可行保留集合时的最小总占用。
	type state struct {
		cost int64
		prev uint64
		ok   bool
	}
	dp := make([][]state, len(versions))
	for v := range versions {
		dp[v] = make([]state, 1<<uint(n))
	}
	full := uint64(1<<uint(n)) - 1
	var rawMask uint64
	for u, ci := range cm.items {
		if !ci.derived {
			rawMask |= 1 << uint(u)
		}
	}
	keyOrder := cm.idOrder()
	anyInitial := false
	for mask := uint64(0); mask <= full; mask++ {
		if !feasible[0][mask] || mask&rawMask != rawMask {
			continue
		}
		dp[0][mask] = state{cost: int64(subsetSize[mask]) * versions[0].weight, prev: mask, ok: true}
		anyInitial = true
	}
	if !anyInitial {
		return nil, fmt.Errorf("%w: initial version has no feasible storage set", ErrInfeasible)
	}

	for v := 1; v < len(versions); v++ {
		any := false
		for mask := uint64(0); mask <= full; mask++ {
			if !feasible[v][mask] {
				continue
			}
			best := int64(-1)
			var bestPrev uint64
			// 迁移约束：新集合的每一项都必须在前一版的派生闭包内。
			// 前一版通常是新集合的超集（如原始字段迁移为派生指标），
			// 因此必须遍历全部前一版状态，而不能只枚举新集合的子集。
			for prev := uint64(0); prev <= full; prev++ {
				if !dp[v-1][prev].ok || mask&^cm.closure[prev] != 0 {
					continue
				}
				cand := dp[v-1][prev].cost + int64(subsetSize[mask])*versions[v].weight
				if best < 0 || cand < best ||
					(cand == best && subsetKey(prev, keyOrder) < subsetKey(bestPrev, keyOrder)) {
					best = cand
					bestPrev = prev
				}
			}
			if best >= 0 {
				dp[v][mask] = state{cost: best, prev: bestPrev, ok: true}
				any = true
			}
		}
		if !any {
			return nil, fmt.Errorf("%w: version at deadline %d is unreachable",
				ErrInfeasible, versions[v].deadline)
		}
	}

	// 选择末版最优集合（平局按保留项 ID 字典序）。
	var endMask uint64
	bestCost := int64(-1)
	for mask := uint64(0); mask <= full; mask++ {
		if !dp[len(versions)-1][mask].ok {
			continue
		}
		c := dp[len(versions)-1][mask].cost
		if bestCost < 0 || c < bestCost ||
			(c == bestCost && subsetKey(mask, keyOrder) < subsetKey(endMask, keyOrder)) {
			bestCost = c
			endMask = mask
		}
	}

	// 回溯各版本保留集合。
	masks := make([]uint64, len(versions))
	masks[len(versions)-1] = endMask
	for v := len(versions) - 1; v >= 1; v-- {
		masks[v-1] = dp[v][masks[v]].prev
	}

	return cm.buildPlan(versions, masks, subsetSize, bestCost)
}

// idOrder 返回按存储项 ID 字典序排列的项下标。
func (cm *compiledModel) idOrder() []int {
	order := make([]int, cm.n)
	for i := range order {
		order[i] = i
	}
	sort.Slice(order, func(i, j int) bool {
		return cm.items[order[i]].item.ID < cm.items[order[j]].item.ID
	})
	return order
}

// subsetKey 生成子集的定长字典序键（按存储项 ID 字典序排列后的位串）。
func subsetKey(mask uint64, idOrder []int) string {
	b := make([]byte, len(idOrder))
	for k, u := range idOrder {
		if mask&(1<<uint(u)) != 0 {
			b[k] = '1'
		} else {
			b[k] = '0'
		}
	}
	return string(b)
}

// buildVersions 按截止时间切分版本并推导需求/禁止掩码与权重。
func (cm *compiledModel) buildVersions(in Input) ([]versionSpec, error) {
	purposes := append([]Purpose(nil), in.Purposes...)
	for i, p := range purposes {
		if p.ID == "" {
			return nil, fmt.Errorf("retention: purpose at index %d has empty ID", i)
		}
		if p.Deadline <= 0 {
			return nil, fmt.Errorf("retention: purpose %q has non-positive deadline %d", p.ID, p.Deadline)
		}
	}
	// 截止点去重并升序排列。
	deadlineSet := map[int64]bool{}
	var deadlines []int64
	for _, p := range purposes {
		if !deadlineSet[p.Deadline] {
			deadlineSet[p.Deadline] = true
			deadlines = append(deadlines, p.Deadline)
		}
	}
	sort.Slice(deadlines, func(i, j int) bool { return deadlines[i] < deadlines[j] })

	weightByDeadline := map[int64]int64{}
	for _, w := range in.Weights {
		if w.Weight <= 0 {
			return nil, fmt.Errorf("retention: weight for deadline %d must be positive", w.Deadline)
		}
		if _, ok := weightByDeadline[w.Deadline]; ok {
			return nil, fmt.Errorf("retention: duplicate weight for deadline %d", w.Deadline)
		}
		weightByDeadline[w.Deadline] = w.Weight
	}

	// 校验不可区分表单对并预取掩码。
	pairMasks := make([][]uint64, len(purposes))
	for i, p := range purposes {
		for _, pr := range p.MergePairs {
			if _, ok := cm.formIndex[pr.FormA]; !ok {
				return nil, fmt.Errorf("retention: purpose %q references unknown form %q", p.ID, pr.FormA)
			}
			if _, ok := cm.formIndex[pr.FormB]; !ok {
				return nil, fmt.Errorf("retention: purpose %q references unknown form %q", p.ID, pr.FormB)
			}
			if pr.FormA == pr.FormB {
				return nil, fmt.Errorf("retention: purpose %q declares a form pair with itself", p.ID)
			}
			pairMasks[i] = append(pairMasks[i], cm.diff[pairKey(pr.FormA, pr.FormB)])
		}
	}
	// 校验查询所需项。
	for _, p := range purposes {
		for _, q := range p.Queries {
			for _, need := range q.Needs {
				if _, ok := cm.itemIndex[need]; !ok {
					return nil, fmt.Errorf("retention: purpose %q query %q needs unknown item %q", p.ID, q.ID, need)
				}
			}
		}
	}

	nVersions := len(deadlines) + 1
	versions := make([]versionSpec, nVersions)
	prev := int64(0)
	for v := 0; v < nVersions; v++ {
		var deadline int64 = -1
		if v > 0 {
			deadline = deadlines[v-1]
		}
		vs := versionSpec{deadline: deadline}
		var active, expired []int
		for i, p := range purposes {
			if p.Deadline > deadline {
				active = append(active, i)
			} else {
				expired = append(expired, i)
			}
		}
		sort.Ints(active)
		sort.Ints(expired)
		for _, i := range active {
			vs.active = append(vs.active, purposes[i].ID)
			for _, q := range purposes[i].Queries {
				for _, need := range q.Needs {
					vs.require |= 1 << uint(cm.itemIndex[need])
				}
			}
		}
		for _, i := range expired {
			for _, dm := range pairMasks[i] {
				vs.forbidden |= dm
			}
		}
		if v == 0 {
			// 首版权重：显式键 -1（或 0）优先，否则取首个截止点的时间差。
			if w, ok := weightByDeadline[-1]; ok {
				vs.weight = w
			} else if w, ok := weightByDeadline[0]; ok {
				vs.weight = w
			} else {
				vs.weight = deadlines[0] - prev
			}
		} else {
			d := deadlines[v-1]
			if w, ok := weightByDeadline[d]; ok {
				vs.weight = w
			} else if v < nVersions-1 {
				vs.weight = deadlines[v] - d
			} else {
				vs.weight = 1
			}
		}
		if vs.weight <= 0 {
			return nil, fmt.Errorf("retention: non-positive interval weight at deadline %d", deadline)
		}
		versions[v] = vs
		if v > 0 {
			prev = deadlines[v-1]
		}
	}
	return versions, nil
}

// buildPlan 依据回溯出的各版本掩码构造完整方案与逐表单迁移映射。
func (cm *compiledModel) buildPlan(versions []versionSpec, masks []uint64,
	subsetSize []int, total int64) (*Plan, error) {
	plan := &Plan{TotalOccupancy: total}
	formIDs := make([]string, 0, len(cm.forms))
	for _, f := range cm.forms {
		formIDs = append(formIDs, f.ID)
	}
	sort.Strings(formIDs)

	plan.Versions = make([]VersionPlan, len(versions))
	for v, vs := range versions {
		mask := masks[v]
		vp := VersionPlan{
			Deadline:       vs.deadline,
			Stored:         cm.maskToIDs(mask),
			ActivePurposes: append([]string(nil), vs.active...),
			TotalSize:      subsetSize[mask],
			Weight:         vs.weight,
		}
		for _, fid := range formIDs {
			f := cm.formIndex[fid]
			rec := Record{FormID: fid, Values: map[string]int64{}}
			for u := 0; u < cm.n; u++ {
				if mask&(1<<uint(u)) != 0 {
					rec.Values[cm.items[u].item.ID] = cm.formValues[f][u]
				}
			}
			vp.Records = append(vp.Records, rec)
		}
		plan.Versions[v] = vp
	}

	plan.Migrations = make([]Migration, len(versions)-1)
	for v := 1; v < len(versions); v++ {
		oldMask, newMask := masks[v-1], masks[v]
		mig := Migration{
			FromDeadline: versions[v-1].deadline,
			ToDeadline:   versions[v].deadline,
		}
		for u := 0; u < cm.n; u++ {
			bit := uint64(1) << uint(u)
			if newMask&bit == 0 {
				continue
			}
			act := Action{ItemID: cm.items[u].item.ID, Retained: true}
			if oldMask&bit != 0 {
				act.Source = "retained"
			} else {
				act.Source = "derived:" + cm.items[u].item.Fn
			}
			mig.Actions = append(mig.Actions, act)
		}
		sort.Slice(mig.Actions, func(i, j int) bool { return mig.Actions[i].ItemID < mig.Actions[j].ItemID })

		for _, fid := range formIDs {
			f := cm.formIndex[fid]
			oldVals, newVals := map[string]int64{}, map[string]int64{}
			for u := 0; u < cm.n; u++ {
				bit := uint64(1) << uint(u)
				if oldMask&bit != 0 {
					oldVals[cm.items[u].item.ID] = cm.formValues[f][u]
				}
				if newMask&bit != 0 {
					newVals[cm.items[u].item.ID] = cm.formValues[f][u]
				}
			}
			mig.RecordMapping = append(mig.RecordMapping, RecordMapping{
				FormID: fid, OldValues: oldVals, NewValues: newVals,
			})
		}
		plan.Migrations[v-1] = mig
	}
	return plan, nil
}
