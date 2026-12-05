package badgetable

import "errors"

// 解码阶段可能返回的错误。
var (
	// ErrNoMatch 输入词串无法对应任何一套规则下的合法工牌。
	ErrNoMatch = errors.New("badgetable: no legal badge matches the spoken words")
	// ErrAmbiguous 输入词串可还原出多张不同的合法工牌，核验不唯一。
	ErrAmbiguous = errors.New("badgetable: spoken words match more than one distinct badge")
)

// Decoder 在词表与两套号段规则之上提供词串到工牌的还原能力。
//
// 它始终可以构造；若系统已被 FindAmbiguity 证明无冲突，可改用
// NewUniqueDecoder 获得“任意词串要么唯一还原、要么报错”的保证。
type Decoder struct {
	lex Lexicon
	n1  *wordNFA
	n2  *wordNFA
}

// NewDecoder 构造普通解码器；词表或状态机非法时返回校验错误。
func NewDecoder(l Lexicon, f1, f2 *FSM) (*Decoder, error) {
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
	return &Decoder{lex: l, n1: n1, n2: n2}, nil
}

// UniqueDecoder 是经无冲突验收后的解码器：Decode 保证还原结果唯一。
type UniqueDecoder struct {
	*Decoder
}

// NewUniqueDecoder 先执行全量歧义验收，只有确认不存在任何两张不同
// 合法工牌的听辨冲突时才返回 UniqueDecoder；否则返回 ErrAmbiguous
// （包装在普通错误中，可与解码期错误区分）与找到的最短歧义。
func NewUniqueDecoder(l Lexicon, f1, f2 *FSM) (*UniqueDecoder, *Ambiguity, error) {
	amb, err := FindAmbiguity(l, f1, f2)
	if err != nil {
		return nil, nil, err
	}
	if amb != nil {
		return nil, amb, ErrAmbiguous
	}
	d, err := NewDecoder(l, f1, f2)
	if err != nil {
		return nil, nil, err
	}
	return &UniqueDecoder{Decoder: d}, nil, nil
}

// dfsState 是单台 NFA 路径枚举的递归帧状态。
// segs 收集已完成符号的切法；curSeg 为正在读取的符号读音词串。
type dfsState struct {
	segs   []Segment
	curSeg []string
	curSym rune
}

// enumerate 枚举一台词级 NFA 对指定词串的全部接受路径，返回去重后的
// 合法工牌读法。去重键为工牌号本身：同一张工牌的多种切词方式只保留
// 首次枚举到的切法（题面规定同号多切词不算冲突）。
func enumerate(n *wordNFA, rule int, words []string) []BadgeReading {
	var out []BadgeReading
	seen := map[string]bool{}

	var walk func(q, idx int, st dfsState)
	walk = func(q, idx int, st dfsState) {
		if idx == len(words) {
			if n.accepting[q] && n.isNode(q) {
				reading := finishReading(rule, st)
				if !seen[reading.Badge] {
					seen[reading.Badge] = true
					out = append(out, reading)
				}
			}
			return
		}
		w := words[idx]
		for _, e := range n.adj[q] {
			if e.word != w {
				continue
			}
			next := st
			if e.symbol != 0 {
				// 新符号开始；若此前有正在收集的符号，边结构保证它
				// 已在上一目标节点处完成，这里仅重置当前段缓冲。
				next.curSym = e.symbol
				next.curSeg = []string{w}
			} else {
				next.curSeg = append(append([]string{}, next.curSeg...), w)
			}
			if n.isNode(e.to) && e.symbol != 0 {
				// 单词读音：本步即完成一个符号。
				next.segs = append(append([]Segment{}, next.segs...), Segment{
					Symbol: e.symbol,
					Words:  append([]string{}, next.curSeg...),
				})
				next.curSeg = nil
				next.curSym = 0
			} else if n.isNode(e.to) {
				// 多词读音在本步落到节点：冲刷当前符号。
				next.segs = append(append([]Segment{}, next.segs...), Segment{
					Symbol: next.curSym,
					Words:  append([]string{}, next.curSeg...),
				})
				next.curSeg = nil
				next.curSym = 0
			}
			walk(e.to, idx+1, next)
		}
	}

	walk(n.start, 0, dfsState{})
	return out
}

// finishReading 在接受路径终点把收集到的段拼成工牌读法。
func finishReading(rule int, st dfsState) BadgeReading {
	segs := make([]Segment, len(st.segs))
	copy(segs, st.segs)
	runes := make([]rune, len(segs))
	for i, s := range segs {
		runes[i] = s.Symbol
	}
	return BadgeReading{Badge: string(runes), RuleSet: rule, Segments: segs}
}

// AllReadings 枚举词串在两套规则下的全部合法工牌读法，按工牌号
// 去重（同号多切词保留一条），返回顺序按工牌号字典序稳定排列。
// 空词串在起始状态为接受状态时还原为空工牌。
func (d *Decoder) AllReadings(words []string) []BadgeReading {
	var all []BadgeReading
	seen := map[string]bool{}
	add := func(rs []BadgeReading) {
		for _, r := range rs {
			if seen[r.Badge] {
				continue
			}
			seen[r.Badge] = true
			all = append(all, r)
		}
	}
	add(enumerate(d.n1, 1, words))
	add(enumerate(d.n2, 2, words))
	return sortReadings(all)
}

// Decode 把一段录入词串还原为唯一合法工牌。
//
//   - 无任何合法工牌匹配时返回 ErrNoMatch；
//   - 可还原出两张及以上不同工牌时返回 ErrAmbiguous，
//     同时把全部候选读法放在第二个返回值中；
//   - 恰好一张工牌（切词方式可有多种，已去重）时返回该读法。
func (d *Decoder) Decode(words []string) (BadgeReading, []BadgeReading, error) {
	all := d.AllReadings(words)
	switch len(all) {
	case 0:
		return BadgeReading{}, nil, ErrNoMatch
	case 1:
		return all[0], nil, nil
	default:
		return BadgeReading{}, all, ErrAmbiguous
	}
}

// DecodeUnique 仅存在于 UniqueDecoder，语义与 Decoder.Decode 相同；
// 由于构造时已证明系统无全局冲突，正常输入不会返回 ErrAmbiguous。
func (d *UniqueDecoder) DecodeUnique(words []string) (BadgeReading, error) {
	r, _, err := d.Decode(words)
	return r, err
}

func sortReadings(rs []BadgeReading) []BadgeReading {
	for i := 1; i < len(rs); i++ {
		for j := i; j > 0 && rs[j-1].Badge > rs[j].Badge; j-- {
			rs[j-1], rs[j] = rs[j], rs[j-1]
		}
	}
	return rs
}
