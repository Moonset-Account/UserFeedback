package delayq

import (
	"errors"
	"fmt"
	"sort"
)

// Anomaly kinds reported by Replay. They are defensive checks over an event
// stream: the queue itself never produces such sequences, but a stream
// recovered mid-way may.
const (
	AnomalyDuplicateSeq      = "duplicate_seq"
	AnomalyOutOfOrderSeq     = "out_of_order_seq"
	AnomalyOrphanEvent       = "orphan_event"
	AnomalyDuplicateEnqueue  = "duplicate_enqueue"
	AnomalyUnknownAttempt    = "unknown_attempt"
	AnomalyDuplicateDispatch = "duplicate_dispatch"
	AnomalyInvalidTransition = "invalid_transition"
	AnomalyFenceMismatch     = "fence_mismatch"
)

// ReplayAnomaly describes one structural problem found in an event stream.
type ReplayAnomaly struct {
	Seq    int64
	Kind   string
	Tenant TenantID
	Key    IdemKey
	Detail string
}

func (a ReplayAnomaly) Error() string {
	return fmt.Sprintf("delayq replay: %s at seq=%d tenant=%s key=%s: %s",
		a.Kind, a.Seq, a.Tenant, a.Key, a.Detail)
}

// RecoveredMessage is the reconstructed final state of one message.
type RecoveredMessage struct {
	Tenant        TenantID
	Key           IdemKey
	State         State
	Attempt       int
	AttemptID     AttemptID
	DispatchCount map[AttemptID]int // dispatches observed per attempt identity
	EventCount    int
	FirstSeenSeq  int64
	LastSeenSeq   int64
}

// ReplayResult is the output of reconstructing a queue from its event log.
type ReplayResult struct {
	Messages  []*RecoveredMessage
	Calendars map[TenantID]int // highest published version per tenant
	Anomalies []ReplayAnomaly
}

type replayState struct {
	tenant      TenantID
	key         IdemKey
	state       State
	attemptHigh int       // highest derived attempt number (1 at enqueue)
	outstanding AttemptID // attempt currently considered leased
	outFence    int64
	dispatchCnt map[AttemptID]int
	eventCount  int
	firstSeq    int64
	lastSeq     int64
}

// Replay reconstructs queue state from an append-only event stream and audits
// it for omissions and duplicates. The result is always returned; when at
// least one anomaly is found the joined error is returned alongside it so
// callers can inspect both the partial reconstruction and the problems.
//
// Detected problems:
//   - duplicate/out-of-order sequence numbers;
//   - orphan events (settlement/scheduling for an unknown or unregistered key);
//   - repeated enqueue of the same (tenant, key);
//   - attempts referenced before being derived (missing nack/reclaim =
//     omission in the event chain);
//   - the same attempt identity dispatched twice without being returned;
//   - lifecycle transitions out of order (ack/nack on a non-leased message);
//   - settlement carrying a fencing token different from the granted one.
func Replay(events []Event) (*ReplayResult, error) {
	res := &ReplayResult{
		Calendars: make(map[TenantID]int),
	}
	states := make(map[TenantID]map[IdemKey]*replayState)
	seenSeq := make(map[int64]struct{})
	var lastSeq int64
	var errs []error

	addAnomaly := func(e Event, kind, detail string) {
		a := ReplayAnomaly{Seq: e.Seq, Kind: kind, Tenant: e.Tenant, Key: e.Key, Detail: detail}
		res.Anomalies = append(res.Anomalies, a)
		errs = append(errs, a)
	}

	get := func(tenant TenantID, key IdemKey) *replayState {
		if bucket, ok := states[tenant]; ok {
			return bucket[key]
		}
		return nil
	}
	register := func(e Event) *replayState {
		if states[e.Tenant] == nil {
			states[e.Tenant] = make(map[IdemKey]*replayState)
		}
		s := &replayState{
			tenant: e.Tenant, key: e.Key, state: StateQueued,
			attemptHigh: 1, firstSeq: e.Seq, lastSeq: e.Seq,
			dispatchCnt: make(map[AttemptID]int),
		}
		states[e.Tenant][e.Key] = s
		return s
	}
	touch := func(s *replayState, e Event) {
		s.eventCount++
		s.lastSeq = e.Seq
	}

	for _, e := range events {
		if _, dup := seenSeq[e.Seq]; dup {
			addAnomaly(e, AnomalyDuplicateSeq, "sequence number appears more than once")
		} else if e.Seq <= lastSeq && len(seenSeq) > 0 {
			addAnomaly(e, AnomalyOutOfOrderSeq, "sequence number is not strictly increasing")
		}
		seenSeq[e.Seq] = struct{}{}
		lastSeq = e.Seq

		switch e.Type {
		case EvCalendarPublished:
			if e.CalendarV > res.Calendars[e.Tenant] {
				res.Calendars[e.Tenant] = e.CalendarV
			}
			continue

		case EvEnqueued:
			if s := get(e.Tenant, e.Key); s != nil {
				addAnomaly(e, AnomalyDuplicateEnqueue, "enqueue event for an already registered message")
				touch(s, e)
				continue
			}
			register(e)
			continue
		}

		s := get(e.Tenant, e.Key)
		if s == nil {
			addAnomaly(e, AnomalyOrphanEvent,
				fmt.Sprintf("%s event has no preceding enqueue", e.Type))
			continue
		}
		touch(s, e)

		// Any event referencing an attempt number beyond the derived range
		// means the derivation event (nack/preempt/reclaim chain) is missing.
		if e.Attempt > 0 && e.Attempt > s.attemptHigh {
			addAnomaly(e, AnomalyUnknownAttempt,
				fmt.Sprintf("attempt %d referenced while only %d attempt(s) have been derived",
					e.Attempt, s.attemptHigh))
		}

		switch e.Type {
		case EvScheduled, EvExpired:
			if s.state == StateLeased {
				addAnomaly(e, AnomalyInvalidTransition,
					fmt.Sprintf("%s while message is still leased to %s", e.Type, s.outstanding))
			}
			if e.Type == EvExpired {
				s.state = StateExpired
			}

		case EvDispatched:
			if s.state == StateLeased {
				addAnomaly(e, AnomalyDuplicateDispatch,
					fmt.Sprintf("attempt %s is already outstanding (fence %d)", s.outstanding, s.outFence))
			} else if s.state == StateAcked || s.state == StateExpired {
				addAnomaly(e, AnomalyInvalidTransition,
					fmt.Sprintf("dispatch after terminal state %s", s.state))
			}
			if e.Attempt > 0 && e.Attempt <= s.attemptHigh {
				id := e.AttemptID
				if id == "" {
					id = makeAttemptID(e.Tenant, e.Key, e.Attempt)
				}
				s.dispatchCnt[id]++
				s.outstanding = id
				s.outFence = e.Fence
				s.state = StateLeased
			}

		case EvAcked, EvNacked, EvPreempted, EvReclaimed:
			if s.state != StateLeased {
				addAnomaly(e, AnomalyInvalidTransition,
					fmt.Sprintf("settlement %s while state is %s", e.Type, s.state))
				continue
			}
			if e.AttemptID != "" && s.outstanding != "" && e.AttemptID != s.outstanding {
				addAnomaly(e, AnomalyInvalidTransition,
					fmt.Sprintf("settlement for %s but outstanding attempt is %s", e.AttemptID, s.outstanding))
			}
			if e.Fence != s.outFence {
				addAnomaly(e, AnomalyFenceMismatch,
					fmt.Sprintf("settlement fence %d != granted fence %d", e.Fence, s.outFence))
			}
			if e.Type == EvAcked {
				s.state = StateAcked
				s.outstanding = ""
				s.outFence = 0
			} else {
				// A returned lease derives the next attempt identity.
				s.attemptHigh = e.Attempt + 1
				s.state = StateQueued
				s.outstanding = ""
				s.outFence = 0
			}

		default:
			addAnomaly(e, AnomalyOrphanEvent, fmt.Sprintf("unknown event type %q", e.Type))
		}
	}

	tenants := make([]string, 0, len(states))
	for t := range states {
		tenants = append(tenants, string(t))
	}
	sort.Strings(tenants)
	for _, t := range tenants {
		keys := make([]string, 0, len(states[TenantID(t)]))
		for k := range states[TenantID(t)] {
			keys = append(keys, string(k))
		}
		sort.Strings(keys)
		for _, k := range keys {
			s := states[TenantID(t)][IdemKey(k)]
			res.Messages = append(res.Messages, &RecoveredMessage{
				Tenant:        s.tenant,
				Key:           s.key,
				State:         s.state,
				Attempt:       s.attemptHigh,
				AttemptID:     makeAttemptID(s.tenant, s.key, s.attemptHigh),
				DispatchCount: s.dispatchCnt,
				EventCount:    s.eventCount,
				FirstSeenSeq:  s.firstSeq,
				LastSeenSeq:   s.lastSeq,
			})
		}
	}
	return res, errors.Join(errs...)
}
