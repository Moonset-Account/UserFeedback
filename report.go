package shiftauth

import "time"

// Pair is a determined person/workstation binding.
type Pair struct {
	PersonID      string `json:"personId"`
	WorkstationID string `json:"workstationId"`
}

// RoleAssignment is one person's workstation and supporting records for one
// side of a handover. In CertainRoleAssignments the record IDs may be empty
// when only the person/workstation binding is invariant.
type RoleAssignment struct {
	HandoverID    string `json:"handoverId"`
	Role          Role   `json:"role"`
	PersonID      string `json:"personId"`
	WorkstationID string `json:"workstationId"`
	ArrivalSlipID string `json:"arrivalSlipId,omitempty"`
	ReceiptID     string `json:"receiptId,omitempty"`
}

// HandoverPlan is one complete legal choice for a handover inside an
// Arrangement. Window is the closed interval during which every selected
// record supports the handover moment. RepresentativeTime is Window.Start and
// is therefore always a legal concrete moment for this plan.
type HandoverPlan struct {
	HandoverID         string         `json:"handoverId"`
	Window             Interval       `json:"window"`
	RepresentativeTime time.Time      `json:"representativeTime"`
	Giver              RoleAssignment `json:"giver"`
	Receiver           RoleAssignment `json:"receiver"`
}

// Arrangement is one globally feasible station rotation/schedule. Plans are
// ordered in input handover order. Signature identifies the person/workstation
// choices independently of which duplicate receipt or arrival voucher was
// selected.
type Arrangement struct {
	Signature string         `json:"signature"`
	Plans     []HandoverPlan `json:"plans"`
}

// HandoverReport contains the exact feasible time set and invariant role
// bindings for one handover.
type HandoverReport struct {
	HandoverID         string           `json:"handoverId"`
	FeasibleWindows    []Interval       `json:"feasibleWindows"`
	CertainAssignments []RoleAssignment `json:"certainAssignments"`
}

// Report is the result of Analyze.
type Report struct {
	Feasible bool `json:"feasible"`

	// People and Workstations are the sorted inventories found in the input.
	People       []string `json:"people"`
	Workstations []string `json:"workstations"`

	Handovers []HandoverReport `json:"handovers"`

	// CertainRoleAssignments contains role bindings that are identical in
	// every distinct station arrangement.
	CertainRoleAssignments []RoleAssignment `json:"certainRoleAssignments"`
	// CertainPairs is the sorted unique set of pairs from
	// CertainRoleAssignments.
	CertainPairs []Pair `json:"certainPairs"`

	// Arrangements contains one fully specified representative for every
	// distinct person/workstation schedule.
	Arrangements []Arrangement `json:"arrangements"`
	// Alternatives contains up to two arrangements with different signatures.
	// When at least two rotations exist, this has exactly two entries.
	Alternatives []Arrangement `json:"alternatives"`

	// InterpretationCount counts all supporting-record choices satisfying the
	// constraints, including duplicate record choices with the same stations.
	InterpretationCount int `json:"interpretationCount"`
	// ScheduleCount counts distinct person/workstation schedules.
	ScheduleCount int `json:"scheduleCount"`

	Issues []string `json:"issues,omitempty"`
}

// Handover returns the report for id, or nil if no such handover exists.
func (r *Report) Handover(id string) *HandoverReport {
	if r == nil {
		return nil
	}
	for i := range r.Handovers {
		if r.Handovers[i].HandoverID == id {
			return &r.Handovers[i]
		}
	}
	return nil
}

// HasAlternativeRotations reports whether at least two distinct station
// schedules were found.
func (r *Report) HasAlternativeRotations() bool {
	return r != nil && len(r.Alternatives) >= 2
}
