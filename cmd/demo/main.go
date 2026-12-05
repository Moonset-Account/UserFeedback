// Command demo runs the checker on a small synthetic two-rotation shift scenario.
// It is a local, offline example and does not read credentials or contact any
// external service.
package main

import (
	"fmt"
	"os"
	"time"

	"shiftauth"
)

func main() {
	base := time.Date(2026, time.December, 6, 0, 0, 0, 0, time.UTC)
	hour := func(n int) time.Time { return base.Add(time.Duration(n) * time.Hour) }
	interval := func(start, end int) shiftauth.Interval {
		return shiftauth.NewInterval(hour(start), hour(end))
	}

	input := &shiftauth.Input{
		Arrivals: []shiftauth.ArrivalSlip{
			{ID: "arrival-alice", PersonID: "alice", Interval: interval(0, 100)},
			{ID: "arrival-bob", PersonID: "bob", Interval: interval(0, 100)},
		},
		Receipts: []shiftauth.CheckInReceipt{
			{ID: "receipt-alice-W1", PersonID: "alice", WorkstationID: "W1", Interval: interval(0, 100)},
			{ID: "receipt-alice-W2", PersonID: "alice", WorkstationID: "W2", Interval: interval(0, 100)},
			{ID: "receipt-bob-W1", PersonID: "bob", WorkstationID: "W1", Interval: interval(0, 100)},
			{ID: "receipt-bob-W2", PersonID: "bob", WorkstationID: "W2", Interval: interval(0, 100)},
		},
		Handovers: []shiftauth.HandoverRecord{
			{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: interval(10, 90)},
			{ID: "H2", GiverID: "bob", ReceiverID: "alice", Interval: interval(20, 80)},
		},
	}

	report, err := shiftauth.Analyze(input)
	if err != nil {
		fmt.Fprintf(os.Stderr, "analysis failed: %v\n", err)
		os.Exit(1)
	}

	fmt.Printf("feasible=%v distinct_schedules=%d returned_alternatives=%d certain_pairs=%v\n",
		report.Feasible, report.ScheduleCount, len(report.Alternatives), report.CertainPairs)
	for index, arrangement := range report.Alternatives {
		fmt.Printf("\narrangement %d (%s)\n", index+1, arrangement.Signature)
		for _, plan := range arrangement.Plans {
			fmt.Printf("  %s: %s@%s gives to %s@%s; feasible window [%s, %s]; representative %s\n",
				plan.HandoverID,
				plan.Giver.PersonID, plan.Giver.WorkstationID,
				plan.Receiver.PersonID, plan.Receiver.WorkstationID,
				plan.Window.Start.Format(time.RFC3339),
				plan.Window.End.Format(time.RFC3339),
				plan.RepresentativeTime.Format(time.RFC3339),
			)
		}
	}
}
