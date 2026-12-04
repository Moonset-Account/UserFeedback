// Command delegation-demo runs self-contained synthetic scenarios for the
// delegation verifier: a joint-coverage pass, an out-of-bounds case with the
// minimal counterexample, and a live local-request check. It uses no network
// or external data.
package main

import (
	"fmt"
	"os"
	"strings"

	"delegation"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "demo failed: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	sch := &delegation.Schema{
		MaxDepth:  3,
		RootTypes: []string{"R"},
		AllowedChildren: map[string][]string{
			"R":  {"G1", "G2", "G3"},
			"G1": {"LA"},
			"G2": {"LB"},
			"G3": {"LC"},
		},
		TerminalValues: map[string][]string{
			"LA": {"a1", "a2"},
			"LB": {"b1", "b2"},
			"LC": {"c1"},
		},
	}

	appWild := delegation.NewPattern("workstation-wild",
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.NewPNode(delegation.Wildcard, delegation.NoValue(),
				delegation.Required(delegation.Leaf(delegation.Wildcard, delegation.AnyValue()))))))

	parentBranches := []*delegation.Pattern{
		branchPattern("parent-g1", "G1", "LA"),
		branchPattern("parent-g2", "G2", "LB"),
		branchPattern("parent-g3", "G3", "LC"),
	}

	fmt.Println("== Scenario 1: parent patterns jointly cover the application ==")
	rep, err := delegation.VerifyDelegation(sch, parentBranches, []*delegation.Pattern{appWild})
	if err != nil {
		return err
	}
	fmt.Printf("OK=%v  app trees examined=%d  violations=%d\n", rep.OK, rep.AppTreeCount, rep.ViolatingCount)

	fmt.Println()
	fmt.Println("== Scenario 2: G3 branch is missing from the parent permission ==")
	rep2, err := delegation.VerifyDelegation(sch, parentBranches[:2], []*delegation.Pattern{appWild})
	if err != nil {
		return err
	}
	fmt.Printf("OK=%v  app trees examined=%d  violations=%d\n", rep2.OK, rep2.AppTreeCount, rep2.ViolatingCount)
	if rep2.Counterexample != nil {
		fmt.Printf("minimal out-of-bounds request (%d nodes):\n%s\n",
			rep2.CounterexampleNodes, render(rep2.Counterexample, 0))
	}

	fmt.Println()
	fmt.Println("== Scenario 3: same matcher checks a live local request ==")
	v, err := delegation.NewVerifier(sch, parentBranches[:2], []*delegation.Pattern{appWild})
	if err != nil {
		return err
	}
	live := &delegation.Node{Type: "R", Children: []*delegation.Node{
		{Type: "G3", Children: []*delegation.Node{{Type: "LC", Value: "c1"}}},
	}}
	rc := v.CheckRequest(live)
	fmt.Printf("request:\n%s", render(live, 0))
	fmt.Printf("schemaValid=%v  appSigns=%v (pattern %q)  parentAllows=%v (pattern %q)\n",
		rc.Valid, rc.AppSigns, rc.MatchedAppPattern, rc.ParentAllows, rc.MatchedParentPattern)
	if rc.ValidationError != nil {
		fmt.Printf("validation error: %v\n", rc.ValidationError)
	}

	fmt.Println()
	fmt.Println("All demo scenarios completed.")
	return nil
}

func branchPattern(name, group, leaf string) *delegation.Pattern {
	return delegation.NewPattern(name,
		delegation.NewPNode("R", delegation.NoValue(),
			delegation.Required(delegation.NewPNode(group, delegation.NoValue(),
				delegation.Required(delegation.Leaf(leaf, delegation.AnyValue()))))))
}

func render(n *delegation.Node, depth int) string {
	var b strings.Builder
	indent := strings.Repeat("  ", depth)
	if n.Value != "" {
		fmt.Fprintf(&b, "%s%s = %q\n", indent, n.Type, n.Value)
	} else {
		fmt.Fprintf(&b, "%s%s\n", indent, n.Type)
	}
	for _, c := range n.Children {
		b.WriteString(render(c, depth+1))
	}
	return b.String()
}
