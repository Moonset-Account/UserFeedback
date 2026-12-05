package rewrite_test

import (
	"fmt"

	"auditbus/rewrite"
)

// ExampleTransformer_sameReplacementDifferentConsumption demonstrates the
// headline offset guarantee: rules may emit identical replacement text while
// swallowing different numbers of input bytes; the streaming engine holds the
// shorter decision until a longer match is ruled out or confirmed.
func ExampleTransformer_sameReplacementDifferentConsumption() {
	reg := rewrite.NewRegistry()
	reg.MustRegister(rewrite.Rule{
		Name:        "one-byte-a",
		Auto:        rewrite.LiteralPattern("a"),
		Replacement: []byte("X"),
	})
	reg.MustRegister(rewrite.Rule{
		Name:        "two-byte-ab",
		Auto:        rewrite.LiteralPattern("ab"),
		Replacement: []byte("X"),
	})

	tr := rewrite.NewTransformer(reg)

	first, _ := tr.Feed([]byte("a"))
	fmt.Printf("after frame 'a': decisions=%d consumed=%d\n", len(first.Decisions), tr.ConsumedInput())

	second, _ := tr.Feed([]byte("b"))
	for _, d := range second.Decisions {
		fmt.Printf("decision: rule=%d start=%d consumed=%d output=%s\n",
			d.RuleIndex, d.InputStart, d.InputLength, d.Output)
	}

	final, _ := tr.Finish()
	fmt.Printf("after finish: decisions=%d consumed=%d\n", len(final.Decisions), tr.ConsumedInput())

	// Output:
	// after frame 'a': decisions=0 consumed=0
	// decision: rule=1 start=0 consumed=2 output=X
	// after finish: decisions=0 consumed=2
}
