package predlock_test

import (
	"fmt"
	"strings"
	"testing"

	"predlock"
)

// TestSharedGapReportTrace executes the task's flagship schedule through the
// public replay API and logs the deterministic per-step trace. Running
//
//	go test -run TestSharedGapReportTrace -v
//
// prints the full report used as synthetic validation evidence.
func TestSharedGapReportTrace(t *testing.T) {
	layout := predlock.NewLayout(predlock.LeafPage{ID: "p1", Keys: []predlock.Key{10, 100}})

	events := make([]predlock.Event, 0, 24)
	for i := 1; i <= 12; i++ {
		events = append(events, predlock.BeginEvent(fmt.Sprintf("T%d", i)))
	}
	events = append(events,
		predlock.QueryEvent("T1", "Q1", predlock.Range(10, true, 30, true)),
		predlock.QueryEvent("T2", "Q2", predlock.Range(70, false, 100, true)),
		predlock.InsertEvent("T3", "I11", 11),
		predlock.InsertEvent("T4", "I30", 30),
		predlock.InsertEvent("T5", "I60", 60),
		predlock.InsertEvent("T6", "I70", 70),
		predlock.InsertEvent("T7", "I99", 99),
		predlock.InsertEvent("T8", "I10", 10),
		predlock.InsertEvent("T9", "I100", 100),
		predlock.CommitEvent("T1"),
		predlock.InsertEvent("T10", "I40", 40),
		predlock.InsertEvent("T11", "I29", 29),
		predlock.InsertEvent("T12", "I80", 80),
		predlock.CommitEvent("T2"),
	)

	results, err := predlock.ReplayScriptWithLayout(events, layout)
	if err != nil {
		t.Fatalf("replay flagship trace: %v", err)
	}
	report := predlock.FormatReport(results)
	t.Logf("\n%s", report)

	for _, want := range []string{
		"query=Q1 pred=(10, 30)",
		"query=Q2 pred=[70, 100)",
		"txn=T3 op=I11 kind=insert key=11 blockedByQueries=[Q1]",
		"txn=T6 op=I70 kind=insert key=70 blockedByQueries=[Q2]",
		"txn=T7 op=I99 kind=insert key=99 blockedByQueries=[Q2]",
		"granted : insert I11(txn=T3,key=11)",
		"granted : insert I70(txn=T6,key=70), insert I99(txn=T7,key=99), insert I80(txn=T12,key=80)",
	} {
		if !strings.Contains(report, want) {
			t.Errorf("trace report missing expected line %q", want)
		}
	}
}
