package ringsim

import "fmt"

// CausalEvent 是参与交错枚举的一个独立事件。
type CausalEvent struct {
	// ID 是该事件在本次枚举内的唯一短标识（通常用数组下标）。
	ID int
	// Event 是实际投递给模拟器的输入事件。
	Event Event
	// After 列出必须先于本事件处理的事件 ID（因果前驱）。
	After []int
}

// InterleavingReport 汇总一次交错枚举的结果。
type InterleavingReport struct {
	TotalInterleavings int      // 满足因果偏序的全序（线性化）数量
	Violating          int      // 出现违例的交错数量
	ViolationTypes     []string // 出现过的违例类型（去重、有序）
	// ShortestViolatingPrefix 是定位到的最短违例前缀：前缀事件的 ID 顺序。
	ShortestViolatingPrefix []int
	// ShortestViolationType 是该最短前缀对应的违例类型。
	ShortestViolationType string
	// PrefixEventCount 是最短前缀长度。
	PrefixEventCount int
	// LimitReached 为 true 时表示交错数超过上限被截断。
	LimitReached bool
}

// MaxEnumerateEvents 是单次枚举接受的最大事件数（超过返回错误，避免组合爆炸）。
const MaxEnumerateEvents = 10

// EnumerateInterleavings 从 base 快照出发，枚举 events 集合所有保留因果次序的
// 合法交错；对每个交错独立续跑，统计双持权/无请求却重复发送等违例，
// 并定位产生违例的最短前缀。base 不会被修改。limit<=0 表示使用默认上限。
func EnumerateInterleavings(base *Snapshot, events []CausalEvent, limit int) (*InterleavingReport, error) {
	if len(events) > MaxEnumerateEvents {
		return nil, fmt.Errorf("ringsim: too many events to enumerate (%d > %d)", len(events), MaxEnumerateEvents)
	}
	if limit <= 0 {
		limit = 50000
	}
	indexByID := map[int]int{}
	indeg := make([]int, len(events))
	successors := make([][]int, len(events))
	for i, e := range events {
		if _, dup := indexByID[e.ID]; dup {
			return nil, fmt.Errorf("ringsim: duplicate causal event id %d", e.ID)
		}
		indexByID[e.ID] = i
	}
	for i, e := range events {
		for _, pred := range e.After {
			j, ok := indexByID[pred]
			if !ok {
				return nil, fmt.Errorf("ringsim: event %d depends on unknown event %d", e.ID, pred)
			}
			if j == i {
				return nil, fmt.Errorf("ringsim: event %d cannot depend on itself", e.ID)
			}
			successors[j] = append(successors[j], i)
			indeg[i]++
		}
	}

	report := &InterleavingReport{}
	seenTypes := map[string]bool{}
	chosen := make([]int, 0, len(events))
	used := make([]bool, len(events))

	var walk func(*Simulator)
	walk = func(sim *Simulator) {
		if len(chosen) == len(events) {
			report.TotalInterleavings++
			return
		}
		if report.TotalInterleavings >= limit {
			report.LimitReached = true
			return
		}
		// 每一层按事件 ID 顺序挑选可用节点，保证枚举确定且无重复线性化。
		for i := 0; i < len(events); i++ {
			if used[i] || indeg[i] != 0 {
				continue
			}
			used[i] = true
			chosen = append(chosen, events[i].ID)
			for _, sc := range successors[i] {
				indeg[sc]--
			}

			fork := sim.clone()
			fork.Step(events[i].Event)
			if v := firstViolation(fork); v != "" {
				report.TotalInterleavings++
				report.Violating++
				if !seenTypes[v] {
					seenTypes[v] = true
					report.ViolationTypes = append(report.ViolationTypes, v)
				}
				prefix := append([]int(nil), chosen...)
				if report.ShortestViolatingPrefix == nil || len(prefix) < len(report.ShortestViolatingPrefix) ||
					(len(prefix) == len(report.ShortestViolatingPrefix) && lexicographicallyLess(prefix, report.ShortestViolatingPrefix)) {
					report.ShortestViolatingPrefix = prefix
					report.ShortestViolationType = v
					report.PrefixEventCount = len(prefix)
				}
			} else {
				walk(fork)
			}

			for _, sc := range successors[i] {
				indeg[sc]++
			}
			chosen = chosen[:len(chosen)-1]
			used[i] = false
			if report.LimitReached {
				return
			}
		}
	}

	walk(base.Restore())

	// 违例类型按字典序输出，保证报告稳定。
	for i := 1; i < len(report.ViolationTypes); i++ {
		for j := i; j > 0 && report.ViolationTypes[j-1] > report.ViolationTypes[j]; j-- {
			report.ViolationTypes[j-1], report.ViolationTypes[j] = report.ViolationTypes[j], report.ViolationTypes[j-1]
		}
	}
	return report, nil
}

// firstViolation 返回模拟器轨迹中最近一次违例的类型；无违例返回空串。
func firstViolation(s *Simulator) string {
	var t string
	for _, o := range s.trace {
		if v, ok := o.(Violation); ok {
			t = v.Type
		}
	}
	return t
}

func lexicographicallyLess(a, b []int) bool {
	for i := range a {
		if i >= len(b) {
			return false
		}
		if a[i] != b[i] {
			return a[i] < b[i]
		}
	}
	return len(a) < len(b)
}
