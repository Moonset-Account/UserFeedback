package badgetable

import "sort"

// Validate 校验状态机：至少一个状态、起点与接受状态编号合法、
// 每条转移的端点合法且转移符号存在于词表中。
func (f *FSM) Validate(l Lexicon) error {
	if f.NumStates <= 0 {
		return ErrFSMEmpty
	}
	valid := func(s int) bool { return s >= 0 && s < f.NumStates }
	if !valid(f.Start) {
		return ErrFSMUnknownState
	}
	for s := range f.Accepting {
		if !valid(s) {
			return ErrFSMUnknownState
		}
	}
	for _, t := range f.Transitions {
		if !valid(t.From) || !valid(t.To) {
			return ErrFSMUnknownState
		}
		if _, ok := l[t.Symbol]; !ok {
			return ErrFSMSymbolNotInLexicon
		}
	}
	return nil
}

// nfaEdge 是词级 NFA 上的一条边：读一个词 word 进入状态 to。
// symbol 语义：
//   - 读音首词边上记录该读音对应的印刷符号；
//   - 多词读音的后续链边上 symbol 为 0；
//   - 同步积搜索临时构造的空转边上 symbol 也为 0。
type nfaEdge struct {
	word   string
	to     int
	symbol rune
}

// chainState 描述多词读音内部的一个链状态。
// owner 是该读音所属的印刷符号，pos 是“下一个要读的词”在该符号
// 读法词串中的下标。把 owner 显式放进状态，使同步积配置能唯一确定
// 双方正在读哪个符号，避免不同符号读音链在 BFS 中被跨路径拼接。
type chainState struct {
	owner rune
	pos   int
}

// wordNFA 是 FSM 按词表展开后的词级非确定自动机。
//
// 0..numNodes-1 为符号边界节点（编号与原 FSM 状态一一对应），
// numNodes 及以后为链状态。链状态的 (所属符号, 词位置) 仅在展开期
// 用于按 (owner,pos) 复用同一链状态、压缩状态空间；运行期同步积通过
// 边的目标编号与首词符号即可判定符号完成情况。
type wordNFA struct {
	numNodes   int
	start      int
	accepting  map[int]bool
	adj        [][]nfaEdge
	maxWordLen int
}

// expand 将一套 FSM 按词表展开为词级 NFA。
// 同一节点上完全相同的重复边做去重，保证枚举与同步积搜索确定且有限。
func expand(f *FSM, l Lexicon) (*wordNFA, error) {
	if err := f.Validate(l); err != nil {
		return nil, err
	}
	n := &wordNFA{
		numNodes:   f.NumStates,
		start:      f.Start,
		accepting:  make(map[int]bool, len(f.Accepting)),
		adj:        make([][]nfaEdge, f.NumStates),
		maxWordLen: l.maxWordCount(),
	}
	for s := range f.Accepting {
		n.accepting[s] = true
	}

	trs := make([]Transition, len(f.Transitions))
	copy(trs, f.Transitions)
	sort.Slice(trs, func(i, j int) bool {
		if trs[i].From != trs[j].From {
			return trs[i].From < trs[j].From
		}
		if trs[i].Symbol != trs[j].Symbol {
			return trs[i].Symbol < trs[j].Symbol
		}
		return trs[i].To < trs[j].To
	})

	// chainKey 复用已存在的 (owner, pos) 链状态，压缩状态空间。
	chainKey := map[chainState]int{}
	chainOf := func(c chainState) int {
		if id, ok := chainKey[c]; ok {
			return id
		}
		id := len(n.adj)
		chainKey[c] = id
		n.adj = append(n.adj, nil)
		return id
	}

	for _, t := range trs {
		for _, seq := range l[t.Symbol] {
			from := t.From
			for i, w := range seq {
				if i == len(seq)-1 {
					// 读音最后一个词落到目标节点；首词边携带印刷符号。
					sym := rune(0)
					if i == 0 {
						sym = t.Symbol
					}
					n.addEdge(from, nfaEdge{word: w, to: t.To, symbol: sym})
					from = t.To
					continue
				}
				// 非末词：进入或复用对应链状态。
				sym := rune(0)
				if i == 0 {
					sym = t.Symbol
				}
				cs := chainOf(chainState{owner: t.Symbol, pos: i + 1})
				n.addEdge(from, nfaEdge{word: w, to: cs, symbol: sym})
				from = cs
			}
		}
	}
	n.dedup()
	return n, nil
}

// addEdge 追加一条边，必要时扩容邻接表。
func (n *wordNFA) addEdge(from int, e nfaEdge) {
	for len(n.adj) <= from {
		n.adj = append(n.adj, nil)
	}
	n.adj[from] = append(n.adj[from], e)
}

// dedup 去掉完全相同的重复边，并按词、目标、符号排序。
func (n *wordNFA) dedup() {
	for s := range n.adj {
		edges := n.adj[s]
		sort.Slice(edges, func(i, j int) bool {
			if edges[i].word != edges[j].word {
				return edges[i].word < edges[j].word
			}
			if edges[i].to != edges[j].to {
				return edges[i].to < edges[j].to
			}
			return edges[i].symbol < edges[j].symbol
		})
		out := edges[:0]
		for _, e := range edges {
			if len(out) > 0 && out[len(out)-1] == e {
				continue
			}
			out = append(out, e)
		}
		n.adj[s] = out
	}
}

// isNode 报告状态 s 是否为符号边界节点（对应原 FSM 状态）。
func (n *wordNFA) isNode(s int) bool { return s < n.numNodes }

// sortStrings 对词切片做字典序排序，集中一处便于确定性遍历。
func sortStrings(ws []string) { sort.Strings(ws) }

// hasWord 报告某状态的出边中是否存在消费词 w 的真实边。
func hasWord(edges []nfaEdge, w string) bool {
	for _, e := range edges {
		if e.word == w {
			return true
		}
	}
	return false
}
