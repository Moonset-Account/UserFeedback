package shiftauth

import (
	"errors"
	"fmt"
	"strings"
)

// Role identifies one side of a directed handover.
type Role string

const (
	// RoleGiver is the person handing over equipment/responsibility.
	RoleGiver Role = "giver"
	// RoleReceiver is the person receiving it.
	RoleReceiver Role = "receiver"
)

// ArrivalSlip is a previously verified person arrival voucher. Its Interval is
// the permitted time range in which the voucher can support that person's
// presence.
type ArrivalSlip struct {
	ID       string   `json:"id"`
	PersonID string   `json:"personId"`
	Interval Interval `json:"interval"`
}

// CheckInReceipt is a previously verified workstation sign-in receipt. It
// binds one registered person to one workstation for one continuous segment.
type CheckInReceipt struct {
	ID            string   `json:"id"`
	PersonID      string   `json:"personId"`
	WorkstationID string   `json:"workstationId"`
	Interval      Interval `json:"interval"`
}

// HandoverRecord is a directed handover record. GiverID hands to ReceiverID.
// Its Interval is the permitted time range for the handover moment.
type HandoverRecord struct {
	ID         string   `json:"id"`
	GiverID    string   `json:"giverId"`
	ReceiverID string   `json:"receiverId"`
	Interval   Interval `json:"interval"`
}

// Input is the complete synthetic/local verification input. All time fields
// use time.Time; intervals are closed.
type Input struct {
	Arrivals  []ArrivalSlip    `json:"arrivals"`
	Receipts  []CheckInReceipt `json:"receipts"`
	Handovers []HandoverRecord `json:"handovers"`
}

// Validate checks structural validity. Feasibility is checked by Analyze.
func (in *Input) Validate() error {
	if in == nil {
		return errors.New("shiftauth: nil input")
	}

	var problems []string
	checkInterval := func(kind, id string, index int, interval Interval) {
		if !interval.Valid() {
			label := id
			if strings.TrimSpace(label) == "" {
				label = fmt.Sprintf("%s-%d", kind, index+1)
			}
			problems = append(problems, fmt.Sprintf("%s %q has an invalid interval (start=%v end=%v)", kind, label, interval.Start, interval.End))
		}
	}
	checkPerson := func(kind, id, person string, index int) {
		if strings.TrimSpace(person) == "" {
			label := id
			if strings.TrimSpace(label) == "" {
				label = fmt.Sprintf("%s-%d", kind, index+1)
			}
			problems = append(problems, fmt.Sprintf("%s %q has an empty personId", kind, label))
		}
	}

	for i, a := range in.Arrivals {
		checkPerson("arrival slip", a.ID, a.PersonID, i)
		checkInterval("arrival slip", a.ID, i, a.Interval)
	}
	for i, r := range in.Receipts {
		checkPerson("check-in receipt", r.ID, r.PersonID, i)
		if strings.TrimSpace(r.WorkstationID) == "" {
			label := r.ID
			if strings.TrimSpace(label) == "" {
				label = fmt.Sprintf("receipt-%d", i+1)
			}
			problems = append(problems, fmt.Sprintf("check-in receipt %q has an empty workstationId", label))
		}
		checkInterval("check-in receipt", r.ID, i, r.Interval)
	}
	for i, h := range in.Handovers {
		label := h.ID
		if strings.TrimSpace(label) == "" {
			label = fmt.Sprintf("handover-%d", i+1)
		}
		if strings.TrimSpace(h.GiverID) == "" {
			problems = append(problems, fmt.Sprintf("handover %q has an empty giverId", label))
		}
		if strings.TrimSpace(h.ReceiverID) == "" {
			problems = append(problems, fmt.Sprintf("handover %q has an empty receiverId", label))
		}
		if strings.TrimSpace(h.GiverID) != "" && strings.TrimSpace(h.ReceiverID) != "" && h.GiverID == h.ReceiverID {
			problems = append(problems, fmt.Sprintf("handover %q has the same person as giver and receiver", label))
		}
		checkInterval("handover", h.ID, i, h.Interval)
	}

	if len(problems) > 0 {
		return errors.New(strings.Join(problems, "; "))
	}
	return nil
}

func recordLabel(explicit string, kind string, index int) string {
	if strings.TrimSpace(explicit) != "" {
		return explicit
	}
	return fmt.Sprintf("%s-%d", kind, index+1)
}

func handoverLabel(h HandoverRecord, index int) string {
	return recordLabel(h.ID, "handover", index)
}
