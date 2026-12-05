// Package badgetable 实现双楼接待台共用的工牌号口述核验验收器。
//
// 问题模型：
//   - 词表给出每个印刷符号（单个 Unicode 字符）对应的 1~3 种口述词串；
//   - 两套有限状态机分别定义两栋楼的合法号段规则，状态机允许循环，
//     因此合法号段的长度没有上限，不能用总位数判定；
//   - 验收目标：判断是否存在两张【不同】的合法工牌（可属于同一栋或
//     分属两栋），它们各自存在一种完整切词方式，使两条口述词串完全
//     相同。同一张工牌自身的多种切词方式不算冲突。
package badgetable

import "errors"

// 构造或解码过程中可能返回的错误。
var (
	// ErrEmptyLexicon 词表为空。
	ErrEmptyLexicon = errors.New("badgetable: lexicon is empty")
	// ErrEmptyPronunciation 某符号的口述词串为空（不允许空词串）。
	ErrEmptyPronunciation = errors.New("badgetable: pronunciation word sequence is empty")
	// ErrEmptyWord 口述词串中出现空词。
	ErrEmptyWord = errors.New("badgetable: pronunciation contains empty word")
	// ErrTooManyPronunciations 某符号的口述词串超过 3 种。
	ErrTooManyPronunciations = errors.New("badgetable: symbol has more than 3 pronunciations")
	// ErrFSMEmpty 有限状态机没有任何状态。
	ErrFSMEmpty = errors.New("badgetable: fsm has no states")
	// ErrFSMUnknownState 转移引用了不存在的状态。
	ErrFSMUnknownState = errors.New("badgetable: fsm transition references unknown state")
	// ErrFSMSymbolNotInLexicon 转移上的印刷符号不在词表中。
	ErrFSMSymbolNotInLexicon = errors.New("badgetable: fsm transition symbol missing from lexicon")
	// ErrNullSymbol 印刷符号不允许使用空字符（rune 0 被内部保留为哨兵）。
	ErrNullSymbol = errors.New("badgetable: symbol must not be the null rune")
	// ErrQueueOverflow 同步积的错位积压队列越过理论上界，属于内部不变量破坏。
	ErrQueueOverflow = errors.New("badgetable: internal error: pending-symbol queue exceeded bound")
)

// Transition 是合法号段有限状态机上的一条转移：
// 在状态 From 读到印刷符号 Symbol 后进入状态 To。
type Transition struct {
	From   int
	Symbol rune
	To     int
}

// FSM 是一套合法号段规则的有限状态描述。
//
// NumStates 为状态总数，状态编号取 0..NumStates-1，0 固定为起始状态。
// Start 为起始状态（通常为 0；显式给出以便描述非 0 起点）。
// Accepting 为接受状态集合；起始状态若在其中，则空号段也是合法号段。
// 转移允许从任意状态出发并回到自身，即允许循环。
type FSM struct {
	NumStates   int
	Start       int
	Accepting   map[int]bool
	Transitions []Transition
}
