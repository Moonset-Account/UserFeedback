package shiftauth_test

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
	"time"

	"shiftauth"
)

var testBase = time.Date(2026, time.December, 6, 0, 0, 0, 0, time.UTC)

func ts(hour int) time.Time {
	return testBase.Add(time.Duration(hour) * time.Hour)
}

func closedInterval(startHour, endHour int) shiftauth.Interval {
	return shiftauth.NewInterval(ts(startHour), ts(endHour))
}

func mustAnalyze(t *testing.T, in *shiftauth.Input) *shiftauth.Report {
	t.Helper()
	report, err := shiftauth.Analyze(in)
	if err != nil {
		t.Fatalf("Analyze returned unexpected error: %v", err)
	}
	if report == nil {
		t.Fatal("Analyze returned nil report")
	}
	return report
}

func scheduleStationMap(arrangement shiftauth.Arrangement) map[string]string {
	result := make(map[string]string)
	for _, plan := range arrangement.Plans {
		result[plan.HandoverID+"/giver"] = plan.Giver.WorkstationID
		result[plan.HandoverID+"/receiver"] = plan.Receiver.WorkstationID
	}
	return result
}

func findPlan(t *testing.T, arrangement shiftauth.Arrangement, handoverID string) shiftauth.HandoverPlan {
	t.Helper()
	for _, plan := range arrangement.Plans {
		if plan.HandoverID == handoverID {
			return plan
		}
	}
	t.Fatalf("arrangement %q has no handover %q", arrangement.Signature, handoverID)
	return shiftauth.HandoverPlan{}
}

func findArrival(t *testing.T, in *shiftauth.Input, id string) shiftauth.ArrivalSlip {
	t.Helper()
	for _, slip := range in.Arrivals {
		if slip.ID == id {
			return slip
		}
	}
	t.Fatalf("arrival slip %q not found", id)
	return shiftauth.ArrivalSlip{}
}

func findReceipt(t *testing.T, in *shiftauth.Input, id string) shiftauth.CheckInReceipt {
	t.Helper()
	for _, receipt := range in.Receipts {
		if receipt.ID == id {
			return receipt
		}
	}
	t.Fatalf("receipt %q not found", id)
	return shiftauth.CheckInReceipt{}
}

// assertLegalArrangement independently recomputes the central constraints from
// the public input and the returned arrangement.
func assertLegalArrangement(t *testing.T, in *shiftauth.Input, arrangement shiftauth.Arrangement) {
	t.Helper()

	handovers := make(map[string]shiftauth.HandoverRecord, len(in.Handovers))
	for _, h := range in.Handovers {
		handovers[h.ID] = h
	}

	for _, plan := range arrangement.Plans {
		handover, ok := handovers[plan.HandoverID]
		if !ok {
			t.Fatalf("arrangement references unknown handover %q", plan.HandoverID)
		}
		if plan.Giver.PersonID != handover.GiverID || plan.Receiver.PersonID != handover.ReceiverID {
			t.Fatalf("plan %q changed directed parties", plan.HandoverID)
		}
		if plan.Giver.WorkstationID == plan.Receiver.WorkstationID {
			t.Fatalf("handover %q uses one workstation for both roles", plan.HandoverID)
		}
		if !plan.Window.Valid() || !plan.Window.Contains(plan.RepresentativeTime) {
			t.Fatalf("handover %q has invalid window/representative time: %+v", plan.HandoverID, plan.Window)
		}

		giverWindow := roleSupportWindow(t, in, handover, plan.Giver)
		receiverWindow := roleSupportWindow(t, in, handover, plan.Receiver)
		wantWindow, ok := giverWindow.Intersect(receiverWindow)
		if !ok {
			t.Fatalf("handover %q recomputed empty window", plan.HandoverID)
		}
		if plan.Window != wantWindow {
			t.Fatalf("handover %q window = %+v, want recomputed %+v", plan.HandoverID, plan.Window, wantWindow)
		}
		if !wantWindow.Contains(plan.RepresentativeTime) {
			t.Fatalf("representative time %v outside recomputed window %+v", plan.RepresentativeTime, wantWindow)
		}
	}

	for i, first := range arrangement.Plans {
		for j := i + 1; j < len(arrangement.Plans); j++ {
			second := arrangement.Plans[j]
			if !first.Window.Overlaps(second.Window) {
				continue
			}
			checkSharedRoleStation(t, first.HandoverID, first.Giver, second.HandoverID, second.Giver)
			checkSharedRoleStation(t, first.HandoverID, first.Giver, second.HandoverID, second.Receiver)
			checkSharedRoleStation(t, first.HandoverID, first.Receiver, second.HandoverID, second.Giver)
			checkSharedRoleStation(t, first.HandoverID, first.Receiver, second.HandoverID, second.Receiver)
		}
	}
}

func roleSupportWindow(t *testing.T, in *shiftauth.Input, handover shiftauth.HandoverRecord, assignment shiftauth.RoleAssignment) shiftauth.Interval {
	t.Helper()
	arrival := findArrival(t, in, assignment.ArrivalSlipID)
	receipt := findReceipt(t, in, assignment.ReceiptID)
	if arrival.PersonID != assignment.PersonID {
		t.Fatalf("arrival %q belongs to %q, assignment says %q", arrival.ID, arrival.PersonID, assignment.PersonID)
	}
	if receipt.PersonID != assignment.PersonID || receipt.WorkstationID != assignment.WorkstationID {
		t.Fatalf("receipt %q does not support %s@%s", receipt.ID, assignment.PersonID, assignment.WorkstationID)
	}
	window, ok := handover.Interval.Intersect(arrival.Interval)
	if !ok {
		t.Fatalf("handover %s and arrival %s do not intersect", handover.ID, arrival.ID)
	}
	window, ok = window.Intersect(receipt.Interval)
	if !ok {
		t.Fatalf("handover %s/arrival %s and receipt %s do not intersect", handover.ID, arrival.ID, receipt.ID)
	}
	return window
}

func checkSharedRoleStation(t *testing.T, firstID string, first shiftauth.RoleAssignment, secondID string, second shiftauth.RoleAssignment) {
	t.Helper()
	if first.PersonID == second.PersonID && first.WorkstationID != second.WorkstationID {
		t.Fatalf("person %s uses %s@%s in overlapping %s and %s@%s in %s",
			first.PersonID, first.WorkstationID, firstID, firstID,
			second.WorkstationID, secondID, secondID)
	}
}

func fixedPairingInput() *shiftauth.Input {
	return &shiftauth.Input{
		Arrivals: []shiftauth.ArrivalSlip{
			{ID: "arrival-alice", PersonID: "alice", Interval: closedInterval(8, 18)},
			{ID: "arrival-bob", PersonID: "bob", Interval: closedInterval(8, 18)},
		},
		Receipts: []shiftauth.CheckInReceipt{
			{ID: "receipt-alice-W1", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(8, 18)},
			{ID: "receipt-bob-W2", PersonID: "bob", WorkstationID: "W2", Interval: closedInterval(8, 18)},
		},
		Handovers: []shiftauth.HandoverRecord{
			{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: closedInterval(9, 10)},
		},
	}
}

func TestFixedPairingAndDeterminedWindow(t *testing.T) {
	input := fixedPairingInput()
	report := mustAnalyze(t, input)

	if !report.Feasible {
		t.Fatalf("expected feasible report, issues: %v", report.Issues)
	}
	if report.ScheduleCount != 1 || report.InterpretationCount != 1 {
		t.Fatalf("counts = schedules %d interpretations %d, want 1/1", report.ScheduleCount, report.InterpretationCount)
	}
	if len(report.Arrangements) != 1 || len(report.Alternatives) != 1 {
		t.Fatalf("arrangements=%d alternatives=%d, want 1/1", len(report.Arrangements), len(report.Alternatives))
	}
	if report.People[0] != "alice" || report.People[1] != "bob" {
		t.Fatalf("people = %v", report.People)
	}
	if !reflect.DeepEqual(report.Workstations, []string{"W1", "W2"}) {
		t.Fatalf("workstations = %v", report.Workstations)
	}

	handoverReport := report.Handover("H1")
	if handoverReport == nil {
		t.Fatal("missing H1 report")
	}
	wantWindows := []shiftauth.Interval{closedInterval(9, 10)}
	if !reflect.DeepEqual(handoverReport.FeasibleWindows, wantWindows) {
		t.Fatalf("windows = %+v, want %+v", handoverReport.FeasibleWindows, wantWindows)
	}

	wantCertain := []shiftauth.RoleAssignment{
		{HandoverID: "H1", Role: shiftauth.RoleGiver, PersonID: "alice", WorkstationID: "W1"},
		{HandoverID: "H1", Role: shiftauth.RoleReceiver, PersonID: "bob", WorkstationID: "W2"},
	}
	if !reflect.DeepEqual(handoverReport.CertainAssignments, wantCertain) {
		t.Fatalf("certain assignments = %+v, want %+v", handoverReport.CertainAssignments, wantCertain)
	}
	wantPairs := []shiftauth.Pair{
		{PersonID: "alice", WorkstationID: "W1"},
		{PersonID: "bob", WorkstationID: "W2"},
	}
	if !reflect.DeepEqual(report.CertainPairs, wantPairs) {
		t.Fatalf("certain pairs = %+v, want %+v", report.CertainPairs, wantPairs)
	}

	arrangement := report.Arrangements[0]
	assertLegalArrangement(t, input, arrangement)
	plan := findPlan(t, arrangement, "H1")
	if plan.Window != closedInterval(9, 10) || !plan.RepresentativeTime.Equal(ts(9)) {
		t.Fatalf("plan timing = window %+v representative %v", plan.Window, plan.RepresentativeTime)
	}
	if plan.Giver.ArrivalSlipID != "arrival-alice" || plan.Giver.ReceiptID != "receipt-alice-W1" {
		t.Fatalf("giver records = %+v", plan.Giver)
	}
	if plan.Receiver.ArrivalSlipID != "arrival-bob" || plan.Receiver.ReceiptID != "receipt-bob-W2" {
		t.Fatalf("receiver records = %+v", plan.Receiver)
	}

	second, err := shiftauth.Verify(input)
	if err != nil {
		t.Fatalf("Verify alias error: %v", err)
	}
	if !reflect.DeepEqual(report, second) {
		t.Fatal("Analyze and Verify produced different reports")
	}
}

func TestClosedEndpointIsCovered(t *testing.T) {
	input := &shiftauth.Input{
		Arrivals: []shiftauth.ArrivalSlip{
			{ID: "arrival-alice", PersonID: "alice", Interval: closedInterval(0, 10)},
			{ID: "arrival-bob", PersonID: "bob", Interval: closedInterval(0, 30)},
		},
		Receipts: []shiftauth.CheckInReceipt{
			{ID: "receipt-alice-W1", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(10, 30)},
			{ID: "receipt-bob-W2", PersonID: "bob", WorkstationID: "W2", Interval: closedInterval(0, 30)},
		},
		Handovers: []shiftauth.HandoverRecord{
			{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: closedInterval(10, 20)},
		},
	}
	report := mustAnalyze(t, input)
	if !report.Feasible {
		t.Fatalf("endpoint-only intersection should be feasible: %v", report.Issues)
	}
	plan := findPlan(t, report.Arrangements[0], "H1")
	want := closedInterval(10, 10)
	if plan.Window != want {
		t.Fatalf("window = %+v, want closed endpoint %+v", plan.Window, want)
	}
	if !plan.Window.Contains(ts(10)) || !plan.RepresentativeTime.Equal(ts(10)) {
		t.Fatalf("endpoint time was not selected/covered: %v", plan.RepresentativeTime)
	}
	assertLegalArrangement(t, input, report.Arrangements[0])
}

func TestValidationRejectsMalformedInput(t *testing.T) {
	cases := map[string]*shiftauth.Input{
		"nil": nil,
		"inverted handover interval": {
			Handovers: []shiftauth.HandoverRecord{
				{ID: "H", GiverID: "a", ReceiverID: "b", Interval: closedInterval(10, 9)},
			},
		},
		"empty giver": {
			Handovers: []shiftauth.HandoverRecord{
				{ID: "H", GiverID: " ", ReceiverID: "b", Interval: closedInterval(0, 1)},
			},
		},
		"same giver and receiver": {
			Handovers: []shiftauth.HandoverRecord{
				{ID: "H", GiverID: "a", ReceiverID: "a", Interval: closedInterval(0, 1)},
			},
		},
		"invalid receipt interval": {
			Receipts: []shiftauth.CheckInReceipt{
				{ID: "R", PersonID: "a", WorkstationID: "W", Interval: closedInterval(2, 1)},
			},
		},
		"empty workstation": {
			Receipts: []shiftauth.CheckInReceipt{
				{ID: "R", PersonID: "a", WorkstationID: " ", Interval: closedInterval(0, 1)},
			},
		},
	}
	for name, input := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := shiftauth.Analyze(input); err == nil {
				t.Fatal("Analyze expected validation error, got nil")
			}
		})
	}
}

func TestInfeasibleEvidenceCases(t *testing.T) {
	t.Run("missing arrival slip", func(t *testing.T) {
		input := &shiftauth.Input{
			Arrivals: []shiftauth.ArrivalSlip{
				{ID: "arrival-bob", PersonID: "bob", Interval: closedInterval(0, 100)},
			},
			Receipts: []shiftauth.CheckInReceipt{
				{ID: "r-a", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(0, 100)},
				{ID: "r-b", PersonID: "bob", WorkstationID: "W2", Interval: closedInterval(0, 100)},
			},
			Handovers: []shiftauth.HandoverRecord{
				{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: closedInterval(10, 20)},
			},
		}
		report := mustAnalyze(t, input)
		if report.Feasible || len(report.Arrangements) != 0 || len(report.Alternatives) != 0 {
			t.Fatalf("expected infeasible empty arrangements: %+v", report)
		}
		if len(report.Issues) == 0 || !strings.Contains(report.Issues[0], "no arrival slip for alice") {
			t.Fatalf("issues = %v, want missing arrival diagnostic", report.Issues)
		}
	})

	t.Run("same workstation for both roles", func(t *testing.T) {
		input := &shiftauth.Input{
			Arrivals: []shiftauth.ArrivalSlip{
				{ID: "a-a", PersonID: "alice", Interval: closedInterval(0, 100)},
				{ID: "a-b", PersonID: "bob", Interval: closedInterval(0, 100)},
			},
			Receipts: []shiftauth.CheckInReceipt{
				{ID: "r-a", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(0, 100)},
				{ID: "r-b", PersonID: "bob", WorkstationID: "W1", Interval: closedInterval(0, 100)},
			},
			Handovers: []shiftauth.HandoverRecord{
				{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: closedInterval(10, 20)},
			},
		}
		report := mustAnalyze(t, input)
		if report.Feasible {
			t.Fatalf("same workstation must be infeasible: %+v", report.Arrangements)
		}
		if len(report.Issues) == 0 || !strings.Contains(report.Issues[0], "distinct workstations") {
			t.Fatalf("issues = %v, want distinct-workstation diagnostic", report.Issues)
		}
	})
}

func interleavingInput(secondStart, secondEnd int) *shiftauth.Input {
	return &shiftauth.Input{
		Arrivals: []shiftauth.ArrivalSlip{
			{ID: "arrival-alice", PersonID: "alice", Interval: closedInterval(0, 40)},
			{ID: "arrival-bob", PersonID: "bob", Interval: closedInterval(0, 40)},
			{ID: "arrival-carol", PersonID: "carol", Interval: closedInterval(0, 40)},
		},
		Receipts: []shiftauth.CheckInReceipt{
			{ID: "receipt-alice-W1", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(0, 40)},
			{ID: "receipt-alice-W2", PersonID: "alice", WorkstationID: "W2", Interval: closedInterval(0, 40)},
			{ID: "receipt-bob-W2", PersonID: "bob", WorkstationID: "W2", Interval: closedInterval(0, 40)},
			{ID: "receipt-carol-W1", PersonID: "carol", WorkstationID: "W1", Interval: closedInterval(0, 40)},
		},
		Handovers: []shiftauth.HandoverRecord{
			{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: closedInterval(0, 10)},
			{ID: "H2", GiverID: "carol", ReceiverID: "alice", Interval: closedInterval(secondStart, secondEnd)},
		},
	}
}

func TestInterleavingOverlapBoundaryAndRotation(t *testing.T) {
	cases := []struct {
		name         string
		start        int
		end          int
		wantFeasible bool
	}{
		{name: "overlapping ranges conflict", start: 5, end: 15, wantFeasible: false},
		{name: "touching endpoint conflict", start: 10, end: 20, wantFeasible: false},
		{name: "disjoint ranges allow rotation", start: 20, end: 30, wantFeasible: true},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			input := interleavingInput(tc.start, tc.end)
			report := mustAnalyze(t, input)
			if report.Feasible != tc.wantFeasible {
				t.Fatalf("Feasible = %v, want %v; issues=%v", report.Feasible, tc.wantFeasible, report.Issues)
			}

			if !tc.wantFeasible {
				if len(report.Arrangements) != 0 {
					t.Fatalf("conflicting interleaving produced %d arrangements", len(report.Arrangements))
				}
				foundGlobalIssue := false
				for _, issue := range report.Issues {
					if strings.Contains(issue, "overlapping-handover station constraints") {
						foundGlobalIssue = true
					}
				}
				if !foundGlobalIssue {
					t.Fatalf("issues %v do not explain global overlap conflict", report.Issues)
				}
				return
			}

			if report.ScheduleCount != 1 {
				t.Fatalf("ScheduleCount = %d, want 1", report.ScheduleCount)
			}
			arrangement := report.Arrangements[0]
			assertLegalArrangement(t, input, arrangement)
			stations := scheduleStationMap(arrangement)
			want := map[string]string{
				"H1/giver":    "W1", // Bob only has W2, so Alice cannot use W2 in H1.
				"H1/receiver": "W2",
				"H2/giver":    "W1", // Carol only has W1.
				"H2/receiver": "W2", // Alice must use W2 because Carol uses W1.
			}
			if !reflect.DeepEqual(stations, want) {
				t.Fatalf("stations = %v, want %v", stations, want)
			}
			if got := report.Handover("H1").FeasibleWindows; !reflect.DeepEqual(got, []shiftauth.Interval{closedInterval(0, 10)}) {
				t.Fatalf("H1 windows = %+v", got)
			}
			if got := report.Handover("H2").FeasibleWindows; !reflect.DeepEqual(got, []shiftauth.Interval{closedInterval(20, 30)}) {
				t.Fatalf("H2 windows = %+v", got)
			}
			if len(report.CertainRoleAssignments) != 4 {
				t.Fatalf("certain roles = %+v, want all four forced", report.CertainRoleAssignments)
			}
		})
	}
}

func rotationInput() *shiftauth.Input {
	return &shiftauth.Input{
		Arrivals: []shiftauth.ArrivalSlip{
			{ID: "arrival-alice", PersonID: "alice", Interval: closedInterval(0, 100)},
			{ID: "arrival-bob", PersonID: "bob", Interval: closedInterval(0, 100)},
		},
		Receipts: []shiftauth.CheckInReceipt{
			{ID: "receipt-alice-W1", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(0, 100)},
			{ID: "receipt-alice-W2", PersonID: "alice", WorkstationID: "W2", Interval: closedInterval(0, 100)},
			{ID: "receipt-bob-W1", PersonID: "bob", WorkstationID: "W1", Interval: closedInterval(0, 100)},
			{ID: "receipt-bob-W2", PersonID: "bob", WorkstationID: "W2", Interval: closedInterval(0, 100)},
		},
		Handovers: []shiftauth.HandoverRecord{
			{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: closedInterval(10, 90)},
			{ID: "H2", GiverID: "bob", ReceiverID: "alice", Interval: closedInterval(20, 80)},
		},
	}
}

func TestMultipleRotationsReturnTwoDistinctArrangements(t *testing.T) {
	input := rotationInput()
	first := mustAnalyze(t, input)
	second := mustAnalyze(t, input)
	if !reflect.DeepEqual(first, second) {
		t.Fatal("Analyze is not deterministic for the same input")
	}

	if !first.Feasible {
		t.Fatalf("rotation input should be feasible: %v", first.Issues)
	}
	if first.ScheduleCount != 2 || first.InterpretationCount != 2 {
		t.Fatalf("counts schedules=%d interpretations=%d, want 2/2", first.ScheduleCount, first.InterpretationCount)
	}
	if !first.HasAlternativeRotations() || len(first.Alternatives) != 2 {
		t.Fatalf("alternatives = %d, HasAlternativeRotations=%v", len(first.Alternatives), first.HasAlternativeRotations())
	}
	if first.Alternatives[0].Signature == first.Alternatives[1].Signature {
		t.Fatal("returned alternatives have identical signatures")
	}

	wantRotationA := map[string]string{
		"H1/giver":    "W1",
		"H1/receiver": "W2",
		"H2/giver":    "W2",
		"H2/receiver": "W1",
	}
	wantRotationB := map[string]string{
		"H1/giver":    "W2",
		"H1/receiver": "W1",
		"H2/giver":    "W1",
		"H2/receiver": "W2",
	}
	gotMaps := []map[string]string{
		scheduleStationMap(first.Alternatives[0]),
		scheduleStationMap(first.Alternatives[1]),
	}
	matchesA := (reflect.DeepEqual(gotMaps[0], wantRotationA) && reflect.DeepEqual(gotMaps[1], wantRotationB)) ||
		(reflect.DeepEqual(gotMaps[0], wantRotationB) && reflect.DeepEqual(gotMaps[1], wantRotationA))
	if !matchesA {
		t.Fatalf("alternative station schedules = %v and %v; want the two opposite rotations", gotMaps[0], gotMaps[1])
	}
	for _, arrangement := range first.Alternatives {
		assertLegalArrangement(t, input, arrangement)
	}

	if len(first.CertainRoleAssignments) != 0 || len(first.CertainPairs) != 0 {
		t.Fatalf("ambiguous rotations must leave no certain pair, got roles=%+v pairs=%+v",
			first.CertainRoleAssignments, first.CertainPairs)
	}
	if got := first.Handover("H1").FeasibleWindows; !reflect.DeepEqual(got, []shiftauth.Interval{closedInterval(10, 90)}) {
		t.Fatalf("H1 windows = %+v", got)
	}
	if got := first.Handover("H2").FeasibleWindows; !reflect.DeepEqual(got, []shiftauth.Interval{closedInterval(20, 80)}) {
		t.Fatalf("H2 windows = %+v", got)
	}

	data, err := json.Marshal(first)
	if err != nil {
		t.Fatalf("json.Marshal report: %v", err)
	}
	var decoded shiftauth.Report
	if err := json.Unmarshal(data, &decoded); err != nil {
		t.Fatalf("json.Unmarshal report: %v", err)
	}
	if decoded.ScheduleCount != 2 || len(decoded.Alternatives) != 2 {
		t.Fatalf("JSON round trip lost report state: %+v", decoded)
	}
}

func TestMultipleReceiptSegmentsGiveExactDisjointWindows(t *testing.T) {
	input := &shiftauth.Input{
		Arrivals: []shiftauth.ArrivalSlip{
			{ID: "arrival-alice", PersonID: "alice", Interval: closedInterval(0, 30)},
			{ID: "arrival-bob", PersonID: "bob", Interval: closedInterval(0, 30)},
		},
		Receipts: []shiftauth.CheckInReceipt{
			{ID: "receipt-alice-W1-segment-1", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(0, 10)},
			{ID: "receipt-alice-W1-segment-2", PersonID: "alice", WorkstationID: "W1", Interval: closedInterval(20, 30)},
			{ID: "receipt-bob-W2", PersonID: "bob", WorkstationID: "W2", Interval: closedInterval(0, 30)},
		},
		Handovers: []shiftauth.HandoverRecord{
			{ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: closedInterval(0, 30)},
		},
	}
	report := mustAnalyze(t, input)
	if !report.Feasible {
		t.Fatalf("two disjoint continuous segments should be feasible: %v", report.Issues)
	}
	if report.ScheduleCount != 1 || report.InterpretationCount != 2 {
		t.Fatalf("counts schedules=%d interpretations=%d, want 1/2", report.ScheduleCount, report.InterpretationCount)
	}
	wantWindows := []shiftauth.Interval{closedInterval(0, 10), closedInterval(20, 30)}
	if got := report.Handover("H1").FeasibleWindows; !reflect.DeepEqual(got, wantWindows) {
		t.Fatalf("feasible windows = %+v, want %+v", got, wantWindows)
	}
	wantCertain := []shiftauth.RoleAssignment{
		{HandoverID: "H1", Role: shiftauth.RoleGiver, PersonID: "alice", WorkstationID: "W1"},
		{HandoverID: "H1", Role: shiftauth.RoleReceiver, PersonID: "bob", WorkstationID: "W2"},
	}
	if !reflect.DeepEqual(report.Handover("H1").CertainAssignments, wantCertain) {
		t.Fatalf("certain assignments = %+v, want %+v", report.Handover("H1").CertainAssignments, wantCertain)
	}
	assertLegalArrangement(t, input, report.Arrangements[0])
	plan := findPlan(t, report.Arrangements[0], "H1")
	if plan.Giver.ReceiptID != "receipt-alice-W1-segment-1" {
		t.Fatalf("representative arrangement should use first input segment, got %q", plan.Giver.ReceiptID)
	}
}

func TestIntervalHelpers(t *testing.T) {
	a := closedInterval(0, 10)
	b := closedInterval(10, 20)
	intersection, ok := a.Intersect(b)
	if !ok || intersection != closedInterval(10, 10) {
		t.Fatalf("touch intersection = %+v ok=%v", intersection, ok)
	}
	merged := shiftauth.MergeIntervals([]shiftauth.Interval{closedInterval(20, 30), closedInterval(0, 10), closedInterval(10, 20)})
	wantMerged := []shiftauth.Interval{closedInterval(0, 30)}
	if !reflect.DeepEqual(merged, wantMerged) {
		t.Fatalf("merged = %+v, want %+v", merged, wantMerged)
	}
	if !a.Contains(ts(0)) || !a.Contains(ts(10)) || a.Contains(ts(11)) {
		t.Fatal("closed Contains boundary behavior incorrect")
	}
}
