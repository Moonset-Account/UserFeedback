package predlock

import (
	"encoding/json"
	"fmt"
	"strings"
)

// EncodeEvents serializes a replay script to indented JSON.
func EncodeEvents(events []Event) ([]byte, error) {
	return json.MarshalIndent(events, "", "  ")
}

// DecodeEvents parses a JSON event script produced by EncodeEvents.
func DecodeEvents(data []byte) ([]Event, error) {
	var events []Event
	if err := json.Unmarshal(data, &events); err != nil {
		return nil, fmt.Errorf("decode event script: %w", err)
	}
	return events, nil
}

// FormatReport renders per-step results as a deterministic human-readable
// trace. It is intended for synthetic validation and README examples; the
// structured StepResult values remain the primary API.
func FormatReport(results []StepResult) string {
	var b strings.Builder
	for _, r := range results {
		fmt.Fprintf(&b, "step %-2d %-24s", r.Step, r.Event.Kind)
		switch r.Event.Kind {
		case EventBegin, EventCommit, EventAbort:
			fmt.Fprintf(&b, "txn=%s", r.Event.Txn)
		case EventSavepoint, EventRollbackToSavepoint, EventReleaseSavepoint:
			fmt.Fprintf(&b, "txn=%s sp=%q", r.Event.Txn, r.Event.Name)
		case EventWithdrawIntention:
			fmt.Fprintf(&b, "txn=%s request=%s", r.Event.Txn, r.Event.ID)
		case EventQuery:
			fmt.Fprintf(&b, "txn=%s query=%s pred=%s", r.Event.Txn, r.Event.ID, r.Event.Predicate.String())
		case EventInsert, EventDelete:
			fmt.Fprintf(&b, "txn=%s op=%s key=%d", r.Event.Txn, r.Event.ID, int64(r.Event.Key))
		case EventPhysicalDeleteKey:
			fmt.Fprintf(&b, "key=%d", int64(r.Event.Key))
		case EventSplitLeaf:
			fmt.Fprintf(&b, "page=%s at=%d -> %s", r.Event.Page, int64(r.Event.At), r.Event.NewPage)
		case EventMergeLeaf:
			fmt.Fprintf(&b, "pages=%s+%s -> %s", r.Event.PageA, r.Event.PageB, r.Event.NewPage)
		}
		b.WriteByte('\n')

		if len(r.Granted) > 0 {
			parts := make([]string, 0, len(r.Granted))
			for _, g := range r.Granted {
				switch g.Kind {
				case kindQuery:
					parts = append(parts, fmt.Sprintf("query %s(txn=%s)", g.QueryID, g.TxnID))
				case kindInsert, kindDelete:
					parts = append(parts, fmt.Sprintf("%s %s(txn=%s,key=%d)", g.Kind, g.RequestID, g.TxnID, int64(*g.Key)))
				default:
					parts = append(parts, g.RequestID)
				}
			}
			fmt.Fprintf(&b, "         granted : %s\n", strings.Join(parts, ", "))
		}
		if len(r.Proceeding) > 0 {
			fmt.Fprintf(&b, "         proceed : [%s]\n", strings.Join(r.Proceeding, ", "))
		}
		if len(r.Released) > 0 {
			fmt.Fprintf(&b, "         released: [%s]\n", strings.Join(r.Released, ", "))
		}
		if len(r.Withdrawn) > 0 {
			fmt.Fprintf(&b, "         withdrawn: [%s]\n", strings.Join(r.Withdrawn, ", "))
		}
		for _, w := range r.Waiting {
			qids := w.BlockingQueryIDs()
			others := make([]string, 0, len(w.Blockers)-len(qids))
			for _, bl := range w.Blockers {
				if bl.Kind != kindQuery {
					if bl.Key != nil {
						others = append(others, fmt.Sprintf("%s:%s@%d", bl.Kind, bl.RequestID, int64(*bl.Key)))
					} else {
						others = append(others, bl.Kind+":"+bl.RequestID)
					}
				}
			}
			key := "-"
			if w.Key != nil {
				key = fmt.Sprintf("%d", int64(*w.Key))
			}
			fmt.Fprintf(&b, "         waiting : txn=%s op=%s kind=%s key=%s blockedByQueries=[%s]",
				w.TxnID, w.RequestID, w.Kind, key, strings.Join(qids, ", "))
			if len(others) > 0 {
				fmt.Fprintf(&b, " blockedByWrites=[%s]", strings.Join(others, ", "))
			}
			b.WriteByte('\n')
		}
		if r.LayoutChange != nil {
			fmt.Fprintf(&b, "         layout  : %s affectedGaps=[%s] pages=%d gaps=%d version=%d\n",
				r.LayoutChange.Kind, strings.Join(r.LayoutChange.AffectedGaps, ", "),
				len(r.Layout.Pages), len(r.Layout.Gaps), r.Layout.Version)
		}
	}
	return b.String()
}
