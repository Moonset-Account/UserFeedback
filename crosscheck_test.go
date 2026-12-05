package badgetable

import (
	"reflect"
	"sort"
	"testing"
)

// bruteReadings 用最朴素的 DFS 枚举一台 FSM 在长度不超过 maxSyms
// 个符号内的全部 (工牌号, 完整词串) 组合，作为独立对照实现。
// 它直接在“符号 FSM + 词表”层面枚举，不经过词级 NFA 与同步积。
func bruteReadings(f *FSM, l Lexicon, maxSyms int) map[string][][]string {
	out := map[string][][]string{}
	var walk func(state int, badge []rune, words []string)
	walk = func(state int, badge []rune, words []string) {
		if f.Accepting[state] && len(badge) > 0 {
			key := string(badge)
			ws := append([]string{}, words...)
			out[key] = append(out[key], ws)
		}
		if len(badge) >= maxSyms {
			return
		}
		for _, t := range f.Transitions {
			if t.From != state {
				continue
			}
			for _, seq := range l[t.Symbol] {
				nextBadge := append(append([]rune{}, badge...), t.Symbol)
				nextWords := append(append([]string{}, words...), seq...)
				walk(t.To, nextBadge, nextWords)
			}
		}
	}
	walk(f.Start, nil, nil)
	return out
}

// joinKey 把词串转成可比较键。
func joinKey(ws []string) string {
	out := ""
	for i, w := range ws {
		if i > 0 {
			out += "\x00"
		}
		out += w
	}
	return out
}

// bruteConflicts 合并两台 FSM 的朴素枚举，按完整词串分组，
// 返回“同一词串对应两张不同工牌”的全部冲突词串（限枚举深度内）。
func bruteConflicts(f1, f2 *FSM, l Lexicon, maxSyms int) map[string][]string {
	r1 := bruteReadings(f1, l, maxSyms)
	r2 := bruteReadings(f2, l, maxSyms)
	wordToBadges := map[string]map[string]bool{}
	ingest := func(rs map[string][][]string) {
		for badge, seqs := range rs {
			for _, ws := range seqs {
				k := joinKey(ws)
				if wordToBadges[k] == nil {
					wordToBadges[k] = map[string]bool{}
				}
				wordToBadges[k][badge] = true
			}
		}
	}
	ingest(r1)
	ingest(r2)
	conflicts := map[string][]string{}
	for k, badges := range wordToBadges {
		if len(badges) >= 2 {
			list := make([]string, 0, len(badges))
			for b := range badges {
				list = append(list, b)
			}
			sort.Strings(list)
			conflicts[k] = list
		}
	}
	return conflicts
}

// TestCrossCheckAgainstBruteForce 对多组合成规则，比较同步积 BFS
// 给出的最短歧义与朴素枚举在有限深度内发现的最短冲突是否一致。
func TestCrossCheckAgainstBruteForce(t *testing.T) {
	cases := []struct {
		name string
		l    Lexicon
		f1   *FSM
		f2   *FSM
	}{
		{
			name: "no-conflict-single-words",
			l:    Lexicon{'1': {{"one"}}, '2': {{"two"}}, '9': {{"niner"}}},
			f1:   newFSM(1, 0).acceptState(0).edge(0, '1', 0).edge(0, '2', 0).build(),
			f2:   newFSM(2, 0).acceptState(1).edge(0, '9', 1).build(),
		},
		{
			name: "intra-and-cross-homophone",
			l: Lexicon{
				'1': {{"one"}},
				'2': {{"two"}},
				'X': {{"one", "two"}},
			},
			f1: newFSM(3, 0).acceptState(2).
				edge(0, '1', 1).edge(1, '2', 2).edge(0, 'X', 2).build(),
			f2: newFSM(2, 0).acceptState(1).edge(0, '1', 1).build(),
		},
		{
			name: "boundary-shift",
			l: Lexicon{
				'1': {{"a"}, {"a", "x"}},
				'2': {{"y"}, {"y", "b"}},
				'A': {{"a"}},
				'B': {{"x", "y"}, {"b"}},
			},
			f1: newFSM(3, 0).acceptState(2).edge(0, '1', 1).edge(1, '2', 2).build(),
			f2: newFSM(3, 0).acceptState(2).edge(0, 'A', 1).edge(1, 'B', 2).build(),
		},
		{
			name: "cyclic-homophone",
			l: Lexicon{
				'1': {{"one"}},
				'2': {{"two"}},
				'X': {{"one", "two"}},
			},
			f1: newFSM(1, 0).acceptState(0).edge(0, '1', 0).edge(0, '2', 0).build(),
			f2: newFSM(1, 0).acceptState(0).edge(0, 'X', 0).build(),
		},
		{
			name: "multi-symbol-queue",
			l: Lexicon{
				'1': {{"one"}},
				'2': {{"two"}},
				'3': {{"three"}},
				'P': {{"one", "two", "three"}},
				'Q': {{"two", "three"}},
			},
			f1: newFSM(7, 0).acceptState(6).
				edge(0, '1', 1).edge(1, '2', 2).edge(2, '3', 3).
				edge(3, '1', 4).edge(4, '2', 5).edge(5, '3', 6).build(),
			f2: newFSM(3, 0).acceptState(2).edge(0, 'P', 1).edge(1, 'P', 2).build(),
		},
	}

	const depth = 6
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			amb, err := FindAmbiguity(tc.l, tc.f1, tc.f2)
			if err != nil {
				t.Fatalf("FindAmbiguity: %v", err)
			}
			brute := bruteConflicts(tc.f1, tc.f2, tc.l, depth)

			// 计算朴素枚举内的最短冲突词串。
			var shortestKey string
			shortestLen := 1 << 30
			for k := range brute {
				n := 0
				for i := 0; i < len(k); i++ {
					if k[i] == 0 {
						n++
					}
				}
				n++
				if n < shortestLen {
					shortestLen = n
					shortestKey = k
				}
			}

			if shortestKey == "" {
				if amb != nil {
					t.Fatalf("brute force found no conflict within depth %d, but BFS reported %+v", depth, amb)
				}
				return
			}
			if amb == nil {
				t.Fatalf("brute force found conflict %q, BFS found none", shortestKey)
			}
			bfsKey := joinKey(amb.Words)
			if bfsKey != shortestKey {
				t.Fatalf("shortest mismatch: BFS=%q brute=%q", bfsKey, shortestKey)
			}
			badges := []string{amb.First.Badge, amb.Second.Badge}
			sort.Strings(badges)
			if !reflect.DeepEqual(badges, brute[shortestKey]) {
				t.Fatalf("badges mismatch: BFS=%v brute=%v", badges, brute[shortestKey])
			}
			// 命中结果的逐段切词必须通过词表真实性校验。
			if !validateAmbiguity(amb, tc.l) {
				t.Fatalf("ambiguity failed lexicon validation: %+v", amb)
			}
		})
	}
}

// TestSameBadgeSegmentationsNeverConflict 专门强化“同号多切词不算
// 冲突”：构造大量同号异切词场景，确认 BFS 绝不把它们报成歧义。
func TestSameBadgeSegmentationsNeverConflict(t *testing.T) {
	l := Lexicon{
		'1': {{"one"}, {"oh", "one"}},
		'2': {{"two"}, {"too", "two"}},
	}
	f := newFSM(1, 0).acceptState(0).edge(0, '1', 0).edge(0, '2', 0).build()
	assertNoAmbiguity(t, l, f, f)

	// 同一词串若能由多张不同工牌读出则必须被解码器标记；
	// 同号不同切法在 AllReadings 中按工牌号去重为一条。
	d, _ := NewDecoder(l, f, f)
	rs := d.AllReadings([]string{"oh", "one", "too", "two"})
	if len(rs) != 1 || rs[0].Badge != "12" {
		t.Fatalf("same badge multi-segmentation should dedupe to one, got %+v", rs)
	}
}
