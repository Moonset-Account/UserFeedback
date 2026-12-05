package retention

import (
	"errors"
	"fmt"
	"hash/fnv"
	"sort"
)

// DerivationFunc 是确定性派生函数：给定全部输入项取值，返回派生值。
// 派生表是有限且确定的——相同输入永远产生相同输出。
type DerivationFunc func(inputs []int64) int64

// DerivationFuncs 返回内置的确定性派生表。
//
//   - sum:     所有输入之和
//   - min:     所有输入的最小值
//   - max:     所有输入的最大值
//   - count:   非零输入的个数
//   - bucket:  按 10 分桶（floor(v/10)*10，多输入先求和）
//   - bucket100: 按 100 分桶（floor(v/100)*100，多输入先求和）
//   - token:   FNV-1a 确定性令牌（只依赖输入值，不依赖表单身份）
func DerivationFuncs() map[string]DerivationFunc {
	return map[string]DerivationFunc{
		"sum": func(in []int64) int64 {
			var s int64
			for _, v := range in {
				s += v
			}
			return s
		},
		"min": func(in []int64) int64 {
			if len(in) == 0 {
				return 0
			}
			m := in[0]
			for _, v := range in[1:] {
				if v < m {
					m = v
				}
			}
			return m
		},
		"max": func(in []int64) int64 {
			if len(in) == 0 {
				return 0
			}
			m := in[0]
			for _, v := range in[1:] {
				if v > m {
					m = v
				}
			}
			return m
		},
		"count": func(in []int64) int64 {
			var c int64
			for _, v := range in {
				if v != 0 {
					c++
				}
			}
			return c
		},
		"bucket": func(in []int64) int64 {
			var s int64
			for _, v := range in {
				s += v
			}
			return (s / 10) * 10
		},
		"bucket100": func(in []int64) int64 {
			var s int64
			for _, v := range in {
				s += v
			}
			return (s / 100) * 100
		},
		"token": func(in []int64) int64 {
			h := fnv.New64a()
			var buf [8]byte
			for _, v := range in {
				for i := 0; i < 8; i++ {
					buf[i] = byte(v >> (uint(i) * 8))
				}
				_, _ = h.Write(buf[:])
			}
			return int64(h.Sum64())
		},
	}
}

// compiledItem 保存编译后的存储项信息。
type compiledItem struct {
	item    Item
	index   int
	inputs  []int // 输入项下标
	derived bool
}

// compiledModel 是编译后的问题模型，所有映射均以位掩码表示。
type compiledModel struct {
	items     []compiledItem
	n         int
	forms     []Form
	formIndex map[string]int
	itemIndex map[string]int
	order     []int // 派生项拓扑序（含全部项下标，原始字段在前）
	funcs     map[string]DerivationFunc
	// closure[mask] 为 mask 中存储项可重新派生的全部项（含自身）。
	closure []uint64
	// diff[pairKey] 为在该表单对上取值不同的项掩码。
	diff map[string]uint64
	// formValues[f] 为表单 f 上全部项（含派生项）的取值。
	formValues [][]int64
}

// topoOrder 计算存储项的拓扑顺序并检测循环与未知引用。
func topoOrder(items []Item, idx map[string]int) ([]int, error) {
	const (
		white = 0
		gray  = 1
		black = 2
	)
	color := make([]int, len(items))
	var order []int
	var visit func(int) error
	visit = func(u int) error {
		if color[u] == gray {
			return fmt.Errorf("retention: derivation cycle detected at item %q", items[u].ID)
		}
		if color[u] == black {
			return nil
		}
		color[u] = gray
		for _, in := range items[u].Inputs {
			v, ok := idx[in]
			if !ok {
				return fmt.Errorf("retention: item %q depends on unknown item %q", items[u].ID, in)
			}
			if err := visit(v); err != nil {
				return err
			}
		}
		color[u] = black
		order = append(order, u)
		return nil
	}
	// 固定字典序遍历，保证错误信息与派生顺序确定。
	ids := make([]string, 0, len(items))
	for id := range idx {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	for _, id := range ids {
		if err := visit(idx[id]); err != nil {
			return nil, err
		}
	}
	return order, nil
}

// compile 校验输入并构建编译模型（含全部表单上的派生取值）。
func compile(in Input) (*compiledModel, error) {
	if len(in.Items) == 0 {
		return nil, errors.New("retention: at least one storage item is required")
	}
	if len(in.Forms) == 0 {
		return nil, errors.New("retention: at least one form is required")
	}
	// MaxSolverItems 是精确子集 DP 的实用规模上限（指数状态空间）。
	const MaxSolverItems = 24
	if len(in.Items) > MaxSolverItems {
		return nil, fmt.Errorf("retention: solver supports at most %d items, got %d",
			MaxSolverItems, len(in.Items))
	}
	funcs := DerivationFuncs()
	idx := map[string]int{}
	for i, it := range in.Items {
		if it.ID == "" {
			return nil, fmt.Errorf("retention: item at index %d has empty ID", i)
		}
		if _, dup := idx[it.ID]; dup {
			return nil, fmt.Errorf("retention: duplicate item ID %q", it.ID)
		}
		if it.Size < 0 {
			return nil, fmt.Errorf("retention: item %q has negative size %d", it.ID, it.Size)
		}
		idx[it.ID] = i
	}
	for i, it := range in.Items {
		if len(it.Inputs) == 0 {
			if it.Fn != "" {
				return nil, fmt.Errorf("retention: raw field %q must not declare a function", it.ID)
			}
			continue
		}
		if it.Fn == "" {
			return nil, fmt.Errorf("retention: derived item %q must declare a function", it.ID)
		}
		if _, ok := funcs[it.Fn]; !ok {
			return nil, fmt.Errorf("retention: item %q uses unknown derivation function %q", it.ID, it.Fn)
		}
		seen := map[string]bool{}
		for _, inp := range it.Inputs {
			if _, ok := idx[inp]; !ok {
				return nil, fmt.Errorf("retention: item %q depends on unknown item %q", it.ID, inp)
			}
			if inp == it.ID {
				return nil, fmt.Errorf("retention: derivation cycle detected at item %q", it.ID)
			}
			if seen[inp] {
				return nil, fmt.Errorf("retention: item %q lists duplicate input %q", it.ID, inp)
			}
			seen[inp] = true
		}
		_ = i
	}
	order, err := topoOrder(in.Items, idx)
	if err != nil {
		return nil, err
	}

	formIdx := map[string]int{}
	for f, form := range in.Forms {
		if form.ID == "" {
			return nil, fmt.Errorf("retention: form at index %d has empty ID", f)
		}
		if _, dup := formIdx[form.ID]; dup {
			return nil, fmt.Errorf("retention: duplicate form ID %q", form.ID)
		}
		formIdx[form.ID] = f
	}

	cm := &compiledModel{
		n:         len(in.Items),
		forms:     in.Forms,
		formIndex: formIdx,
		itemIndex: idx,
		order:     order,
		funcs:     funcs,
		diff:      map[string]uint64{},
	}
	cm.items = make([]compiledItem, len(in.Items))
	for i, it := range in.Items {
		ci := compiledItem{item: it, index: i, derived: len(it.Inputs) > 0}
		for _, inp := range it.Inputs {
			ci.inputs = append(ci.inputs, idx[inp])
		}
		cm.items[i] = ci
	}

	// 逐表单按拓扑序求值全部派生项。
	cm.formValues = make([][]int64, len(in.Forms))
	for f, form := range in.Forms {
		vals := make([]int64, len(in.Items))
		for _, u := range order {
			ci := cm.items[u]
			if !ci.derived {
				v, ok := form.Values[ci.item.ID]
				if !ok {
					return nil, fmt.Errorf("retention: form %q is missing raw field %q", form.ID, ci.item.ID)
				}
				vals[u] = v
				continue
			}
			ins := make([]int64, len(ci.inputs))
			for k, p := range ci.inputs {
				ins[k] = vals[p]
			}
			vals[u] = funcs[ci.item.Fn](ins)
		}
		cm.formValues[f] = vals
	}

	// 预计算每个表单对上取值不同的项掩码。
	for f1 := 0; f1 < len(in.Forms); f1++ {
		for f2 := f1 + 1; f2 < len(in.Forms); f2++ {
			var d uint64
			for u := 0; u < cm.n; u++ {
				if cm.formValues[f1][u] != cm.formValues[f2][u] {
					d |= 1 << uint(u)
				}
			}
			cm.diff[pairKey(in.Forms[f1].ID, in.Forms[f2].ID)] = d
		}
	}

	// 预计算所有掩码的派生闭包。
	total := uint64(1) << uint(cm.n)
	cm.closure = make([]uint64, total)
	for mask := uint64(0); mask < total; mask++ {
		cm.closure[mask] = cm.computeClosure(mask)
	}
	return cm, nil
}

// pairKey 返回与表单对书写顺序无关的稳定键。
func pairKey(a, b string) string {
	if a < b {
		return a + "\x00" + b
	}
	return b + "\x00" + a
}

// computeClosure 按拓扑序把可由已保留项重新派生的项并入闭包。
func (cm *compiledModel) computeClosure(mask uint64) uint64 {
	avail := mask
	for _, u := range cm.order {
		if avail&(1<<uint(u)) != 0 {
			continue
		}
		ci := cm.items[u]
		if !ci.derived {
			continue
		}
		ok := true
		for _, p := range ci.inputs {
			if avail&(1<<uint(p)) == 0 {
				ok = false
				break
			}
		}
		if ok {
			avail |= 1 << uint(u)
		}
	}
	return avail
}

// maskToIDs 把位掩码转换为字典序 ID 列表。
func (cm *compiledModel) maskToIDs(mask uint64) []string {
	var ids []string
	for u := 0; u < cm.n; u++ {
		if mask&(1<<uint(u)) != 0 {
			ids = append(ids, cm.items[u].item.ID)
		}
	}
	sort.Strings(ids)
	return ids
}
