package badgetable

import (
	"strconv"
	"strings"
)

// Segment 描述工牌上一个印刷符号及其对应的口述切词方式。
type Segment struct {
	// Symbol 是该段的印刷符号。
	Symbol rune
	// Words 是该符号实际被听成的词串（取自词表中的某一种读法）。
	Words []string
}

// BadgeReading 是一张合法工牌的一次完整读法还原结果。
type BadgeReading struct {
	// Badge 是按印刷符号顺序拼出的工牌号（每个符号一个 Unicode 字符）。
	Badge string
	// RuleSet 是该号段所属规则集编号：1 或 2。
	RuleSet int
	// Segments 是逐符号的切词方式；拼接各段 Words 即得到完整口述词串。
	Segments []Segment
}

// Ambiguity 是一次找到的听辨冲突：两张不同的合法工牌可被完整听成
// 同一串词。
type Ambiguity struct {
	// Words 是双方共同的完整口述词串，长度为词数。
	Words []string
	// First、Second 分别是两张工牌及其切词方式；RuleSet 标注来源规则集。
	First  BadgeReading
	Second BadgeReading
}

// penEntry 是积压队列中的一项：owner 为完成该符号的一方（1 或 2）。
type penEntry struct {
	owner int
	sym   rune
}

// config 是两台词级 NFA 同步积中的一个配置。
//
// q1、q2 为双方当前 NFA 状态（符号边界节点或携带 (owner,pos) 的
// 读音链状态）；differ 记录逐位比较中是否已发现两张工牌符号不同；
// pen 是 FIFO 积压队列，保存领先方已完成、等待落后方配对的符号。
//
// 有界性：一个符号的读音至多含 K 个词（K 为词表最长词串词数）。
// 落后方当前符号最多经过 K 个词必然完成并触发一次队首出队，
// 领先方在这 K 个词内至多完成 K 个符号，故队列长度恒不超过 K。
// 同步积配置数因此有限，与工牌号段总长度无关：FSM 循环不会让
// 搜索空间无限增长，无冲突时 BFS 也能正常结束。
type config struct {
	q1, q2 int
	differ bool
	pen    []penEntry
	// started1/started2 记录该方是否消费过至少一个真实词。
	// 空工牌不对应任何词串，不能参与口述词串配对。
	started1 bool
	started2 bool
}

// key 生成配置的可比较键，供 visited 集合使用。
func (c config) key() string {
	var b strings.Builder
	b.WriteString(strconv.Itoa(c.q1))
	b.WriteByte('|')
	b.WriteString(strconv.Itoa(c.q2))
	b.WriteByte('|')
	b.WriteString(strconv.FormatBool(c.differ))
	b.WriteByte('|')
	b.WriteString(strconv.FormatBool(c.started1))
	b.WriteByte('|')
	b.WriteString(strconv.FormatBool(c.started2))
	b.WriteByte('|')
	for _, e := range c.pen {
		b.WriteString(strconv.Itoa(e.owner))
		b.WriteByte(':')
		b.WriteRune(e.sym)
		b.WriteByte(',')
	}
	return b.String()
}

// parent 记录 BFS 中某个配置的来路。idle1/idle2 标注该步对应方
// 是否走节点空转边（该词由对方消费，不计入本方任何符号）。
type parent struct {
	prev    config
	word    string
	symbol1 rune
	symbol2 rune
	idle1   bool
	idle2   bool
}

// searchPair 在两台词级 NFA 的同步积上做按词 BFS。
//
// 每一步双方共同消费同一个词：有真实边则走真实边，仅一方有真实边
// 且另一方停在“读不出该词”的符号边界节点时，另一方空转等待。
// 到达双方均为接受节点、积压清空且 differ 为真的配置时即找到冲突。
// BFS 按词推进，首个通过校验的命中对应词数最少的共同词串。
func searchPair(l Lexicon, n1, n2 *wordNFA, rule1, rule2 int) (*Ambiguity, error) {
	start := config{q1: n1.start, q2: n2.start}
	visited := map[string]bool{start.key(): true}
	parents := map[string]parent{}
	queue := []config{start}
	capBound := n1.maxWordLen
	if n2.maxWordLen > capBound {
		capBound = n2.maxWordLen
	}

	for len(queue) > 0 {
		cur := queue[0]
		queue = queue[1:]

		// 接受判定：双方在符号边界节点、都接受、都真正读过词、
		// 积压已清空（两条符号序列完成逐位对齐），且逐位比较发现不同。
		if n1.isNode(cur.q1) && n2.isNode(cur.q2) &&
			cur.started1 && cur.started2 && len(cur.pen) == 0 &&
			n1.accepting[cur.q1] && n2.accepting[cur.q2] && cur.differ {
			amb := reconstruct(n1, n2, rule1, rule2, cur, parents)
			if validateAmbiguity(amb, l) {
				return amb, nil
			}
		}

		wordSet := map[string]bool{}
		for _, e := range n1.adj[cur.q1] {
			wordSet[e.word] = true
		}
		for _, e := range n2.adj[cur.q2] {
			wordSet[e.word] = true
		}
		words := make([]string, 0, len(wordSet))
		for w := range wordSet {
			words = append(words, w)
		}
		sortStrings(words)

		for _, w := range words {
			var e1s, e2s []nfaEdge
			for _, e := range n1.adj[cur.q1] {
				if e.word == w {
					e1s = append(e1s, e)
				}
			}
			for _, e := range n2.adj[cur.q2] {
				if e.word == w {
					e2s = append(e2s, e)
				}
			}
			if len(e1s) == 0 && len(e2s) == 0 {
				continue
			}
			// 空转闸门：仅当本方在符号边界节点、该节点读不出此词、
			// 且队列中没有归属本方的未配对符号时，才允许空转等待。
			idle1 := false
			if len(e1s) == 0 {
				if !n1.isNode(cur.q1) || hasWord(n1.adj[cur.q1], w) || penOwnedBy(cur.pen, 1) {
					continue
				}
				idle1 = true
				e1s = []nfaEdge{{word: w, to: cur.q1, symbol: 0}}
			}
			idle2 := false
			if len(e2s) == 0 {
				if !n2.isNode(cur.q2) || hasWord(n2.adj[cur.q2], w) || penOwnedBy(cur.pen, 2) {
					continue
				}
				idle2 = true
				e2s = []nfaEdge{{word: w, to: cur.q2, symbol: 0}}
			}

			for _, e1 := range e1s {
				for _, e2 := range e2s {
					next, err := advance(cur, e1, e2, n1, n2, capBound)
					if err != nil {
						return nil, err
					}
					if !idle1 {
						next.started1 = true
					}
					if !idle2 {
						next.started2 = true
					}
					if visited[next.key()] {
						continue
					}
					visited[next.key()] = true
					parents[next.key()] = parent{
						prev: cur, word: w,
						symbol1: e1.symbol, symbol2: e2.symbol,
						idle1: idle1, idle2: idle2,
					}
					queue = append(queue, next)
				}
			}
		}
	}
	return nil, nil
}

// penOwnedBy 报告积压队列中是否存在归属 owner 的未配对符号。
func penOwnedBy(pen []penEntry, owner int) bool {
	for _, e := range pen {
		if e.owner == owner {
			return true
		}
	}
	return false
}

// advance 依据双方各走一条边后的符号完成情况更新逐位比较状态。
//
// 边 symbol != 0 表示读音首词；目标回到节点状态才算完成一个符号。
// 队列只保存领先方符号，故各项归属相同：空队列时完成方入队，
// 非空时落后方完成即与队首配对出队；双方同时完成且队列非空时，
// 落后方新符号先配对出队、领先方新符号再入队，队列长度不变。
func advance(cur config, e1, e2 nfaEdge, n1, n2 *wordNFA, capBound int) (config, error) {
	next := config{
		q1: e1.to, q2: e2.to, differ: cur.differ,
		started1: cur.started1, started2: cur.started2,
	}
	next.pen = append(next.pen, cur.pen...)

	done1 := n1.isNode(e1.to) && e1.symbol != 0
	done2 := n2.isNode(e2.to) && e2.symbol != 0

	mark := func(diff bool) {
		if diff {
			next.differ = true
		}
	}
	push := func(owner int, sym rune) {
		next.pen = append(next.pen, penEntry{owner: owner, sym: sym})
	}
	popPair := func(sym rune) {
		mark(next.pen[0].sym != sym)
		next.pen = next.pen[1:]
	}

	switch {
	case done1 && done2:
		if len(next.pen) == 0 {
			mark(e1.symbol != e2.symbol)
		} else if next.pen[0].owner == 1 {
			popPair(e2.symbol)
			push(1, e1.symbol)
		} else {
			popPair(e1.symbol)
			push(2, e2.symbol)
		}
	case done1:
		if len(next.pen) == 0 {
			push(1, e1.symbol)
		} else {
			popPair(e1.symbol)
		}
	case done2:
		if len(next.pen) == 0 {
			push(2, e2.symbol)
		} else {
			popPair(e2.symbol)
		}
	}

	if len(next.pen) > capBound {
		return next, ErrQueueOverflow
	}
	return next, nil
}

// symWords 是回溯重建时使用的（符号, 词串）临时结构。
type symWords struct {
	sym   rune
	words []string
}

// reconstruct 沿 parent 链回溯，重建共同词串与两张工牌的逐符号切法。
// 空转步的词只属于对方，不进入本方缓冲。
func reconstruct(n1, n2 *wordNFA, rule1, rule2 int, target config, parents map[string]parent) *Ambiguity {
	var revWords []string
	var rev1, rev2 []symWords
	var buf1, buf2 []string

	cur := target
	startKey := (config{q1: n1.start, q2: n2.start}).key()
	for cur.key() != startKey {
		p := parents[cur.key()]
		revWords = append(revWords, p.word)

		if !p.idle1 {
			buf1 = append(buf1, p.word)
			if p.symbol1 != 0 {
				rev1 = append(rev1, symWords{sym: p.symbol1, words: reversedCopy(buf1)})
				buf1 = buf1[:0]
			}
		}
		if !p.idle2 {
			buf2 = append(buf2, p.word)
			if p.symbol2 != 0 {
				rev2 = append(rev2, symWords{sym: p.symbol2, words: reversedCopy(buf2)})
				buf2 = buf2[:0]
			}
		}
		cur = p.prev
	}

	reverseWords(revWords)
	reverseSym(rev1)
	reverseSym(rev2)

	return &Ambiguity{
		Words:  revWords,
		First:  buildReading(rule1, rev1),
		Second: buildReading(rule2, rev2),
	}
}

// validateAmbiguity 兜底校验：两张工牌的每段切词都必须是词表中该
// 符号真实存在的读法，且双方段词串拼接后逐词相同、词串非空。
func validateAmbiguity(amb *Ambiguity, l Lexicon) bool {
	joined := func(r BadgeReading) []string {
		var out []string
		for _, s := range r.Segments {
			out = append(out, s.Words...)
		}
		return out
	}
	j1 := joined(amb.First)
	j2 := joined(amb.Second)
	if len(j1) == 0 || !equalStrings(j1, j2) {
		return false
	}
	check := func(r BadgeReading) bool {
		for _, s := range r.Segments {
			prons, ok := l[s.Symbol]
			if !ok {
				return false
			}
			hit := false
			for _, pron := range prons {
				if equalStrings(pron, s.Words) {
					hit = true
					break
				}
			}
			if !hit {
				return false
			}
		}
		return true
	}
	return check(amb.First) && check(amb.Second)
}

func equalStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func reversedCopy(in []string) []string {
	out := make([]string, len(in))
	for i, w := range in {
		out[len(in)-1-i] = w
	}
	return out
}

func reverseWords(ws []string) {
	for i, j := 0, len(ws)-1; i < j; i, j = i+1, j-1 {
		ws[i], ws[j] = ws[j], ws[i]
	}
}

func reverseSym(s []symWords) {
	for i, j := 0, len(s)-1; i < j; i, j = i+1, j-1 {
		s[i], s[j] = s[j], s[i]
	}
}

func buildReading(rule int, sw []symWords) BadgeReading {
	runes := make([]rune, 0, len(sw))
	segs := make([]Segment, 0, len(sw))
	for _, item := range sw {
		runes = append(runes, item.sym)
		words := make([]string, len(item.words))
		copy(words, item.words)
		segs = append(segs, Segment{Symbol: item.sym, Words: words})
	}
	return BadgeReading{Badge: string(runes), RuleSet: rule, Segments: segs}
}

// FindAmbiguity 在两套合法号段规则与共享词表上寻找听辨冲突。
//
// 返回值：
//   - 找到冲突时返回词数最少的 Ambiguity（同词数时按规则集配对、
//     词串字典序稳定选取），err 为 nil；
//   - 不存在任何冲突时返回 (nil, nil)，此时可使用 NewUniqueDecoder
//     对任意新录入词串还原唯一工牌；
//   - 词表或状态机不合法时返回对应校验错误。
//
// 配对覆盖规则集1内部、规则集1与规则集2之间、规则集2内部三种来源；
// 同一张工牌的多种切词方式符号序列相同，differ 不会置位，不算冲突。
func FindAmbiguity(l Lexicon, f1, f2 *FSM) (*Ambiguity, error) {
	if err := l.Validate(); err != nil {
		return nil, err
	}
	if err := checkNullSymbols(l); err != nil {
		return nil, err
	}
	n1, err := expand(f1, l)
	if err != nil {
		return nil, err
	}
	n2, err := expand(f2, l)
	if err != nil {
		return nil, err
	}

	type pair struct {
		a, b   *wordNFA
		ra, rb int
	}
	pairs := []pair{
		{n1, n1, 1, 1},
		{n1, n2, 1, 2},
		{n2, n2, 2, 2},
	}

	var best *Ambiguity
	for _, p := range pairs {
		amb, err := searchPair(l, p.a, p.b, p.ra, p.rb)
		if err != nil {
			return nil, err
		}
		if amb == nil {
			continue
		}
		if best == nil || fewerWords(amb, best) {
			best = amb
		}
	}
	return best, nil
}

// fewerWords 报告 a 是否应优先于 b：先比词数，再比共同词串字典序，
// 再比两张工牌号，保证结果确定。
func fewerWords(a, b *Ambiguity) bool {
	if len(a.Words) != len(b.Words) {
		return len(a.Words) < len(b.Words)
	}
	sa := strings.Join(a.Words, "\x00")
	sb := strings.Join(b.Words, "\x00")
	if sa != sb {
		return sa < sb
	}
	if a.First.Badge != b.First.Badge {
		return a.First.Badge < b.First.Badge
	}
	return a.Second.Badge < b.Second.Badge
}

func checkNullSymbols(l Lexicon) error {
	for sym := range l {
		if sym == 0 {
			return ErrNullSymbol
		}
	}
	return nil
}
