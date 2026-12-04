package bpred

import "fmt"

// EventKind identifies an input event in a replay trace.
type EventKind int

const (
	// EventFetch speculates a branch at Addr.
	EventFetch EventKind = iota
	// EventResolve delivers the true outcome Taken for branch Seq; it may
	// arrive in any order and may arrive after the branch was squashed.
	EventResolve
	// EventCommit retires branch Seq in program order.
	EventCommit
)

func (k EventKind) String() string {
	switch k {
	case EventFetch:
		return "fetch"
	case EventResolve:
		return "resolve"
	case EventCommit:
		return "commit"
	default:
		return fmt.Sprintf("event(%d)", int(k))
	}
}

// Event is one input to a replay.
type Event struct {
	Kind  EventKind
	Seq   int
	Addr  uint64
	Taken bool
}

// FetchEvent builds a fetch event.
func FetchEvent(addr uint64) Event { return Event{Kind: EventFetch, Addr: addr} }

// ResolveEvent builds a resolution event.
func ResolveEvent(seq int, taken bool) Event {
	return Event{Kind: EventResolve, Seq: seq, Taken: taken}
}

// CommitEvent builds a commit event.
func CommitEvent(seq int) Event { return Event{Kind: EventCommit, Seq: seq} }

// PredictionRecord is the per-fetch prediction basis emitted by Replay.
type PredictionRecord struct {
	Prediction
	// InWindow is true when the prediction remained on the architectural
	// path and eventually committed; squashed predictions are kept in the
	// log for diagnosis but are not counted as committed mispredictions.
}

// ReplayOutcome summarizes a replay.
type ReplayOutcome struct {
	Predictions            []PredictionRecord
	Receipts               []Receipt
	Commits                []CommitResult
	CommittedMispredictions int
	Stats                  Stats
}

// Replay feeds events to a fresh predictor and returns the full trace of
// predictions, receipt handling, and commit results. The committed
// misprediction count equals Stats.CommittedMispredictions and counts only
// branches that actually retired.
func Replay(cfg Config, events []Event) (*ReplayOutcome, error) {
	p, err := New(cfg)
	if err != nil {
		return nil, err
	}
	o := &ReplayOutcome{}
	for i, ev := range events {
		switch ev.Kind {
		case EventFetch:
			pred := p.Fetch(ev.Addr)
			o.Predictions = append(o.Predictions, PredictionRecord{Prediction: pred})
		case EventResolve:
			o.Receipts = append(o.Receipts, p.Resolve(ev.Seq, ev.Taken))
		case EventCommit:
			o.Commits = append(o.Commits, p.Commit(ev.Seq))
		default:
			return nil, fmt.Errorf("bpred: event %d has unknown kind %v", i, ev.Kind)
		}
	}
	o.Stats = p.Stats()
	o.CommittedMispredictions = o.Stats.CommittedMispredictions
	return o, nil
}
