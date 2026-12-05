package rewrite_test

import (
	"bytes"
	"errors"
	"fmt"
	"math/rand"
	"testing"

	"auditbus/rewrite"
)

// ---------------------------------------------------------------------------
// Independent batch reference oracle.
//
// It implements the spec's offline greedy rule directly against the exported
// Automaton tables, so the streaming engine is not compared only with itself.
// ---------------------------------------------------------------------------

func referenceDecisions(t *testing.T, msg []byte, rules []rewrite.Rule) []rewrite.Decision {
	t.Helper()
	var decisions []rewrite.Decision
	pos := 0
	for pos < len(msg) {
		bestLength, bestIndex := 0, -1
		for i := range rules {
			a := rules[i].Auto
			q := a.Start
			longest := 0
			for j := pos; j < len(msg); j++ {
				to := a.Trans[q][msg[j]]
				if to < 0 {
					break
				}
				q = to
				if a.Accept[q] {
					longest = j - pos + 1
				}
			}
			// Registration order + strict improvement => earliest tie wins.
			if longest > bestLength {
				bestLength = longest
				bestIndex = i
			}
		}
		if bestIndex < 0 {
			decisions = append(decisions, rewrite.Decision{
				Output:      []byte{msg[pos]},
				InputStart:  int64(pos),
				InputLength: 1,
				RuleIndex:   -1,
				Replaced:    false,
			})
			pos++
			continue
		}
		r := rules[bestIndex]
		decisions = append(decisions, rewrite.Decision{
			Output:      append([]byte(nil), r.Replacement...),
			InputStart:  int64(pos),
			InputLength: bestLength,
			RuleIndex:   bestIndex,
			RuleName:    r.Name,
			Replaced:    true,
		})
		pos += bestLength
	}
	return decisions
}

func formatDecisions(ds []rewrite.Decision) string {
	var b bytes.Buffer
	for i, d := range ds {
		fmt.Fprintf(&b, "[%d] start=%d len=%d rule=%d name=%q repl=%v out=%q\n",
			i, d.InputStart, d.InputLength, d.RuleIndex, d.RuleName, d.Replaced, d.Output)
	}
	return b.String()
}

func requireDecisionsEqual(t *testing.T, got, want []rewrite.Decision) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("decision count mismatch: got %d want %d\n--- got ---\n%s--- want ---\n%s",
			len(got), len(want), formatDecisions(got), formatDecisions(want))
	}
	for i := range want {
		g, w := got[i], want[i]
		if !bytes.Equal(g.Output, w.Output) ||
			g.InputStart != w.InputStart ||
			g.InputLength != w.InputLength ||
			g.RuleIndex != w.RuleIndex ||
			g.Replaced != w.Replaced ||
			g.RuleName != w.RuleName {
			t.Fatalf("decision %d mismatch:\n got  %+v\n want %+v\nfull got:\n%sfull want:\n%s",
				i, g, w, formatDecisions(got), formatDecisions(want))
		}
	}
}

func mustRegistry(t *testing.T, rules []rewrite.Rule) *rewrite.Registry {
	t.Helper()
	reg := rewrite.NewRegistry()
	for _, r := range rules {
		if _, err := reg.Register(r); err != nil {
			t.Fatalf("register rule %q: %v", r.Name, err)
		}
	}
	return reg
}

// driveChunks feeds msg using a rotating list of frame sizes, then Finish.
// Every size is normalized to >= 1; use feedEmptyFrames for zero-length
// frames.
func driveChunks(t *testing.T, rules []rewrite.Rule, msg []byte, sizes []int) []rewrite.Decision {
	t.Helper()
	tr := rewrite.NewTransformer(mustRegistry(t, rules))
	var decisions []rewrite.Decision
	pos, si := 0, 0
	for pos < len(msg) {
		size := sizes[si%len(sizes)]
		si++
		if size < 1 {
			size = 1
		}
		end := pos + size
		if end > len(msg) {
			end = len(msg)
		}
		res, err := tr.Feed(msg[pos:end])
		if err != nil {
			t.Fatalf("Feed [%d:%d]: %v", pos, end, err)
		}
		decisions = append(decisions, res.Decisions...)
		pos = end
	}
	fin, err := tr.Finish()
	if err != nil {
		t.Fatalf("Finish: %v", err)
	}
	decisions = append(decisions, fin.Decisions...)
	if got := tr.ConsumedInput(); got != int64(len(msg)) {
		t.Fatalf("ConsumedInput=%d, want %d", got, len(msg))
	}
	return decisions
}

func concat(ds []rewrite.Decision) []byte { return rewrite.ConcatOutput(ds) }

// ---------------------------------------------------------------------------
// Synthetic rule sets (all local, hand-built finite automata).
// ---------------------------------------------------------------------------

func aplusAutomaton() *rewrite.Automaton {
	b := rewrite.NewAutomaton().Name("aplus")
	accept := b.AddState(true) // state 1: accepting run of one or more 'a'
	b.AddTransition(0, 'a', accept)
	b.AddTransition(accept, 'a', accept) // cycle: arbitrary-length run
	return b.MustBuild()
}

func basicRules() []rewrite.Rule {
	return []rewrite.Rule{
		{Name: "a->A", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("A")},
		{Name: "ab->B", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("B")},
		{Name: "abc->C", Auto: rewrite.LiteralPattern("abc"), Replacement: []byte("C")},
		{Name: "bc->bc!", Auto: rewrite.LiteralPattern("bc"), Replacement: []byte("bc!")},
		{Name: "x-delete", Auto: rewrite.LiteralPattern("x"), Replacement: nil},
		{Name: "xyz->Z", Auto: rewrite.LiteralPattern("xyz"), Replacement: []byte("Z")},
	}
}

func trieRules() []rewrite.Rule {
	return []rewrite.Rule{
		{
			Name:        "trie-foo-family",
			Auto:        rewrite.LiteralsAutomaton([]byte("foo"), []byte("foobar"), []byte("food")),
			Replacement: []byte("Q"),
		},
		{Name: "literal-fo->O", Auto: rewrite.LiteralPattern("fo"), Replacement: []byte("O")},
	}
}

func cyclicRules() []rewrite.Rule {
	return []rewrite.Rule{
		{Name: "a+->A+", Auto: aplusAutomaton(), Replacement: []byte("A+")},
		{Name: "ab->AB", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("AB")},
	}
}

func ruleSets() map[string][]rewrite.Rule {
	return map[string][]rewrite.Rule{
		"basic-overlapping-literals": basicRules(),
		"trie-finite-alternatives":   trieRules(),
		"cyclic-automaton":           cyclicRules(),
	}
}

func syntheticMessages() [][]byte {
	return [][]byte{
		nil,
		{},
		[]byte("a"),
		[]byte("ab"),
		[]byte("abc"),
		[]byte("abcd"),
		[]byte("aabc"),
		[]byte("aaab"),
		[]byte("abab"),
		[]byte("aababc"),
		[]byte("aababcxyzx"),
		[]byte("the cat sat on the mat"),
		[]byte("foo foobar food fo xyz x bc abc xyz"),
		[]byte("xxxx"),
		[]byte("foofoodfoobar"),
		{0x00, 'a', 0xff, 'b', 0x00},
		[]byte("zzzzzz"),
	}
}

func randomMessages(t *testing.T) [][]byte {
	t.Helper()
	alphabet := []byte("abcdfoxyz \x00\xff!")
	patterns := [][]byte{
		[]byte("a"), []byte("ab"), []byte("abc"), []byte("bc"),
		[]byte("x"), []byte("xyz"), []byte("foo"), []byte("foobar"),
		[]byte("food"), []byte("fo"), []byte("ab"),
	}
	var msgs [][]byte
	for seed := int64(1); seed <= 12; seed++ {
		rng := rand.New(rand.NewSource(seed*7919 + 101))
		var m []byte
		length := rng.Intn(46)
		for len(m) < length {
			if rng.Intn(100) < 55 {
				p := patterns[rng.Intn(len(patterns))]
				m = append(m, p...)
			} else {
				m = append(m, alphabet[rng.Intn(len(alphabet))])
			}
		}
		msgs = append(msgs, m)
	}
	return msgs
}

func chunkStrategies(msg []byte, seed int) [][]int {
	strategies := [][]int{
		{len(msg)}, // one frame (size normalized only inside driver loop)
		{1},        // every byte its own frame
		{2},
		{3},
		{5},
		{8},
	}
	rng := rand.New(rand.NewSource(int64(seed)))
	sizes := make([]int, 40)
	for i := range sizes {
		sizes[i] = rng.Intn(6) + 1 // arbitrary 1..6 byte frames
	}
	strategies = append(strategies, sizes)
	return strategies
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

func TestBatchReferenceAndFrameSplitsAgree(t *testing.T) {
	messages := syntheticMessages()
	messages = append(messages, randomMessages(t)...)

	for setName, rules := range ruleSets() {
		rules := rules
		t.Run(setName, func(t *testing.T) {
			for mi, msg := range messages {
				want := referenceDecisions(t, msg, rules)

				// The exported batch helper must match the independent oracle.
				batch, err := rewrite.TransformAll(mustRegistry(t, rules), msg)
				if err != nil {
					t.Fatalf("TransformAll: %v", err)
				}
				requireDecisionsEqual(t, batch, want)

				for si, sizes := range chunkStrategies(msg, mi+1) {
					got := driveChunks(t, rules, msg, sizes)
					if !bytes.Equal(concat(got), concat(want)) {
						t.Fatalf("msg#%d strategy#%d output mismatch\nmsg=%q\n got=%q\nwant=%q",
							mi, si, msg, concat(got), concat(want))
					}
					requireDecisionsEqual(t, got, want)
				}
			}
		})
	}
}

func TestLongestMatchWinsAcrossOverlappingRules(t *testing.T) {
	rules := []rewrite.Rule{
		{Name: "one", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("1")},
		{Name: "two", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("2")},
		{Name: "three", Auto: rewrite.LiteralPattern("abc"), Replacement: []byte("3")},
	}
	cases := []struct {
		msg  string
		want []rewrite.Decision
	}{
		{"a", []rewrite.Decision{{Output: []byte("1"), InputStart: 0, InputLength: 1, RuleIndex: 0, RuleName: "one", Replaced: true}}},
		{"ab", []rewrite.Decision{{Output: []byte("2"), InputStart: 0, InputLength: 2, RuleIndex: 1, RuleName: "two", Replaced: true}}},
		{"abc", []rewrite.Decision{{Output: []byte("3"), InputStart: 0, InputLength: 3, RuleIndex: 2, RuleName: "three", Replaced: true}}},
		{"abcd", []rewrite.Decision{
			{Output: []byte("3"), InputStart: 0, InputLength: 3, RuleIndex: 2, RuleName: "three", Replaced: true},
			{Output: []byte("d"), InputStart: 3, InputLength: 1, RuleIndex: -1},
		}},
		{"xabc", []rewrite.Decision{
			{Output: []byte("x"), InputStart: 0, InputLength: 1, RuleIndex: -1},
			{Output: []byte("3"), InputStart: 1, InputLength: 3, RuleIndex: 2, RuleName: "three", Replaced: true},
		}},
		{"aab", []rewrite.Decision{
			{Output: []byte("1"), InputStart: 0, InputLength: 1, RuleIndex: 0, RuleName: "one", Replaced: true},
			{Output: []byte("2"), InputStart: 1, InputLength: 2, RuleIndex: 1, RuleName: "two", Replaced: true},
		}},
	}
	for _, tc := range cases {
		for _, sizes := range [][]int{{len(tc.msg)}, {1}, {2}} {
			got := driveChunks(t, rules, []byte(tc.msg), sizes)
			requireDecisionsEqual(t, got, tc.want)
		}
	}
}

func TestEqualLengthTieUsesEarliestRegistration(t *testing.T) {
	// Identical recognized bytes, different replacements: registration order
	// decides, both for one-shot and per-byte frames.
	first := rewrite.Rule{Name: "first-registered", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("FIRST")}
	second := rewrite.Rule{Name: "second-registered", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("SECOND")}

	got := driveChunks(t, []rewrite.Rule{first, second}, []byte("ab"), []int{1})
	requireDecisionsEqual(t, got, []rewrite.Decision{{
		Output: []byte("FIRST"), InputStart: 0, InputLength: 2,
		RuleIndex: 0, RuleName: "first-registered", Replaced: true,
	}})

	// Reversing registration reverses the winner.
	gotReverse := driveChunks(t, []rewrite.Rule{second, first}, []byte("ab"), []int{1})
	requireDecisionsEqual(t, gotReverse, []rewrite.Decision{{
		Output: []byte("SECOND"), InputStart: 0, InputLength: 2,
		RuleIndex: 0, RuleName: "second-registered", Replaced: true,
	}})

	// Same language built by two different automaton constructions still ties
	// on length and falls back to registration order.
	chain := rewrite.NewAutomaton().Name("chain-xy")
	qx := chain.AddState(false)
	qy := chain.AddState(true)
	chain.AddTransition(0, 'x', qx)
	chain.AddTransition(qx, 'y', qy)
	faRule := rewrite.Rule{Name: "hand-built-fa", Auto: chain.MustBuild(), Replacement: []byte("FA")}
	litRule := rewrite.Rule{Name: "literal-fa", Auto: rewrite.LiteralPattern("xy"), Replacement: []byte("LIT")}
	gotFA := driveChunks(t, []rewrite.Rule{faRule, litRule}, []byte("xy"), []int{1})
	requireDecisionsEqual(t, gotFA, []rewrite.Decision{{
		Output: []byte("FA"), InputStart: 0, InputLength: 2,
		RuleIndex: 0, RuleName: "hand-built-fa", Replaced: true,
	}})
}

func TestNoMatchCopiesOneByteWithContiguousOffsets(t *testing.T) {
	rules := []rewrite.Rule{{Name: "zz", Auto: rewrite.LiteralPattern("zz"), Replacement: []byte("Z")}}
	msg := []byte("abc\x00\xff")

	got := driveChunks(t, rules, msg, []int{1})
	if len(got) != len(msg) {
		t.Fatalf("want %d copy decisions, got %d", len(msg), len(got))
	}
	var rebuilt []byte
	for i, d := range got {
		if d.RuleIndex != -1 || d.Replaced || d.InputLength != 1 || d.InputStart != int64(i) {
			t.Fatalf("copy decision %d wrong: %+v", i, d)
		}
		if len(d.Output) != 1 || d.Output[0] != msg[i] {
			t.Fatalf("copy decision %d output %q, want byte %q", i, d.Output, msg[i])
		}
		rebuilt = append(rebuilt, d.Output...)
	}
	if !bytes.Equal(rebuilt, msg) {
		t.Fatalf("copied output %q != input %q", rebuilt, msg)
	}
}

func TestRuleAlwaysConsumesAtLeastOneByte(t *testing.T) {
	// Start state is accepting (an epsilon/empty acceptance). The engine must
	// ignore the zero-length acceptance and only consume real bytes.
	b := rewrite.NewAutomaton().Name("accepting-start")
	b.SetAccept(0, true)
	q1 := b.AddState(true)
	b.AddTransition(0, 'a', q1)
	rules := []rewrite.Rule{{Name: "eps-start", Auto: b.MustBuild(), Replacement: []byte("X")}}

	// 'b' has no transition: one copied byte, not a zero-byte rule win.
	gotB := driveChunks(t, rules, []byte("b"), []int{1})
	requireDecisionsEqual(t, gotB, []rewrite.Decision{{
		Output: []byte("b"), InputStart: 0, InputLength: 1, RuleIndex: -1,
	}})

	// 'a' is accepted after one consumed byte.
	gotA := driveChunks(t, rules, []byte("a"), []int{1})
	requireDecisionsEqual(t, gotA, []rewrite.Decision{{
		Output: []byte("X"), InputStart: 0, InputLength: 1,
		RuleIndex: 0, RuleName: "eps-start", Replaced: true,
	}})
}

// allSuffixes enumerates every byte string over alphabet of length 0..maxLen.
func allSuffixes(alphabet []byte, maxLen int) [][]byte {
	out := [][]byte{{}}
	cur := make([]byte, 0, maxLen)
	var gen func(depth int)
	gen = func(depth int) {
		if depth == maxLen {
			return
		}
		for _, ch := range alphabet {
			cur = append(cur, ch)
			out = append(out, append([]byte(nil), cur...))
			gen(depth + 1)
			cur = cur[:len(cur)-1]
		}
	}
	gen(0)
	return out
}

// TestEmittedDecisionsAreStableUnderAnySuffix exhaustively checks the core
// streaming guarantee on small rule sets: after every byte-wise frame, the
// decisions already emitted must be a prefix of the offline decision sequence
// for received-bytes concatenated with EVERY enumerated future suffix.
func TestEmittedDecisionsAreStableUnderAnySuffix(t *testing.T) {
	cases := []struct {
		name     string
		rules    []rewrite.Rule
		messages [][]byte
		alphabet []byte
	}{
		{
			name: "same-output-different-length",
			rules: []rewrite.Rule{
				{Name: "a->X", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("X")},
				{Name: "ab->X", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("X")},
			},
			messages: [][]byte{[]byte("ab"), []byte("a"), []byte("acb"), []byte("aba")},
			alphabet: []byte{'a', 'b', 'c', 'x'},
		},
		{
			name: "three-level-prefix-chain",
			rules: []rewrite.Rule{
				{Name: "p->P", Auto: rewrite.LiteralPattern("p"), Replacement: []byte("P")},
				{Name: "pq->Q", Auto: rewrite.LiteralPattern("pq"), Replacement: []byte("Q")},
				{Name: "pqr->R", Auto: rewrite.LiteralPattern("pqr"), Replacement: []byte("R")},
				{Name: "z->Z", Auto: rewrite.LiteralPattern("z"), Replacement: []byte("Z")},
			},
			messages: [][]byte{[]byte("pqr"), []byte("pqz"), []byte("p"), []byte("pqx")},
			alphabet: []byte{'p', 'q', 'r', 'z', 'x'},
		},
		{
			name: "trie-with-short-literal",
			rules: []rewrite.Rule{
				{Name: "trie-ab-family", Auto: rewrite.LiteralsAutomaton([]byte("ab"), []byte("abc"), []byte("abd")), Replacement: []byte("T")},
				{Name: "a->A", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("A")},
			},
			messages: [][]byte{[]byte("abc"), []byte("abd"), []byte("ab"), []byte("ac")},
			alphabet: []byte{'a', 'b', 'c', 'd', 'x'},
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			suffixes := allSuffixes(tc.alphabet, 3)
			for mi, msg := range tc.messages {
				tr := rewrite.NewTransformer(mustRegistry(t, tc.rules))
				var emitted []rewrite.Decision
				var received []byte
				for i := 0; i < len(msg); i++ {
					received = append(received, msg[i])
					res, err := tr.Feed([]byte{msg[i]})
					if err != nil {
						t.Fatalf("msg#%d byte %d Feed: %v", mi, i, err)
					}
					emitted = append(emitted, res.Decisions...)

					for si, suffix := range suffixes {
						full := append(append([]byte(nil), received...), suffix...)
						want := referenceDecisions(t, full, tc.rules)
						if len(want) < len(emitted) {
							t.Fatalf("msg#%d after %q suffix#%d %q: reference has %d decisions, emitted %d",
								mi, received, si, suffix, len(want), len(emitted))
						}
						requireDecisionsEqual(t, emitted, want[:len(emitted)])
					}
				}
			}
		})
	}
}

// TestSameReplacementDifferentConsumedOffset pins the headline requirement:
// two rules may emit identical text while swallowing different input lengths;
// the downstream decision stream must report the longest match's consumed
// offset consistently across every frame cut and at end-of-stream.
func TestSameReplacementDifferentConsumedOffset(t *testing.T) {
	rules := []rewrite.Rule{
		{Name: "short-a", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("X")},
		{Name: "long-ab", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("X")},
	}
	wantAB := []rewrite.Decision{{
		Output: []byte("X"), InputStart: 0, InputLength: 2,
		RuleIndex: 1, RuleName: "long-ab", Replaced: true,
	}}
	wantAEOF := []rewrite.Decision{{
		Output: []byte("X"), InputStart: 0, InputLength: 1,
		RuleIndex: 0, RuleName: "short-a", Replaced: true,
	}}

	// Explicit frame sequence "a" then "b": the first frame must produce NO
	// decision because "a" may still extend into the longer "ab" match.
	tr := rewrite.NewTransformer(mustRegistry(t, rules))
	r1, err := tr.Feed([]byte("a"))
	if err != nil {
		t.Fatal(err)
	}
	if len(r1.Decisions) != 0 || len(r1.Output) != 0 {
		t.Fatalf("frame 'a' must stay pending, got %+v", r1)
	}
	if tr.ConsumedInput() != 0 {
		t.Fatalf("consumed after 'a' = %d, want 0", tr.ConsumedInput())
	}
	r2, err := tr.Feed([]byte("b"))
	if err != nil {
		t.Fatal(err)
	}
	requireDecisionsEqual(t, r2.Decisions, wantAB)
	if tr.ConsumedInput() != 2 {
		t.Fatalf("consumed after 'b' = %d, want 2", tr.ConsumedInput())
	}
	fin, err := tr.Finish()
	if err != nil {
		t.Fatal(err)
	}
	if len(fin.Decisions) != 0 {
		t.Fatalf("nothing should remain after 'ab', got %s", formatDecisions(fin.Decisions))
	}

	// Every other frame cut yields the same offset-bearing decision tuple.
	for _, sizes := range [][]int{{2}, {1}, {1, 1}, {1, 2}, {2, 1}} {
		got := driveChunks(t, rules, []byte("ab"), sizes)
		requireDecisionsEqual(t, got, wantAB)
	}

	// End-of-stream with only "a": the extendable "ab" possibility is settled
	// as unavailable, so the shorter rule wins and the consumed offset is 1.
	gotA := driveChunks(t, rules, []byte("a"), []int{1})
	requireDecisionsEqual(t, gotA, wantAEOF)
	gotAOneFrame := driveChunks(t, rules, []byte("a"), []int{10})
	requireDecisionsEqual(t, gotAOneFrame, wantAEOF)

	// Reversed registration: length decides, index follows the winner.
	reversed := []rewrite.Rule{rules[1], rules[0]}
	gotRev := driveChunks(t, reversed, []byte("ab"), []int{1})
	requireDecisionsEqual(t, gotRev, []rewrite.Decision{{
		Output: []byte("X"), InputStart: 0, InputLength: 2,
		RuleIndex: 0, RuleName: "long-ab", Replaced: true,
	}})

	// Offset chain is contiguous and totals the message length in every cut.
	for _, sizes := range [][]int{{2}, {1}, {3}} {
		got := driveChunks(t, rules, []byte("ab"), sizes)
		var nextStart int64
		for _, d := range got {
			if d.InputStart != nextStart {
				t.Fatalf("offset chain broken: decision start %d want %d", d.InputStart, nextStart)
			}
			nextStart += int64(d.InputLength)
		}
		if nextStart != 2 {
			t.Fatalf("offset chain total %d, want 2", nextStart)
		}
	}
}

func TestEndFrameSettlesHeldPartialMatches(t *testing.T) {
	// Only the two-byte rule exists; message ends after its first byte.
	rules := []rewrite.Rule{{Name: "ab->X", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("X")}}

	tr := rewrite.NewTransformer(mustRegistry(t, rules))
	res, err := tr.Feed([]byte("a"))
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Decisions) != 0 {
		t.Fatalf("partial prefix must be held, got %s", formatDecisions(res.Decisions))
	}
	fin, err := tr.Finish()
	if err != nil {
		t.Fatal(err)
	}
	// "a" alone is not accepted by the automaton -> copy the byte.
	requireDecisionsEqual(t, fin.Decisions, []rewrite.Decision{{
		Output: []byte("a"), InputStart: 0, InputLength: 1, RuleIndex: -1,
	}})
	if tr.ConsumedInput() != 1 {
		t.Fatalf("consumed=%d want 1", tr.ConsumedInput())
	}

	// A held longer candidate coexisting with a confirmed shorter match is
	// resolved by longest-available at the end frame.
	rules2 := []rewrite.Rule{
		{Name: "a->A", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("A")},
		{Name: "ab->B", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("B")},
	}
	got := driveChunks(t, rules2, []byte("a"), []int{1})
	requireDecisionsEqual(t, got, []rewrite.Decision{{
		Output: []byte("A"), InputStart: 0, InputLength: 1,
		RuleIndex: 0, RuleName: "a->A", Replaced: true,
	}})
}

func TestEmptyFramesAndEmptyMessage(t *testing.T) {
	rules := basicRules()
	tr := rewrite.NewTransformer(mustRegistry(t, rules))

	// Empty message.
	fin, err := tr.Finish()
	if err != nil {
		t.Fatal(err)
	}
	if len(fin.Decisions) != 0 || tr.ConsumedInput() != 0 {
		t.Fatalf("empty message must produce nothing, got %s consumed=%d",
			formatDecisions(fin.Decisions), tr.ConsumedInput())
	}
	if _, err := tr.Feed([]byte("a")); !errors.Is(err, rewrite.ErrEnded) {
		t.Fatalf("Feed after Finish error = %v, want ErrEnded", err)
	}

	// Empty frames interspersed with real frames do not change the result.
	tr2 := rewrite.NewTransformer(mustRegistry(t, rules))
	for _, f := range [][]byte{nil, []byte(""), []byte("a"), []byte{}, []byte("b"), nil} {
		if _, err := tr2.Feed(f); err != nil {
			t.Fatalf("Feed(%q): %v", f, err)
		}
	}
	fin2, err := tr2.Finish()
	if err != nil {
		t.Fatal(err)
	}
	all := fin2.Decisions
	// "ab" with basic rules -> ab->B (index 1), offset 0 length 2.
	requireDecisionsEqual(t, all, []rewrite.Decision{{
		Output: []byte("B"), InputStart: 0, InputLength: 2,
		RuleIndex: 1, RuleName: "ab->B", Replaced: true,
	}})
}

func TestCheckpointSaveRestoreInterleaving(t *testing.T) {
	rules := basicRules()
	msg := []byte("aababcxyzx")
	frames := [][]byte{[]byte("aa"), []byte("babc"), []byte("x"), []byte("yzx")}
	wantAll := referenceDecisions(t, msg, rules)

	newTransformer := func() *rewrite.Transformer {
		return rewrite.NewTransformer(mustRegistry(t, rules))
	}

	// Baseline: process every frame, collect per-frame decisions.
	base := newTransformer()
	perFrame := make([][]rewrite.Decision, 0, len(frames)+1)
	for _, f := range frames {
		res, err := base.Feed(f)
		if err != nil {
			t.Fatal(err)
		}
		perFrame = append(perFrame, res.Decisions)
	}
	fin, err := base.Finish()
	if err != nil {
		t.Fatal(err)
	}
	perFrame = append(perFrame, fin.Decisions)
	var baseline []rewrite.Decision
	for _, ds := range perFrame {
		baseline = append(baseline, ds...)
	}
	requireDecisionsEqual(t, baseline, wantAll)

	// Checkpoint after the first frame: pending is the held second 'a',
	// consumed offset is 1.
	cpAfterFrame1 := func() rewrite.Checkpoint {
		tr := newTransformer()
		for _, f := range frames[:1] {
			if _, err := tr.Feed(f); err != nil {
				t.Fatal(err)
			}
		}
		return tr.Save()
	}()
	if !bytes.Equal(cpAfterFrame1.Pending(), []byte("a")) {
		t.Fatalf("cp1 pending = %q, want %q", cpAfterFrame1.Pending(), "a")
	}
	if cpAfterFrame1.Consumed() != 1 || cpAfterFrame1.Ended() {
		t.Fatalf("cp1 metadata wrong: consumed=%d ended=%v", cpAfterFrame1.Consumed(), cpAfterFrame1.Ended())
	}

	// Restore cp1 into a transformer that has meanwhile processed unrelated
	// bytes (proving Restore overwrites all frame state), then replay the
	// remaining frames. The replay must reproduce the full baseline exactly.
	restored := newTransformer()
	if _, err := restored.Feed([]byte("zzzz")); err != nil {
		t.Fatal(err)
	}
	if err := restored.Restore(cpAfterFrame1); err != nil {
		t.Fatalf("Restore cp1: %v", err)
	}
	if !bytes.Equal(restored.PendingBytes(), []byte("a")) || restored.ConsumedInput() != 1 {
		t.Fatalf("restore did not reset state: pending=%q consumed=%d",
			restored.PendingBytes(), restored.ConsumedInput())
	}
	replayed := append([]rewrite.Decision(nil), perFrame[0]...)
	for _, f := range frames[1:] {
		res, err := restored.Feed(f)
		if err != nil {
			t.Fatal(err)
		}
		replayed = append(replayed, res.Decisions...)
	}
	rf, err := restored.Finish()
	if err != nil {
		t.Fatal(err)
	}
	replayed = append(replayed, rf.Decisions...)
	requireDecisionsEqual(t, replayed, wantAll)

	// Binary serialization of the checkpoint round-trips and restores equally.
	raw, err := cpAfterFrame1.MarshalBinary()
	if err != nil {
		t.Fatalf("MarshalBinary: %v", err)
	}
	var cpWire rewrite.Checkpoint
	if err := cpWire.UnmarshalBinary(raw); err != nil {
		t.Fatalf("UnmarshalBinary: %v", err)
	}
	restoredWire := newTransformer()
	if err := restoredWire.Restore(cpWire); err != nil {
		t.Fatalf("Restore wire cp: %v", err)
	}
	replayedWire := append([]rewrite.Decision(nil), perFrame[0]...)
	for _, f := range frames[1:] {
		res, err := restoredWire.Feed(f)
		if err != nil {
			t.Fatal(err)
		}
		replayedWire = append(replayedWire, res.Decisions...)
	}
	rfWire, _ := restoredWire.Finish()
	replayedWire = append(replayedWire, rfWire.Decisions...)
	requireDecisionsEqual(t, replayedWire, wantAll)

	// A second checkpoint after frame 3 (the isolated 'x' held for a possible
	// xyz extension) restores to a later point and replays only frame 4+EOF.
	cpAfterFrame3 := func() rewrite.Checkpoint {
		tr := newTransformer()
		for _, f := range frames[:3] {
			if _, err := tr.Feed(f); err != nil {
				t.Fatal(err)
			}
		}
		return tr.Save()
	}()
	if !bytes.Equal(cpAfterFrame3.Pending(), []byte("x")) {
		t.Fatalf("cp3 pending = %q, want %q", cpAfterFrame3.Pending(), "x")
	}
	if cpAfterFrame3.Consumed() != 6 {
		t.Fatalf("cp3 consumed = %d, want 6", cpAfterFrame3.Consumed())
	}
	restoredLate := newTransformer()
	if err := restoredLate.Restore(cpAfterFrame3); err != nil {
		t.Fatal(err)
	}
	late := append(append([]rewrite.Decision(nil), perFrame[0]...), perFrame[1]...)
	// perFrame[2] is frame 3 ("x") and emits nothing.
	res4, err := restoredLate.Feed(frames[3])
	if err != nil {
		t.Fatal(err)
	}
	late = append(late, res4.Decisions...)
	rfLate, err := restoredLate.Finish()
	if err != nil {
		t.Fatal(err)
	}
	late = append(late, rfLate.Decisions...)
	requireDecisionsEqual(t, late, wantAll)
}

func TestStreamWriterMiddlewareChunkedOutput(t *testing.T) {
	rules := basicRules()
	msg := []byte("aababcxyzx")
	wantDec := referenceDecisions(t, msg, rules)
	wantOutput := concat(wantDec)

	var buf bytes.Buffer
	sw := rewrite.NewStreamWriter(mustRegistry(t, rules), &buf)

	rng := rand.New(rand.NewSource(20261206))
	pos := 0
	for pos < len(msg) {
		n := rng.Intn(4) + 1
		end := pos + n
		if end > len(msg) {
			end = len(msg)
		}
		if written, err := sw.Write(msg[pos:end]); err != nil || written != end-pos {
			t.Fatalf("Write [%d:%d] = (%d, %v)", pos, end, written, err)
		}
		pos = end
	}
	if err := sw.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	if !bytes.Equal(buf.Bytes(), wantOutput) {
		t.Fatalf("middleware output %q, want %q", buf.Bytes(), wantOutput)
	}
	if sw.Transformer().ConsumedInput() != int64(len(msg)) {
		t.Fatalf("writer consumed %d, want %d", sw.Transformer().ConsumedInput(), len(msg))
	}
	// Close is idempotent; writes after close fail with ErrEnded.
	if err := sw.Close(); err != nil {
		t.Fatalf("second Close: %v", err)
	}
	if _, err := sw.Write([]byte("a")); !errors.Is(err, rewrite.ErrEnded) {
		t.Fatalf("Write after Close error = %v, want ErrEnded", err)
	}
}

func TestRegistrationAndLifecycleErrors(t *testing.T) {
	reg := rewrite.NewRegistry()
	if _, err := reg.Register(rewrite.Rule{Name: "nil-auto"}); err == nil {
		t.Fatal("expected error for nil automaton")
	}

	row := make([]int, rewrite.AlphabetSize)
	for i := range row {
		row[i] = -1
	}
	row[0] = 99 // references a state that does not exist
	bad := &rewrite.Automaton{Start: 0, Trans: [][]int{row}, Accept: []bool{false}}
	if _, err := reg.Register(rewrite.Rule{Name: "bad-fa", Auto: bad}); err == nil {
		t.Fatal("expected validation error for dangling transition")
	}

	// Registry with no valid rules behaves as copy-all.
	tr := rewrite.NewTransformer(reg)
	res, err := tr.Feed([]byte("abc"))
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Decisions) != 3 || len(res.Output) != 3 || res.Output[0] != 'a' {
		t.Fatalf("empty registry must copy all bytes immediately, got %+v", res)
	}
	if _, err := tr.Finish(); err != nil {
		t.Fatal(err)
	}
	if _, err := tr.Feed([]byte("a")); !errors.Is(err, rewrite.ErrEnded) {
		t.Fatalf("post-finish Feed error = %v, want ErrEnded", err)
	}

	if _, err := rewrite.NewTransformerFromRules(rewrite.Rule{Name: "bad", Auto: nil}); err == nil {
		t.Fatal("NewTransformerFromRules should reject invalid rules")
	}
}
