package badgetable

import (
	"reflect"
	"sort"
	"testing"
)

// ---------------- 合成数据构造辅助 ----------------

// fsmBuilder 以流式方式拼装 FSM，测试代码更紧凑。
type fsmBuilder struct {
	num    int
	start  int
	accept map[int]bool
	trans  []Transition
}

func newFSM(num, start int) *fsmBuilder {
	return &fsmBuilder{num: num, start: start, accept: map[int]bool{}}
}

func (b *fsmBuilder) acceptState(s int) *fsmBuilder { b.accept[s] = true; return b }

func (b *fsmBuilder) edge(from int, sym rune, to int) *fsmBuilder {
	b.trans = append(b.trans, Transition{From: from, Symbol: sym, To: to})
	return b
}

func (b *fsmBuilder) build() *FSM {
	return &FSM{
		NumStates:   b.num,
		Start:       b.start,
		Accepting:   b.accept,
		Transitions: b.trans,
	}
}

// segWords 提取读法中各段词串，方便断言切词方式。
func segWords(r BadgeReading) [][]string {
	out := make([][]string, len(r.Segments))
	for i, s := range r.Segments {
		out[i] = append([]string{}, s.Words...)
	}
	return out
}

func badgeSymbols(r BadgeReading) []rune {
	out := make([]rune, 0, len(r.Segments))
	for _, s := range r.Segments {
		out = append(out, s.Symbol)
	}
	return out
}

// assertNoAmbiguity 断言系统不存在任何听辨冲突。
func assertNoAmbiguity(t *testing.T, l Lexicon, f1, f2 *FSM) {
	t.Helper()
	amb, err := FindAmbiguity(l, f1, f2)
	if err != nil {
		t.Fatalf("FindAmbiguity unexpected error: %v", err)
	}
	if amb != nil {
		t.Fatalf("expected no ambiguity, got words=%v badges=%q,%q",
			amb.Words, amb.First.Badge, amb.Second.Badge)
	}
}

// ---------------- 测试 1：唯一读法，无冲突，解码闭环 ----------------

func TestUniquePronunciationsNoConflict(t *testing.T) {
	l := Lexicon{
		'1': {{"one"}},
		'2': {{"two"}},
		'3': {{"three"}},
	}
	// 楼1：任意非空 1/2/3 序列合法（循环，长度无上限）。
	f1 := newFSM(1, 0).acceptState(0).
		edge(0, '1', 0).edge(0, '2', 0).edge(0, '3', 0).build()
	// 楼2：仅 "12" 合法（楼1的语言包含它且同号，不产生不同工牌冲突）。
	f2 := newFSM(3, 0).acceptState(2).
		edge(0, '1', 1).edge(1, '2', 2).build()

	assertNoAmbiguity(t, l, f1, f2)

	d, err := NewDecoder(l, f1, f2)
	if err != nil {
		t.Fatalf("NewDecoder: %v", err)
	}

	r, others, err := d.Decode([]string{"one", "two"})
	if err != nil {
		t.Fatalf("Decode 12: %v", err)
	}
	if len(others) != 0 || r.Badge != "12" || r.RuleSet != 1 {
		t.Fatalf("Decode 12 bad result: %+v others=%v", r, others)
	}
	if got := segWords(r); !reflect.DeepEqual(got, [][]string{{"one"}, {"two"}}) {
		t.Fatalf("Decode 12 bad segments: %v", got)
	}

	// 循环规则下的长号段同样可还原，证明不依赖总位数上限。
	long := []string{"one", "two", "three", "one", "two", "three", "one"}
	r, _, err = d.Decode(long)
	if err != nil {
		t.Fatalf("Decode cyclic long badge: %v", err)
	}
	if r.Badge != "1231231" {
		t.Fatalf("cyclic decode got %q want 1231231", r.Badge)
	}

	if _, _, err = d.Decode([]string{"nine"}); err != ErrNoMatch {
		t.Fatalf("expected ErrNoMatch, got %v", err)
	}

	// 空词串：两机起始状态均非接受（楼2起点0不接受），楼1起点接受。
	// 楼1允许空号段，故空词串还原为空工牌。
	r, _, err = d.Decode(nil)
	if err != nil || r.Badge != "" || r.RuleSet != 1 {
		t.Fatalf("empty words decode: %+v err=%v", r, err)
	}
}

// ---------------- 测试 2：同号多切词不算冲突 ----------------

func TestSameBadgeMultipleSegmentationsNotConflict(t *testing.T) {
	// '1' 有两种读法：单词 one 或双词 oh one；'2' 仅 two；'9' 仅 niner。
	l := Lexicon{
		'1': {{"one"}, {"oh", "one"}},
		'2': {{"two"}},
		'9': {{"niner"}},
	}
	// 楼1接受 "12"；楼2只接受 "9"，词表与楼1不相交，仅作隔离占位。
	f1 := newFSM(2, 0).acceptState(1).edge(0, '1', 1).edge(1, '2', 1).build()
	f2 := newFSM(2, 0).acceptState(1).edge(0, '9', 1).build()

	// 同一符号串 12 可被切成 3 个词或 2 个词，但工牌只有一张，不算冲突。
	assertNoAmbiguity(t, l, f1, f2)

	// 白盒验证：枚举到两条接受路径且工牌号相同、切法不同。
	n1, err := expand(f1, l)
	if err != nil {
		t.Fatalf("expand: %v", err)
	}
	rs := enumerate(n1, 1, []string{"oh", "one", "two"})
	if len(rs) != 1 {
		t.Fatalf("same badge should dedupe to 1 reading, got %d: %+v", len(rs), rs)
	}
	if rs[0].Badge != "12" {
		t.Fatalf("badge got %q want 12", rs[0].Badge)
	}

	// AllReadings 保留首次枚举切法；换另一串词走单词读法同样可解码。
	d, _ := NewDecoder(l, f1, f2)
	r, _, err := d.Decode([]string{"one", "two"})
	if err != nil || r.Badge != "12" {
		t.Fatalf("one-two decode: %+v err=%v", r, err)
	}
	r2, _, err := d.Decode([]string{"oh", "one", "two"})
	if err != nil || r2.Badge != "12" {
		t.Fatalf("oh-one-two decode: %+v err=%v", r2, err)
	}
}

// ---------------- 测试 3：符号边界交错导致的最短歧义 ----------------

func TestInterleavingBoundaryConflict(t *testing.T) {
	// '1' -> one；'2' -> two；'A' -> {"one","two"}；'B' -> two。
	l := Lexicon{
		'1': {{"one"}},
		'2': {{"two"}},
		'A': {{"one", "two"}},
		'B': {{"two"}},
	}
	// 楼1只接受 "12"；楼2只接受 "AB"。两楼语言互不相交，
	// 但符号边界错位使二者听感同为 one two。
	f1 := newFSM(3, 0).acceptState(2).
		edge(0, '1', 1).edge(1, '2', 2).build()
	f2 := newFSM(2, 0).acceptState(1).edge(0, 'A', 1).edge(1, 'B', 1).build()

	amb, err := FindAmbiguity(l, f1, f2)
	if err != nil {
		t.Fatalf("FindAmbiguity: %v", err)
	}
	if amb == nil {
		t.Fatal("expected ambiguity, got none")
	}
	// 最短共同词串为 one two（2 词）：双符号 1|2 与单符号 A（读音恰为 one two）。
	if !reflect.DeepEqual(amb.Words, []string{"one", "two"}) {
		t.Fatalf("ambiguity words got %v want [one two]", amb.Words)
	}
	badges := []string{amb.First.Badge, amb.Second.Badge}
	sort.Strings(badges)
	if !reflect.DeepEqual(badges, []string{"12", "A"}) {
		t.Fatalf("ambiguity badges got %v want [12 A]", badges)
	}
	// 校验各自切法拼回的词串与共同词串一致。
	for _, r := range []BadgeReading{amb.First, amb.Second} {
		var joined []string
		for _, s := range r.Segments {
			joined = append(joined, s.Words...)
		}
		if !reflect.DeepEqual(joined, amb.Words) {
			t.Fatalf("segments of %q rebuild to %v, want %v", r.Badge, joined, amb.Words)
		}
	}
	// 同一串词在解码器上必须报 ErrAmbiguous 并给出两个不同工牌。
	d, _ := NewDecoder(l, f1, f2)
	_, candidates, err := d.Decode([]string{"one", "two"})
	if err != ErrAmbiguous {
		t.Fatalf("want ErrAmbiguous, got %v", err)
	}
	candBadges := []string{candidates[0].Badge, candidates[1].Badge}
	sort.Strings(candBadges)
	if !reflect.DeepEqual(candBadges, []string{"12", "A"}) {
		t.Fatalf("candidates got %v", candBadges)
	}
	// 存在冲突时 UniqueDecoder 必须拒绝构造。
	if _, gotAmb, err := NewUniqueDecoder(l, f1, f2); err != ErrAmbiguous || gotAmb == nil {
		t.Fatalf("NewUniqueDecoder should reject: err=%v amb=%v", err, gotAmb)
	}

	// 另一组规则：楼2接受 "1B"，与楼1的 "12" 首符号对齐、末符号同音，
	// 属于不依赖边界错位的跨楼冲突。
	g1 := newFSM(3, 0).acceptState(2).
		edge(0, '1', 1).edge(1, '2', 2).build()
	g2 := newFSM(2, 0).acceptState(1).edge(0, '1', 1).edge(1, 'B', 1).build()
	amb2, err := FindAmbiguity(l, g1, g2)
	if err != nil || amb2 == nil {
		t.Fatalf("12 vs 1B ambiguity missing: %v", err)
	}
	b2 := []string{amb2.First.Badge, amb2.Second.Badge}
	sort.Strings(b2)
	if !reflect.DeepEqual(b2, []string{"12", "1B"}) {
		t.Fatalf("badges got %v want [12 1B]", b2)
	}

	// 反例对照：楼2改为只接受与楼1同号的 "12" 时，任何配对都无冲突。
	same := newFSM(3, 0).acceptState(2).
		edge(0, '1', 1).edge(1, '2', 2).build()
	assertNoAmbiguity(t, l, g1, same)
}

// ---------------- 测试 3b：双方等长双符号的纯边界错位 ----------------

func TestPureBoundaryShiftConflict(t *testing.T) {
	// 每个符号至多 2 词，3 词以上的共同词串必然涉及边界错位，
	// 且没有任何单符号能整块读出该词串。
	// 1 -> a | a x；2 -> y | y b；A -> a；B -> x y | b。
	l := Lexicon{
		'1': {{"a"}, {"a", "x"}},
		'2': {{"y"}, {"y", "b"}},
		'A': {{"a"}},
		'B': {{"x", "y"}, {"b"}},
	}
	// 楼1接受 "12"：读法 a x | y b 产生 a x y b（4 词）。
	f1 := newFSM(3, 0).acceptState(2).edge(0, '1', 1).edge(1, '2', 2).build()
	// 楼2接受 "AB"：读法 a | x y b 产生 a x y b。
	f2 := newFSM(3, 0).acceptState(2).edge(0, 'A', 1).edge(1, 'B', 2).build()

	amb, err := FindAmbiguity(l, f1, f2)
	if err != nil {
		t.Fatalf("FindAmbiguity: %v", err)
	}
	if amb == nil {
		t.Fatal("expected pure boundary-shift ambiguity")
	}
	// 最短共同词串 a x y（3 词）：1|2 切为 a x | y，A|B 切为 a | x y。
	if !reflect.DeepEqual(amb.Words, []string{"a", "x", "y"}) {
		t.Fatalf("words got %v want [a x y]", amb.Words)
	}
	badges := []string{amb.First.Badge, amb.Second.Badge}
	sort.Strings(badges)
	if !reflect.DeepEqual(badges, []string{"12", "AB"}) {
		t.Fatalf("badges got %v want [12 AB]", badges)
	}
	// 逐段切词必须体现错位的边界。
	wantSeg := map[string][][]string{
		"12": {{"a", "x"}, {"y"}},
		"AB": {{"a"}, {"x", "y"}},
	}
	for _, r := range []BadgeReading{amb.First, amb.Second} {
		if !reflect.DeepEqual(segWords(r), wantSeg[r.Badge]) {
			t.Fatalf("badge %q segments got %v want %v", r.Badge, segWords(r), wantSeg[r.Badge])
		}
	}

	// 解码器交叉验证：最短词串 a x y 同时还原出两张不同工牌。
	d, _ := NewDecoder(l, f1, f2)
	_, candidates, err := d.Decode([]string{"a", "x", "y"})
	if err != ErrAmbiguous {
		t.Fatalf("shifted string should be ambiguous, got %v", err)
	}
	cb := []string{candidates[0].Badge, candidates[1].Badge}
	sort.Strings(cb)
	if !reflect.DeepEqual(cb, []string{"12", "AB"}) {
		t.Fatalf("candidates got %v", cb)
	}

	// 更长的 a x y b 只能由楼1的 1|2（a x | y b）读出：楼2在 B 的
	// 两种读法下都无法消费第 4 个词，因此唯一还原为 12，不产生新冲突。
	r, _, err := d.Decode([]string{"a", "x", "y", "b"})
	if err != nil || r.Badge != "12" {
		t.Fatalf("long string unique decode: %+v err=%v", r, err)
	}
}

// ---------------- 测试 4：同一栋楼内部两张不同工牌冲突 ----------------

func TestIntraBuildingConflict(t *testing.T) {
	l := Lexicon{
		'1': {{"one"}},
		'2': {{"two"}},
		'X': {{"one", "two"}},
	}
	// 楼1同时接受 "12" 与 "X"，二者听感完全相同。
	f1 := newFSM(3, 0).acceptState(2).
		edge(0, '1', 1).edge(1, '2', 2).
		edge(0, 'X', 2).build()
	// 楼2只接受 "1"：与楼1的 "12"/"X" 既不同号也不同词串，仅作隔离占位。
	f2 := newFSM(2, 0).acceptState(1).edge(0, '1', 1).build()

	amb, err := FindAmbiguity(l, f1, f2)
	if err != nil {
		t.Fatalf("FindAmbiguity: %v", err)
	}
	if amb == nil {
		t.Fatal("expected intra-building ambiguity")
	}
	if amb.First.RuleSet != 1 || amb.Second.RuleSet != 1 {
		t.Fatalf("both readings should come from rule set 1, got %d and %d",
			amb.First.RuleSet, amb.Second.RuleSet)
	}
	badges := []string{amb.First.Badge, amb.Second.Badge}
	sort.Strings(badges)
	if !reflect.DeepEqual(badges, []string{"12", "X"}) {
		t.Fatalf("badges got %v want [12 X]", badges)
	}
	if len(amb.Words) != 2 {
		t.Fatalf("word count got %d want 2", len(amb.Words))
	}
}

// ---------------- 测试 5：循环 FSM、无冲突、搜索必须自行终止 ----------------

func TestCyclicFSMNoConflictTerminates(t *testing.T) {
	// 每个符号单词且读音两两不同：任何相同词串必然对应相同符号串。
	l := Lexicon{
		'X': {{"xray"}},
		'Y': {{"yankee"}},
	}
	// 楼1：(X|Y)* 全接受（自循环）。
	f1 := newFSM(1, 0).acceptState(0).
		edge(0, 'X', 0).edge(0, 'Y', 0).build()
	// 楼2：奇数次符号序列合法，0 -> 1 -> 0 循环。
	f2 := newFSM(2, 0).acceptState(1).
		edge(0, 'X', 1).edge(0, 'Y', 1).
		edge(1, 'X', 0).edge(1, 'Y', 0).build()

	assertNoAmbiguity(t, l, f1, f2)

	d, _, err := NewUniqueDecoder(l, f1, f2)
	if err != nil {
		t.Fatalf("NewUniqueDecoder: %v", err)
	}
	// 楼2拒绝偶数长度：两楼都接受奇数长度且工牌相同，解码仍唯一。
	r, err := d.DecodeUnique([]string{"xray", "yankee", "xray"})
	if err != nil || r.Badge != "XYX" {
		t.Fatalf("odd length decode: %+v err=%v", r, err)
	}
	// 偶数长度只有楼1接受（楼2起点不接受偶数），仍可唯一还原。
	r, err = d.DecodeUnique([]string{"xray", "yankee"})
	if err != nil || r.Badge != "XY" || r.RuleSet != 1 {
		t.Fatalf("even length decode: %+v err=%v", r, err)
	}
	// 泵出循环后的长串依旧唯一。
	words := []string{"xray", "yankee", "xray", "yankee", "xray", "yankee", "xray"}
	r, err = d.DecodeUnique(words)
	if err != nil || r.Badge != "XYXYXYX" {
		t.Fatalf("pumped decode: %+v err=%v", r, err)
	}
}

// ---------------- 测试 6：循环规则下的冲突，最短词数不被泵长 ----------------

func TestCyclicFSMConflictShortestWords(t *testing.T) {
	l := Lexicon{
		'1': {{"one"}},
		'2': {{"two"}},
		'X': {{"one", "two"}},
	}
	// 楼1：1/2 任意循环；楼2：X 任意循环。冲突词串 one two 可被任意泵长，
	// 但验收器必须返回词数最少的一次（2 词）。
	f1 := newFSM(1, 0).acceptState(0).
		edge(0, '1', 0).edge(0, '2', 0).build()
	f2 := newFSM(1, 0).acceptState(0).edge(0, 'X', 0).build()

	amb, err := FindAmbiguity(l, f1, f2)
	if err != nil {
		t.Fatalf("FindAmbiguity: %v", err)
	}
	if amb == nil || len(amb.Words) != 2 {
		t.Fatalf("expected shortest 2-word ambiguity, got %+v", amb)
	}
	badges := []string{amb.First.Badge, amb.Second.Badge}
	sort.Strings(badges)
	if !reflect.DeepEqual(badges, []string{"12", "X"}) {
		t.Fatalf("badges got %v want [12 X]", badges)
	}
}

// ---------------- 测试 7：长读音链造成的多符号积压（队列深度 K-1） ----------------

func TestPendingQueueMultipleSymbols(t *testing.T) {
	// P 是 3 词读音，1/2/3 为单词读音；Q 为双词读音。
	l := Lexicon{
		'1': {{"one"}},
		'2': {{"two"}},
		'3': {{"three"}},
		'P': {{"one", "two", "three"}},
		'Q': {{"two", "three"}},
	}
	// 楼1接受 "123"（3 个单词符号）；楼2接受 "PP" 的第一个 P 与楼1
	// 三符号等词数，再补一个 P 凑成两条等长对齐的路径：
	//   楼1: 1 | 2 | 3 | 1 | 2 | 3  -> one two three one two three
	//   楼2: P     | P              -> one two three one two three
	// 前三个词期间楼1连续完成 3 个符号、楼2仍在 P 的链中，
	// 积压队列深度达到 K-1=2，覆盖多符号 FIFO 配对路径。
	f1 := newFSM(7, 0).acceptState(6).
		edge(0, '1', 1).edge(1, '2', 2).edge(2, '3', 3).
		edge(3, '1', 4).edge(4, '2', 5).edge(5, '3', 6).build()
	f2 := newFSM(3, 0).acceptState(2).edge(0, 'P', 1).edge(1, 'P', 2).build()

	amb, err := FindAmbiguity(l, f1, f2)
	if err != nil {
		t.Fatalf("FindAmbiguity: %v", err)
	}
	if amb == nil {
		t.Fatal("expected ambiguity exercising multi-symbol pending queue")
	}
	wantWords := []string{"one", "two", "three", "one", "two", "three"}
	if !reflect.DeepEqual(amb.Words, wantWords) {
		t.Fatalf("words got %v want %v", amb.Words, wantWords)
	}
	badges := []string{amb.First.Badge, amb.Second.Badge}
	sort.Strings(badges)
	if !reflect.DeepEqual(badges, []string{"123123", "PP"}) {
		t.Fatalf("badges got %v want [123123 PP]", badges)
	}
	for _, r := range []BadgeReading{amb.First, amb.Second} {
		var joined []string
		for _, s := range r.Segments {
			joined = append(joined, s.Words...)
		}
		if !reflect.DeepEqual(joined, wantWords) {
			t.Fatalf("badge %q rebuilds to %v", r.Badge, joined)
		}
	}

	// 更短的交错：楼1 "23"（two three，两符号）与楼2 Q（单符号双词）
	// 本身不等长，不构成共同完整词串；但两侧各补一个相同词 one 后
	// （1|23 与 1|Q）可在同串 one two three 上对齐，且工牌不同。
	g1 := newFSM(4, 0).acceptState(3).
		edge(0, '1', 1).edge(1, '2', 2).edge(2, '3', 3).build()
	g2 := newFSM(3, 0).acceptState(2).edge(0, '1', 1).edge(1, 'Q', 2).build()
	amb2, err := FindAmbiguity(l, g1, g2)
	if err != nil || amb2 == nil {
		t.Fatalf("reverse interleaving ambiguity missing: %v", err)
	}
	b2 := []string{amb2.First.Badge, amb2.Second.Badge}
	sort.Strings(b2)
	if !reflect.DeepEqual(b2, []string{"123", "1Q"}) {
		t.Fatalf("badges got %v want [123 1Q]", b2)
	}
	if !reflect.DeepEqual(amb2.Words, []string{"one", "two", "three"}) {
		t.Fatalf("amb2 words got %v", amb2.Words)
	}
}

// ---------------- 测试 8：输入校验 ----------------

func TestValidationErrors(t *testing.T) {
	base := Lexicon{'1': {{"one"}}}

	if _, err := FindAmbiguity(Lexicon{}, newFSM(1, 0).build(), newFSM(1, 0).build()); err != ErrEmptyLexicon {
		t.Fatalf("empty lexicon: %v", err)
	}
	if err := (Lexicon{'1': {{}}}).Validate(); err != ErrEmptyPronunciation {
		t.Fatalf("empty pronunciation: %v", err)
	}
	if err := (Lexicon{'1': {{"one"}, {"two"}, {"three"}, {"four"}}}).Validate(); err != ErrTooManyPronunciations {
		t.Fatalf("too many pronunciations: %v", err)
	}
	if err := (Lexicon{'1': {{"one", ""}}}).Validate(); err != ErrEmptyWord {
		t.Fatalf("empty word: %v", err)
	}
	if _, err := FindAmbiguity(Lexicon{0: {{"zero"}}}, newFSM(1, 0).build(), newFSM(1, 0).build()); err != ErrNullSymbol {
		t.Fatalf("null symbol: %v", err)
	}
	badFSM := newFSM(1, 0).edge(0, '9', 0).build()
	if _, err := FindAmbiguity(base, badFSM, newFSM(1, 0).build()); err != ErrFSMSymbolNotInLexicon {
		t.Fatalf("unknown symbol on edge: %v", err)
	}
	badState := newFSM(2, 0).edge(0, '1', 2).build()
	if _, err := FindAmbiguity(base, badState, newFSM(1, 0).build()); err != ErrFSMUnknownState {
		t.Fatalf("unknown target state: %v", err)
	}
	if _, err := FindAmbiguity(base, newFSM(0, 0).build(), newFSM(1, 0).build()); err != ErrFSMEmpty {
		t.Fatalf("empty fsm: %v", err)
	}
	if err := newFSM(2, 5).build().Validate(base); err != ErrFSMUnknownState {
		t.Fatalf("bad start state: %v", err)
	}
}

// ---------------- 测试 9：无冲突系统的 UniqueDecoder 全接口 ----------------

func TestUniqueDecoderLifecycle(t *testing.T) {
	// 所有符号均为单词且读音两两不同，任何词串都只能还原唯一符号串。
	// 楼2使用独立符号 9，与楼1词表不相交，两套规则之间不可能同音。
	l := Lexicon{
		'1': {{"one"}},
		'2': {{"two"}},
		'9': {{"niner"}},
	}
	f1 := newFSM(1, 0).acceptState(0).
		edge(0, '1', 0).edge(0, '2', 0).build()
	f2 := newFSM(2, 0).acceptState(1).edge(0, '9', 1).build()

	ud, amb, err := NewUniqueDecoder(l, f1, f2)
	if err != nil || amb != nil {
		t.Fatalf("NewUniqueDecoder: err=%v amb=%v", err, amb)
	}
	r, err := ud.DecodeUnique([]string{"two", "one"})
	if err != nil || r.Badge != "21" {
		t.Fatalf("DecodeUnique: %+v err=%v", r, err)
	}
	if _, err = ud.DecodeUnique([]string{"three"}); err != ErrNoMatch {
		t.Fatalf("ErrNoMatch: %v", err)
	}
	// 楼2工牌可经 UniqueDecoder 还原并标注来源规则集。
	r, err = ud.DecodeUnique([]string{"niner"})
	if err != nil || r.Badge != "9" || r.RuleSet != 2 {
		t.Fatalf("rule-set-2 decode: %+v err=%v", r, err)
	}
	all := ud.AllReadings([]string{"one"})
	if len(all) != 1 || all[0].Badge != "1" {
		t.Fatalf("AllReadings: %+v", all)
	}
}

// ---------------- 测试 10：空词串与空号段边界 ----------------

func TestEmptyWordStringAndEmptyBadge(t *testing.T) {
	l := Lexicon{
		'1': {{"one"}},
		'9': {{"niner"}},
	}
	// 楼1允许空号段（起点即接受）且可循环；楼2要求恰好一个符号 9。
	f1 := newFSM(1, 0).acceptState(0).edge(0, '1', 0).build()
	f2 := newFSM(2, 0).acceptState(1).edge(0, '9', 1).build()

	// 空工牌没有任何词串，不能与非空工牌构成歧义。
	assertNoAmbiguity(t, l, f1, f2)

	d, _ := NewDecoder(l, f1, f2)
	// 空词串只被楼1的空号段接受，唯一还原为空工牌。
	r, _, err := d.Decode(nil)
	if err != nil || r.Badge != "" || r.RuleSet != 1 || len(r.Segments) != 0 {
		t.Fatalf("empty words decode: %+v err=%v", r, err)
	}
	// 非空词串照常还原。
	r, _, err = d.Decode([]string{"niner"})
	if err != nil || r.Badge != "9" || r.RuleSet != 2 {
		t.Fatalf("niner decode: %+v err=%v", r, err)
	}
	// 无法识别的词报 ErrNoMatch。
	if _, _, err = d.Decode([]string{"zero"}); err != ErrNoMatch {
		t.Fatalf("ErrNoMatch expected, got %v", err)
	}
}

// ---------------- 测试 11：结果确定性（重复调用一致） ----------------

func TestFindAmbiguityDeterministic(t *testing.T) {
	l := Lexicon{
		'1': {{"one"}},
		'2': {{"two"}},
		'X': {{"one", "two"}},
	}
	f1 := newFSM(3, 0).acceptState(2).
		edge(0, '1', 1).edge(1, '2', 2).
		edge(0, 'X', 2).build()
	f2 := newFSM(1, 0).acceptState(0).edge(0, 'X', 0).build()

	first, err := FindAmbiguity(l, f1, f2)
	if err != nil || first == nil {
		t.Fatalf("first call: %v", err)
	}
	for i := 0; i < 5; i++ {
		got, err := FindAmbiguity(l, f1, f2)
		if err != nil {
			t.Fatalf("repeat %d: %v", i, err)
		}
		if !reflect.DeepEqual(got.Words, first.Words) ||
			got.First.Badge != first.First.Badge ||
			got.Second.Badge != first.Second.Badge {
			t.Fatalf("non-deterministic result on repeat %d: %+v vs %+v", i, got, first)
		}
	}
}
