// Command auditdemo runs a small fully synthetic scenario through the
// auditbus/rewrite streaming transformer. It is a manual verification aid;
// the authoritative behavioral checks are in ../rewrite/*_test.go.
package main

import (
	"bytes"
	"fmt"

	"auditbus/rewrite"
)

func mustFeed(t *rewrite.Transformer, frame []byte) rewrite.FrameResult {
	res, err := t.Feed(frame)
	if err != nil {
		panic(err)
	}
	return res
}

func printDecisions(prefix string, ds []rewrite.Decision) {
	for _, d := range ds {
		fmt.Printf("%s start=%d consumed=%d rule=%d name=%q output=%q\n",
			prefix, d.InputStart, d.InputLength, d.RuleIndex, d.RuleName, string(d.Output))
	}
}

func main() {
	// --- Scenario 1: overlapping longest-match rules over arbitrary frames.
	reg := rewrite.NewRegistry()
	reg.MustRegister(rewrite.Rule{Name: "a->A", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("A")})
	reg.MustRegister(rewrite.Rule{Name: "ab->B", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("B")})
	reg.MustRegister(rewrite.Rule{Name: "abc->C", Auto: rewrite.LiteralPattern("abc"), Replacement: []byte("C")})
	reg.MustRegister(rewrite.Rule{Name: "x-delete", Auto: rewrite.LiteralPattern("x"), Replacement: []byte("")})

	msg := []byte("aababcx")
	frames := [][]byte{[]byte("aa"), []byte("babc"), []byte("x")}
	tr := rewrite.NewTransformer(reg)
	var out bytes.Buffer

	fmt.Printf("message=%q frames=%v\n", msg, frames)
	for i, f := range frames {
		res := mustFeed(tr, f)
		fmt.Printf("frame %d %q: %d stable decision(s), pending=%q consumed=%d\n",
			i+1, f, len(res.Decisions), tr.PendingBytes(), tr.ConsumedInput())
		printDecisions("  decision:", res.Decisions)
		out.Write(res.Output)
	}
	fin, err := tr.Finish()
	if err != nil {
		panic(err)
	}
	printDecisions("  end:", fin.Decisions)
	out.Write(fin.Output)
	fmt.Printf("=> downstream output=%q total consumed=%d/%d\n\n", out.String(), tr.ConsumedInput(), len(msg))

	// --- Scenario 2: identical replacement text, different consumed length.
	reg2 := rewrite.NewRegistry()
	reg2.MustRegister(rewrite.Rule{Name: "a", Auto: rewrite.LiteralPattern("a"), Replacement: []byte("X")})
	reg2.MustRegister(rewrite.Rule{Name: "ab", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("X")})

	t2 := rewrite.NewTransformer(reg2)
	r1 := mustFeed(t2, []byte("a"))
	fmt.Printf("same-output case: after frame \"a\": decisions=%d consumed=%d (longer match still possible -> held)\n",
		len(r1.Decisions), t2.ConsumedInput())
	r2 := mustFeed(t2, []byte("b"))
	printDecisions("  ", r2.Decisions)
	_, _ = t2.Finish()
	fmt.Printf("=> offset of the winning decision is 2 even though output is just %q\n\n", "X")

	// End-of-stream with only "a": the extendable match is settled as absent.
	t3 := rewrite.NewTransformer(reg2)
	_ = mustFeed(t3, []byte("a"))
	end3, _ := t3.Finish()
	printDecisions("EOF-with-a:", end3.Decisions)
	fmt.Printf("=> same output %q but consumed offset length is 1\n\n", "X")

	// --- Scenario 3: save/restore cross-frame state, then replay.
	t4 := rewrite.NewTransformer(reg)
	pre := mustFeed(t4, []byte("aa")) // decision A was already delivered upstream
	cp := t4.Save()
	fmt.Printf("checkpoint after frame \"aa\": pending=%q consumed=%d pre-checkpoint output=%q\n",
		cp.Pending(), cp.Consumed(), pre.Output)

	wire, err := cp.MarshalBinary()
	if err != nil {
		panic(err)
	}
	var cpWire rewrite.Checkpoint
	if err := cpWire.UnmarshalBinary(wire); err != nil {
		panic(err)
	}
	t5 := rewrite.NewTransformer(reg)
	if err := t5.Restore(cpWire); err != nil {
		panic(err)
	}
	var replay bytes.Buffer
	replay.Write(pre.Output) // decisions delivered before the checkpoint
	for _, f := range frames[1:] {
		res := mustFeed(t5, f)
		replay.Write(res.Output)
	}
	fin5, _ := t5.Finish()
	replay.Write(fin5.Output)
	fmt.Printf("restored+replayed complete output=%q; equals full run: %v\n",
		replay.String(), replay.String() == out.String())
}
