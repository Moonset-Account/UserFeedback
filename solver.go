package shiftauth

import (
	"fmt"
	"sort"
	"strings"
)

// Analyze validates the input and exhaustively enumerates the small team's
// legal interpretations. It returns certain bindings, exact feasible time
// sets, and up to two distinct feasible station arrangements.
//
// The solver is intended for small teams as stated in the task. It enumerates
// supporting record choices; there is no external service or nondeterministic
// clock involved.
func Analyze(in *Input) (*Report, error) {
	if err := in.Validate(); err != nil {
		return nil, err
	}

	options := make([]handoverOption, 0, len(in.Handovers))
	for i, h := range in.Handovers {
		label := handoverLabel(h, i)
		ho := handoverOption{
			record:   h,
			label:    label,
			giver:    buildRoleChoices(in, h.Interval, h.GiverID),
			receiver: buildRoleChoices(in, h.Interval, h.ReceiverID),
		}
		ho.localPlanCount = countLocalPlans(in, ho)
		options = append(options, ho)
	}

	windowsByHandover := make(map[string][]Interval)
	scheduleRepresentatives := make(map[string]Arrangement)
	interpretationCount := 0

	var enumerate func(position int, plans []HandoverPlan)
	enumerate = func(position int, plans []HandoverPlan) {
		if position == len(options) {
			interpretationCount++
			arrangement := Arrangement{
				Signature: arrangementSignature(plans),
				Plans:     append([]HandoverPlan(nil), plans...),
			}
			for _, plan := range plans {
				windowsByHandover[plan.HandoverID] = append(windowsByHandover[plan.HandoverID], plan.Window)
			}
			if _, exists := scheduleRepresentatives[arrangement.Signature]; !exists {
				scheduleRepresentatives[arrangement.Signature] = arrangement
			}
			return
		}

		ho := options[position]
		for _, giverChoice := range ho.giver {
			for _, receiverChoice := range ho.receiver {
				plan, ok := makeHandoverPlan(in, ho, giverChoice, receiverChoice)
				if !ok || hasCrossHandoverConflict(plan, plans) {
					continue
				}

				next := make([]HandoverPlan, 0, len(plans)+1)
				next = append(next, plans...)
				next = append(next, plan)
				enumerate(position+1, next)
			}
		}
	}
	enumerate(0, nil)

	report := &Report{
		Feasible:            interpretationCount > 0,
		People:              collectPeople(in),
		Workstations:        collectWorkstations(in),
		Arrangements:        []Arrangement{},
		Alternatives:        []Arrangement{},
		InterpretationCount: interpretationCount,
		ScheduleCount:       len(scheduleRepresentatives),
	}

	signatures := make([]string, 0, len(scheduleRepresentatives))
	for signature := range scheduleRepresentatives {
		signatures = append(signatures, signature)
	}
	sort.Strings(signatures)
	for _, signature := range signatures {
		report.Arrangements = append(report.Arrangements, scheduleRepresentatives[signature])
	}
	if len(report.Arrangements) >= 2 {
		report.Alternatives = append([]Arrangement(nil), report.Arrangements[:2]...)
	} else if len(report.Arrangements) == 1 {
		report.Alternatives = []Arrangement{report.Arrangements[0]}
	}

	stationSets := make(map[roleKey]map[string]struct{})
	pairSet := make(map[Pair]struct{})
	for _, arrangement := range report.Arrangements {
		for _, plan := range arrangement.Plans {
			addStationChoice(stationSets, plan.HandoverID, RoleGiver, plan.Giver)
			addStationChoice(stationSets, plan.HandoverID, RoleReceiver, plan.Receiver)
		}
	}

	for _, ho := range options {
		handoverReport := HandoverReport{
			HandoverID:      ho.label,
			FeasibleWindows: MergeIntervals(windowsByHandover[ho.label]),
		}

		for _, role := range []Role{RoleGiver, RoleReceiver} {
			personID := ho.record.GiverID
			if role == RoleReceiver {
				personID = ho.record.ReceiverID
			}
			key := roleKey{handoverID: ho.label, role: role}
			stations := stationSets[key]
			if len(stations) != 1 {
				continue
			}
			var workstationID string
			for station := range stations {
				workstationID = station
			}
			assignment := RoleAssignment{
				HandoverID:    ho.label,
				Role:          role,
				PersonID:      personID,
				WorkstationID: workstationID,
			}
			handoverReport.CertainAssignments = append(handoverReport.CertainAssignments, assignment)
			report.CertainRoleAssignments = append(report.CertainRoleAssignments, assignment)
			pair := Pair{PersonID: personID, WorkstationID: workstationID}
			pairSet[pair] = struct{}{}
		}

		report.Handovers = append(report.Handovers, handoverReport)
	}

	for pair := range pairSet {
		report.CertainPairs = append(report.CertainPairs, pair)
	}
	sort.Slice(report.CertainPairs, func(i, j int) bool {
		if report.CertainPairs[i].PersonID != report.CertainPairs[j].PersonID {
			return report.CertainPairs[i].PersonID < report.CertainPairs[j].PersonID
		}
		return report.CertainPairs[i].WorkstationID < report.CertainPairs[j].WorkstationID
	})

	if !report.Feasible {
		report.Issues = buildInfeasibilityIssues(in, options)
	}

	return report, nil
}

// Verify is an alias for Analyze, provided for callers that prefer the
// checker-oriented name.
func Verify(in *Input) (*Report, error) {
	return Analyze(in)
}

type roleChoice struct {
	arrivalIndex int
	receiptIndex int
	window       Interval
}

type handoverOption struct {
	record         HandoverRecord
	label          string
	giver          []roleChoice
	receiver       []roleChoice
	localPlanCount int
}

type roleKey struct {
	handoverID string
	role       Role
}

func buildRoleChoices(in *Input, handoverInterval Interval, personID string) []roleChoice {
	choices := make([]roleChoice, 0)
	for arrivalIndex, arrival := range in.Arrivals {
		if arrival.PersonID != personID {
			continue
		}
		afterArrival, arrivalOK := handoverInterval.Intersect(arrival.Interval)
		if !arrivalOK {
			continue
		}
		for receiptIndex, receipt := range in.Receipts {
			if receipt.PersonID != personID {
				continue
			}
			window, ok := afterArrival.Intersect(receipt.Interval)
			if !ok {
				continue
			}
			choices = append(choices, roleChoice{
				arrivalIndex: arrivalIndex,
				receiptIndex: receiptIndex,
				window:       window,
			})
		}
	}
	return choices
}

func countLocalPlans(in *Input, option handoverOption) int {
	count := 0
	for _, giver := range option.giver {
		for _, receiver := range option.receiver {
			if _, ok := makeHandoverPlan(in, option, giver, receiver); ok {
				count++
			}
		}
	}
	return count
}

func makeHandoverPlan(in *Input, option handoverOption, giverChoice, receiverChoice roleChoice) (HandoverPlan, bool) {
	window, ok := giverChoice.window.Intersect(receiverChoice.window)
	if !ok {
		return HandoverPlan{}, false
	}

	giverReceipt := in.Receipts[giverChoice.receiptIndex]
	receiverReceipt := in.Receipts[receiverChoice.receiptIndex]
	if giverReceipt.WorkstationID == receiverReceipt.WorkstationID {
		return HandoverPlan{}, false
	}

	giverArrival := in.Arrivals[giverChoice.arrivalIndex]
	receiverArrival := in.Arrivals[receiverChoice.arrivalIndex]

	return HandoverPlan{
		HandoverID:         option.label,
		Window:             window,
		RepresentativeTime: window.Start,
		Giver: RoleAssignment{
			HandoverID:    option.label,
			Role:          RoleGiver,
			PersonID:      option.record.GiverID,
			WorkstationID: giverReceipt.WorkstationID,
			ArrivalSlipID: recordLabel(giverArrival.ID, "arrival", giverChoice.arrivalIndex),
			ReceiptID:     recordLabel(giverReceipt.ID, "receipt", giverChoice.receiptIndex),
		},
		Receiver: RoleAssignment{
			HandoverID:    option.label,
			Role:          RoleReceiver,
			PersonID:      option.record.ReceiverID,
			WorkstationID: receiverReceipt.WorkstationID,
			ArrivalSlipID: recordLabel(receiverArrival.ID, "arrival", receiverChoice.arrivalIndex),
			ReceiptID:     recordLabel(receiverReceipt.ID, "receipt", receiverChoice.receiptIndex),
		},
	}, true
}

// hasCrossHandoverConflict implements the rule that one person cannot use two
// workstations in handover windows which intersect. Station equality is enough
// when windows intersect; disjoint feasible windows permit a rotation.
func hasCrossHandoverConflict(plan HandoverPlan, previous []HandoverPlan) bool {
	newRoles := [2]RoleAssignment{plan.Giver, plan.Receiver}
	for _, oldPlan := range previous {
		if !plan.Window.Overlaps(oldPlan.Window) {
			continue
		}
		oldRoles := [2]RoleAssignment{oldPlan.Giver, oldPlan.Receiver}
		for _, newRole := range newRoles {
			for _, oldRole := range oldRoles {
				if newRole.PersonID == oldRole.PersonID && newRole.WorkstationID != oldRole.WorkstationID {
					return true
				}
			}
		}
	}
	return false
}

func arrangementSignature(plans []HandoverPlan) string {
	var builder strings.Builder
	for _, plan := range plans {
		fmt.Fprintf(&builder, "%s|g=%s:%s@%s|r=%s:%s@%s;\n",
			plan.HandoverID,
			plan.Giver.Role, plan.Giver.PersonID, plan.Giver.WorkstationID,
			plan.Receiver.Role, plan.Receiver.PersonID, plan.Receiver.WorkstationID,
		)
	}
	return builder.String()
}

func addStationChoice(sets map[roleKey]map[string]struct{}, handoverID string, role Role, assignment RoleAssignment) {
	key := roleKey{handoverID: handoverID, role: role}
	stations, ok := sets[key]
	if !ok {
		stations = make(map[string]struct{})
		sets[key] = stations
	}
	stations[assignment.WorkstationID] = struct{}{}
}

func collectPeople(in *Input) []string {
	seen := make(map[string]struct{})
	for _, arrival := range in.Arrivals {
		seen[arrival.PersonID] = struct{}{}
	}
	for _, receipt := range in.Receipts {
		seen[receipt.PersonID] = struct{}{}
	}
	for _, h := range in.Handovers {
		seen[h.GiverID] = struct{}{}
		seen[h.ReceiverID] = struct{}{}
	}
	return sortedKeys(seen)
}

func collectWorkstations(in *Input) []string {
	seen := make(map[string]struct{})
	for _, receipt := range in.Receipts {
		seen[receipt.WorkstationID] = struct{}{}
	}
	return sortedKeys(seen)
}

func sortedKeys(seen map[string]struct{}) []string {
	result := make([]string, 0, len(seen))
	for key := range seen {
		result = append(result, key)
	}
	sort.Strings(result)
	return result
}

func buildInfeasibilityIssues(in *Input, options []handoverOption) []string {
	issues := make([]string, 0)
	for _, option := range options {
		h := option.record
		if len(option.giver) == 0 {
			issues = append(issues, roleSupportIssue(in, option.label, h.GiverID, RoleGiver))
		}
		if len(option.receiver) == 0 {
			issues = append(issues, roleSupportIssue(in, option.label, h.ReceiverID, RoleReceiver))
		}
		if len(option.giver) > 0 && len(option.receiver) > 0 && option.localPlanCount == 0 {
			issues = append(issues, fmt.Sprintf(
				"handover %s has role records, but no pair of supporting segments leaves a common time and uses two distinct workstations",
				option.label,
			))
		}
	}
	if len(issues) == 0 {
		issues = append(issues, "all handovers have locally compatible records, but overlapping-handover station constraints eliminate every complete arrangement")
	}
	return issues
}

func roleSupportIssue(in *Input, handoverID, personID string, role Role) string {
	hasArrival := false
	hasArrivalOverlap := false
	for _, arrival := range in.Arrivals {
		if arrival.PersonID != personID {
			continue
		}
		hasArrival = true
		if _, ok := arrival.Interval.Intersect(handoverIntervalFor(in, handoverID)); ok {
			hasArrivalOverlap = true
		}
	}

	hasReceipt := false
	for _, receipt := range in.Receipts {
		if receipt.PersonID == personID {
			hasReceipt = true
		}
	}

	switch {
	case !hasArrival:
		return fmt.Sprintf("handover %s %s %s has no arrival slip for %s", handoverID, role, personID, personID)
	case !hasReceipt:
		return fmt.Sprintf("handover %s %s %s has no workstation check-in receipt for %s", handoverID, role, personID, personID)
	case !hasArrivalOverlap:
		return fmt.Sprintf("handover %s %s %s's arrival interval does not intersect the handover interval", handoverID, role, personID)
	default:
		return fmt.Sprintf("handover %s %s %s has no time common to its handover interval, arrival slip, and matching check-in receipt segment", handoverID, role, personID)
	}
}

func handoverIntervalFor(in *Input, handoverID string) Interval {
	for _, h := range in.Handovers {
		if h.ID == handoverID {
			return h.Interval
		}
	}
	// Generated labels such as handover-1 are not record IDs; recover by index
	// from the suffix when necessary. Analyze's normal path uses explicit or
	// generated labels, and this diagnostic helper falls back safely.
	for i, h := range in.Handovers {
		if handoverLabel(h, i) == handoverID {
			return h.Interval
		}
	}
	return Interval{}
}
