package minres

import "sync"

// QueryEvent is one observed query: who was asked, and the exact QNAME and
// QTYPE that left the resolver. Tests assert on these triples.
type QueryEvent struct {
	// Tick is the resolver clock value when the query was sent.
	Tick int64
	// ServerID is the zone server that received the query.
	ServerID string
	// QName is the exact name asked. During minimised traversal it contains
	// only the labels the receiving zone is entitled to see.
	QName Name
	// QType is the exact type asked: NS while descending, the caller's type
	// only at the final authoritative zone.
	QType RType
}

// Observer records every query in send order and supports concurrent use.
type Observer struct {
	mu     sync.Mutex
	events []QueryEvent
	clock  Clock
}

// NewObserver creates an observer that stamps events using clock.
func NewObserver(clock Clock) *Observer {
	return &Observer{clock: clock}
}

func (o *Observer) record(serverID string, qname Name, qtype RType) {
	o.mu.Lock()
	defer o.mu.Unlock()
	tick := int64(0)
	if o.clock != nil {
		tick = o.clock.Now()
	}
	o.events = append(o.events, QueryEvent{
		Tick:     tick,
		ServerID: serverID,
		QName:    qname,
		QType:    qtype,
	})
}

// Events returns a copy of every recorded query in send order.
func (o *Observer) Events() []QueryEvent {
	o.mu.Lock()
	defer o.mu.Unlock()
	out := make([]QueryEvent, len(o.events))
	copy(out, o.events)
	return out
}

// ForServer returns a copy of the events seen by one zone server only.
func (o *Observer) ForServer(serverID string) []QueryEvent {
	o.mu.Lock()
	defer o.mu.Unlock()
	var out []QueryEvent
	for _, e := range o.events {
		if e.ServerID == serverID {
			out = append(out, e)
		}
	}
	return out
}

// Count returns the total number of recorded queries.
func (o *Observer) Count() int {
	o.mu.Lock()
	defer o.mu.Unlock()
	return len(o.events)
}

// String renders events in tcpdump-like shorthand for failure messages.
func (o *Observer) String() string {
	events := o.Events()
	out := ""
	for i, e := range events {
		if i > 0 {
			out += "\n"
		}
		out += "tick " + itoa(int(e.Tick)) + " -> " + e.ServerID +
			"  " + e.QName.String() + " " + e.QType.String()
	}
	if out == "" {
		out = "<no queries>"
	}
	return out
}
