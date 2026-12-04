// Command predlock-demo runs a local synthetic schedule through the predicate
// lock manager and prints the per-step report. It uses only the standard
// library and the predlock package.
//
// Run from the module root:
//
//	go run ./cmd/predlock-demo
package main

import (
	"fmt"
	"os"

	"predlock"
)

func mustApply(m *predlock.Manager, e predlock.Event, results *[]predlock.StepResult) {
	r, err := m.Apply(e)
	if err != nil {
		fmt.Fprintf(os.Stderr, "step %s failed: %v\n", e.Kind, err)
		os.Exit(1)
	}
	*results = append(*results, r)
}

func main() {
	// One physical gap (10,100) in leaf page p1. Two queries cover only
	// partial key ranges inside that shared gap.
	layout := predlock.NewLayout(predlock.LeafPage{ID: "p1", Keys: []predlock.Key{10, 100}})
	m := predlock.NewManagerWithLayout(layout)
	var results []predlock.StepResult

	for _, txn := range []string{"T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9", "T10", "T11", "T12"} {
		mustApply(m, predlock.BeginEvent(txn), &results)
	}

	mustApply(m, predlock.QueryEvent("T1", "Q1", predlock.Range(10, true, 30, true)), &results)   // (10,30)
	mustApply(m, predlock.QueryEvent("T2", "Q2", predlock.Range(70, false, 100, true)), &results) // [70,100)

	mustApply(m, predlock.InsertEvent("T3", "I11", 11), &results)   // blocked by Q1
	mustApply(m, predlock.InsertEvent("T4", "I30", 30), &results)   // Q1 open high -> proceeds
	mustApply(m, predlock.InsertEvent("T5", "I60", 60), &results)   // uncovered hole -> proceeds
	mustApply(m, predlock.InsertEvent("T6", "I70", 70), &results)   // blocked by Q2 (closed low)
	mustApply(m, predlock.InsertEvent("T7", "I99", 99), &results)   // blocked by Q2
	mustApply(m, predlock.InsertEvent("T8", "I10", 10), &results)   // Q1 open low -> proceeds
	mustApply(m, predlock.InsertEvent("T9", "I100", 100), &results) // Q2 open high -> proceeds

	mustApply(m, predlock.CommitEvent("T1"), &results) // release Q1: I11 wakes

	mustApply(m, predlock.InsertEvent("T10", "I40", 40), &results) // unrelated hole insert proceeds
	mustApply(m, predlock.InsertEvent("T11", "I29", 29), &results) // released Q1 range now free
	mustApply(m, predlock.InsertEvent("T12", "I80", 80), &results) // still blocked by Q2

	mustApply(m, predlock.CommitEvent("T2"), &results) // release Q2: I70/I99/I80 wake

	fmt.Print(predlock.FormatReport(results))
	fmt.Printf("\nfinal waiters: %d\n", len(m.Waiters()))
	fmt.Printf("logged events: %d\n", len(m.Events()))
}
