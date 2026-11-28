package msgrecv

import (
	"bytes"
	"sort"
	"sync"
)

// Generation identifies one connection incarnation. A reconnect starts a new
// generation; message IDs from different generations are unrelated even when
// numerically equal.
type Generation uint64

// MessageID identifies a message within a generation.
type MessageID uint64

// Key is the identity of a message: generation plus message ID.
type Key struct {
	Gen Generation
	ID  MessageID
}

// EventKind selects how an Event is interpreted by Receiver.Handle.
type EventKind uint8

const (
	EventInvalid EventKind = iota

	// EventTotal carries the separately authenticated total length of a
	// message, in bytes. It may arrive before, between, or after fragments.
	EventTotal

	// EventFragment carries one authenticated fragment. Offset is its start
	// within the message; Data is its payload.
	EventFragment

	// EventConfirm carries an authenticated confirmation covering the byte
	// range [Offset, Offset+Length). Confirmations may arrive out of order
	// and may refer to messages that are already gone.
	EventConfirm
)

// Event is one inbound item: a fragment, an authenticated total length, or a
// fragment confirmation.
type Event struct {
	Kind   EventKind
	Key    Key
	Offset int
	Length int    // used by EventConfirm; fragments use len(Data)
	Data   []byte // used by EventFragment
	Total  uint64 // used by EventTotal
	Seq    uint64 // monotonic confirmation sequence, used by EventConfirm
}

// OutcomeKind classifies the result of handling one Event.
type OutcomeKind uint8

const (
	// OutcomeIgnored means the event was well-formed but changed no message
	// state (duplicate, already-quarantined, stale confirmation, empty
	// fragment).
	OutcomeIgnored OutcomeKind = iota
	// OutcomeBuffered means fragment data was stored but the message is not
	// yet complete.
	OutcomeBuffered
	// OutcomeDelivered means the message became complete and was delivered.
	OutcomeDelivered
	// OutcomeQuarantined means the message was isolated because of a content
	// or protocol conflict. It will never be delivered in this generation.
	OutcomeQuarantined
	// OutcomeRejected means the event was invalid or could not be accepted
	// because of buffer quota. No data from it was stored.
	OutcomeRejected
	// OutcomeConfirmed means a confirmation sequence was recorded.
	OutcomeConfirmed
)

// Delivery is a complete, verified message.
type Delivery struct {
	Key  Key
	Data []byte
}

// Ack acknowledges one accepted fragment. Acks are produced in arrival order
// and may therefore refer to non-contiguous ranges; Seq is monotonic.
type Ack struct {
	Key    Key
	Offset int
	Length int
	Seq    uint64
}

// Outcome is the result of handling a single Event. Evicted lists messages
// that were dropped while making room for this event.
type Outcome struct {
	Kind     OutcomeKind
	Key      Key
	Reason   string
	Delivery *Delivery
	Ack      *Ack
	Evicted  []Key
}

// Stable reason strings returned in Outcome.Reason.
const (
	ReasonUnknownEvent       = "unknown-event"
	ReasonAlreadyDelivered   = "already-delivered"
	ReasonQuarantined        = "quarantined"
	ReasonDuplicateTotal     = "duplicate-total"
	ReasonConflictingTotal   = "conflicting-total"
	ReasonTotalTooLarge      = "total-too-large"
	ReasonTotalRecorded      = "total-recorded"
	ReasonEmptyFragment      = "empty-fragment"
	ReasonInvalidOffset      = "invalid-offset"
	ReasonFragmentOutOfRange = "fragment-out-of-range"
	ReasonContentConflict    = "content-conflict"
	ReasonDuplicateIdentical = "duplicate-identical"
	ReasonFragmentStored     = "fragment-stored"
	ReasonQuotaExceeded      = "quota-exceeded"
	ReasonEvicted            = "evicted"
	ReasonDuplicateConfirm   = "duplicate-confirm"
	ReasonConfirmRecorded    = "confirm-recorded"
	ReasonInvalidConfirm     = "invalid-confirm"
	ReasonConfirmOutOfRange  = "confirm-out-of-range"
)

// State is the externally visible state of a message key.
type State uint8

const (
	StateNone State = iota
	StateInFlight
	StateDelivered
	StateQuarantined
	StateEvicted
)

// MessageInfo is a snapshot of one key's state, mainly for diagnostics/tests.
type MessageInfo struct {
	State         State
	ReceivedBytes int
	Total         uint64
	TotalKnown    bool
	Reason        string
}

// Stats is a cumulative snapshot. All counters are monotonic except the
// gauges BufferedBytes and InFlight.
type Stats struct {
	BufferedBytes       int
	InFlight            int
	DeliveredMessages   int
	QuarantinedMessages int
	EvictedMessages     int
	Confirmations       int
}

// Limits configures resource bounds. Zero fields use the defaults below;
// negative values mean "no limit" (not recommended for untrusted input).
type Limits struct {
	// MaxMessageBytes caps the authenticated total length of one message.
	MaxMessageBytes int
	// MaxBufferedBytes caps the sum of stored fragment bytes across all
	// in-flight messages.
	MaxBufferedBytes int
	// MaxInFlight caps the number of in-flight messages (delivered,
	// quarantined, and evicted entries do not count).
	MaxInFlight int
	// MaxHistory caps the number of remembered delivered/quarantined/evicted
	// keys and confirmation sequences.
	MaxHistory int
}

const (
	DefaultMaxMessageBytes  = 1 << 20
	DefaultMaxBufferedBytes = 8 << 20
	DefaultMaxInFlight      = 1024
	DefaultMaxHistory       = 1 << 16
)

func (l Limits) withDefaults() Limits {
	if l.MaxMessageBytes == 0 {
		l.MaxMessageBytes = DefaultMaxMessageBytes
	}
	if l.MaxBufferedBytes == 0 {
		l.MaxBufferedBytes = DefaultMaxBufferedBytes
	}
	if l.MaxInFlight == 0 {
		l.MaxInFlight = DefaultMaxInFlight
	}
	if l.MaxHistory == 0 {
		l.MaxHistory = DefaultMaxHistory
	}
	return l
}

type histKind uint8

const (
	histDelivered histKind = iota + 1
	histQuarantined
	histEvicted
)

type historyEntry struct {
	kind       histKind
	totalKnown bool
	total      uint64
	reason     string
}

// confirmSet tracks authenticated range confirmations for one key. Ranges are
// kept merged; a confirmation is "new" only if it covers bytes not already
// confirmed. This makes out-of-order and overlapping confirmations idempotent
// without assuming contiguous arrival.
type confirmSet struct {
	ranges  []byteRange
	covered int
	maxSeq  uint64
}

type byteRange struct {
	off int
	len int
}

func newConfirmSet() *confirmSet { return &confirmSet{} }

// add records [off, off+length). It returns false if the range is already
// fully covered. maxCovered caps total confirmed bytes so an authenticated
// total that is still unknown cannot be used to grow unbounded memory.
func (c *confirmSet) add(off, length, maxCovered int) (bool, bool) {
	end := off + length
	if length <= 0 {
		return false, true
	}
	var pieces []byteRange
	cursor := off
	for _, rg := range c.ranges {
		rgEnd := rg.off + rg.len
		if rgEnd <= cursor || rg.off >= end {
			continue
		}
		if rg.off > cursor {
			pieces = append(pieces, byteRange{off: cursor, len: rg.off - cursor})
			cursor = rg.off
		}
		if rgEnd > cursor {
			cursor = rgEnd
		}
	}
	if cursor < end {
		pieces = append(pieces, byteRange{off: cursor, len: end - cursor})
	}
	if len(pieces) == 0 {
		return false, true
	}
	newBytes := 0
	for _, p := range pieces {
		newBytes += p.len
	}
	if maxCovered >= 0 && c.covered+newBytes > maxCovered {
		return false, false
	}
	c.ranges = append(c.ranges, pieces...)
	sort.Slice(c.ranges, func(i, j int) bool { return c.ranges[i].off < c.ranges[j].off })
	c.ranges = coalesceRanges(c.ranges)
	c.covered += newBytes
	return true, true
}

func (c *confirmSet) covers(off, length int) bool {
	if length <= 0 {
		return false
	}
	end := off + length
	for _, rg := range c.ranges {
		if rg.off <= off && rg.off+rg.len >= end {
			return true
		}
	}
	return false
}

func coalesceRanges(rs []byteRange) []byteRange {
	out := rs[:0]
	for _, rg := range rs {
		if n := len(out); n > 0 && out[n-1].off+out[n-1].len >= rg.off {
			if rg.off+rg.len > out[n-1].off+out[n-1].len {
				out[n-1].len = rg.off + rg.len - out[n-1].off
			}
			continue
		}
		out = append(out, rg)
	}
	return out
}

type segment struct {
	off  int
	data []byte
}

type message struct {
	key        Key
	totalKnown bool
	total      uint64
	segs       []segment
	bytes      int
}

// Receiver reassembles authenticated fragments. It is safe for concurrent use.
type Receiver struct {
	mu  sync.Mutex
	lim Limits

	inflight map[Key]*message
	order    []Key // in-flight keys, oldest first (eviction order)

	history      map[Key]historyEntry
	historyOrder []Key

	confirms     map[Key]*confirmSet
	confirmOrder []Key

	usedBytes int
	ackSeq    uint64
	stats     Stats
}

// NewReceiver creates an empty receiver. Zero-value Limits fields use package
// defaults.
func NewReceiver(limits Limits) *Receiver {
	return &Receiver{
		lim:      limits.withDefaults(),
		inflight: make(map[Key]*message),
		history:  make(map[Key]historyEntry),
		confirms: make(map[Key]*confirmSet),
	}
}

// Handle processes one inbound event and returns what happened. Deliveries are
// reported synchronously in Outcome.Delivery.
func (r *Receiver) Handle(ev Event) Outcome {
	r.mu.Lock()
	defer r.mu.Unlock()

	switch ev.Kind {
	case EventTotal:
		return r.handleTotal(ev)
	case EventFragment:
		return r.handleFragment(ev)
	case EventConfirm:
		return r.handleConfirm(ev)
	default:
		return Outcome{Kind: OutcomeIgnored, Key: ev.Key, Reason: ReasonUnknownEvent}
	}
}

// Inspect returns the current state of a key without changing it.
func (r *Receiver) Inspect(k Key) MessageInfo {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.inspectLocked(k)
}

func (r *Receiver) inspectLocked(k Key) MessageInfo {
	if m, ok := r.inflight[k]; ok {
		return MessageInfo{
			State:         StateInFlight,
			ReceivedBytes: m.bytes,
			Total:         m.total,
			TotalKnown:    m.totalKnown,
		}
	}
	if h, ok := r.history[k]; ok {
		info := MessageInfo{Total: h.total, TotalKnown: h.totalKnown, Reason: h.reason}
		switch h.kind {
		case histDelivered:
			info.State = StateDelivered
		case histQuarantined:
			info.State = StateQuarantined
		case histEvicted:
			info.State = StateEvicted
		}
		return info
	}
	return MessageInfo{State: StateNone}
}

// Stats returns a consistent snapshot of counters and gauges.
func (r *Receiver) Stats() Stats {
	r.mu.Lock()
	defer r.mu.Unlock()
	s := r.stats
	s.BufferedBytes = r.usedBytes
	s.InFlight = len(r.inflight)
	return s
}

// handleTotal records the authenticated total length. A zero total describes a
// valid empty message and is delivered immediately, without any fragment.
func (r *Receiver) handleTotal(ev Event) Outcome {
	k := ev.Key
	if h, ok := r.history[k]; ok {
		switch h.kind {
		case histDelivered:
			return ignored(k, ReasonAlreadyDelivered)
		case histQuarantined:
			return ignored(k, ReasonQuarantined)
		}
		// histEvicted: allowed; a fresh declaration supersedes the tombstone.
	}

	tooLarge := r.totalTooLarge(ev.Total)

	if m, ok := r.inflight[k]; ok {
		return r.applyTotal(m, ev.Total, tooLarge)
	}

	if tooLarge {
		r.quarantineDetached(k, false, 0, ReasonTotalTooLarge)
		return Outcome{Kind: OutcomeQuarantined, Key: k, Reason: ReasonTotalTooLarge}
	}

	r.takeTombstone(k)
	m := &message{key: k, totalKnown: true, total: ev.Total}
	if out, ok := r.maybeDeliver(m); ok {
		return out // zero-length message: complete with no fragments
	}
	var evicted []Key
	if !r.ensureSlot(&evicted) {
		return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonQuotaExceeded, Evicted: evicted}
	}
	r.addInflight(m)
	return Outcome{Kind: OutcomeBuffered, Key: k, Reason: ReasonTotalRecorded, Evicted: evicted}
}

func (r *Receiver) applyTotal(m *message, total uint64, tooLarge bool) Outcome {
	if m.totalKnown {
		if m.total == total {
			return ignored(m.key, ReasonDuplicateTotal)
		}
		return r.quarantine(m, ReasonConflictingTotal)
	}
	if tooLarge {
		return r.quarantine(m, ReasonTotalTooLarge)
	}
	m.totalKnown = true
	m.total = total
	if len(m.segs) > 0 {
		last := m.segs[len(m.segs)-1]
		if uint64(last.off)+uint64(len(last.data)) > m.total {
			return r.quarantine(m, ReasonFragmentOutOfRange)
		}
	}
	if out, ok := r.maybeDeliver(m); ok {
		return out
	}
	return Outcome{Kind: OutcomeBuffered, Key: m.key, Reason: ReasonTotalRecorded}
}

// handleFragment ingests one fragment. It plans the insertion first so content
// conflicts quarantine without touching quota, then reserves buffer room, then
// commits the bytes.
func (r *Receiver) handleFragment(ev Event) Outcome {
	k := ev.Key
	if h, ok := r.history[k]; ok {
		switch h.kind {
		case histDelivered:
			return ignored(k, ReasonAlreadyDelivered)
		case histQuarantined:
			return ignored(k, ReasonQuarantined)
		}
		// histEvicted: a fresh fragment may start a new reassembly.
	}
	if ev.Offset < 0 {
		return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonInvalidOffset}
	}
	if len(ev.Data) == 0 {
		return ignored(k, ReasonEmptyFragment)
	}
	if ev.Offset > maxIntValue()-len(ev.Data) {
		return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonFragmentOutOfRange}
	}
	end := ev.Offset + len(ev.Data)

	m, exists := r.inflight[k]
	if !exists {
		m = &message{key: k}
		if h, ok := r.history[k]; ok && h.kind == histEvicted && h.totalKnown {
			// Retain only the total; the dropped fragment bytes stay gone.
			m.totalKnown = true
			m.total = h.total
		}
		if m.totalKnown && uint64(end) > m.total {
			r.takeTombstone(k)
			r.quarantineDetached(k, true, m.total, ReasonFragmentOutOfRange)
			return Outcome{Kind: OutcomeQuarantined, Key: k, Reason: ReasonFragmentOutOfRange}
		}

		// A lone fragment spanning the whole message is delivered on arrival;
		// its bytes never need to occupy the reassembly buffer.
		if m.totalKnown && ev.Offset == 0 && uint64(len(ev.Data)) == m.total {
			r.takeTombstone(k)
			m.segs = []segment{{off: 0, data: cloneBytes(ev.Data)}}
			m.bytes = len(ev.Data)
			ack := &Ack{Key: k, Offset: ev.Offset, Length: len(ev.Data), Seq: r.nextAckSeq()}
			return r.finishDelivery(m, cloneBytes(ev.Data), ack, nil)
		}

		// Reject a fragment that can never fit before evicting anyone for it.
		added := len(ev.Data)
		if r.lim.MaxBufferedBytes >= 0 && added > r.lim.MaxBufferedBytes {
			return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonQuotaExceeded}
		}
		var evicted []Key
		if !r.ensureSlot(&evicted) || !r.ensureBytes(&evicted, added, k) {
			// Nothing was committed, so an eviction tombstone for k survives.
			return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonQuotaExceeded, Evicted: evicted}
		}
		r.takeTombstone(k)
		applyPieces(m, []segment{{off: ev.Offset, data: cloneBytes(ev.Data)}})
		r.addInflight(m)
		r.usedBytes += added
		ack := &Ack{Key: k, Offset: ev.Offset, Length: len(ev.Data), Seq: r.nextAckSeq()}
		return Outcome{
			Kind:    OutcomeBuffered,
			Key:     k,
			Reason:  ReasonFragmentStored,
			Ack:     ack,
			Evicted: evicted,
		}
	}

	conflict, pieces := planFragment(m.segs, ev.Offset, ev.Data)
	if conflict {
		return r.quarantine(m, ReasonContentConflict)
	}
	if m.totalKnown && uint64(end) > m.total {
		return r.quarantine(m, ReasonFragmentOutOfRange)
	}
	added := 0
	for _, p := range pieces {
		added += len(p.data)
	}
	// The message's own stored bytes plus this fragment may exceed the whole
	// quota; in that case no amount of evicting other messages helps, so
	// reject without sacrificing anyone.
	if added > 0 && r.lim.MaxBufferedBytes >= 0 && m.bytes+added > r.lim.MaxBufferedBytes {
		return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonQuotaExceeded}
	}
	var evicted []Key
	if added > 0 && !r.ensureBytes(&evicted, added, k) {
		return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonQuotaExceeded, Evicted: evicted}
	}
	applyPieces(m, pieces)
	r.usedBytes += added
	ack := &Ack{Key: k, Offset: ev.Offset, Length: len(ev.Data), Seq: r.nextAckSeq()}

	if out, ok := r.maybeDeliver(m); ok {
		out.Ack = ack
		out.Evicted = evicted
		return out
	}
	if added == 0 {
		return Outcome{
			Kind:    OutcomeIgnored,
			Key:     k,
			Reason:  ReasonDuplicateIdentical,
			Ack:     ack,
			Evicted: evicted,
		}
	}
	return Outcome{
		Kind:    OutcomeBuffered,
		Key:     k,
		Reason:  ReasonFragmentStored,
		Ack:     ack,
		Evicted: evicted,
	}
}

// handleConfirm records an authenticated range confirmation. Confirmations are
// a ledger only: they never create a message, allocate buffer, or complete a
// message. In particular a confirmation for an evicted key cannot restore the
// data that was dropped.
func (r *Receiver) handleConfirm(ev Event) Outcome {
	k := ev.Key
	if ev.Offset < 0 || ev.Length < 0 {
		return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonInvalidConfirm}
	}
	var known bool
	var total uint64
	if m, ok := r.inflight[k]; ok && m.totalKnown {
		known, total = true, m.total
	} else if h, ok := r.history[k]; ok && h.totalKnown {
		known, total = true, h.total
	}
	if known {
		end := uint64(ev.Offset) + uint64(ev.Length)
		if end < uint64(ev.Offset) || end > total {
			return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonConfirmOutOfRange}
		}
	}
	cs, ok := r.confirms[k]
	if !ok {
		cs = newConfirmSet()
		r.confirmOrder = append(r.confirmOrder, k)
		r.confirms[k] = cs
	}
	// Sequence numbers are informational only: confirmations are explicitly
	// allowed to arrive out of order, so a newer seq does not invalidate an
	// older one. Idempotency comes from range coverage instead.
	if ev.Seq > cs.maxSeq {
		cs.maxSeq = ev.Seq
	}
	// When the authenticated total is unknown, bound the confirmed ledger by
	// the per-message cap so untrusted confirmations cannot grow memory.
	maxCovered := -1
	if known {
		maxCovered = int(total)
	} else if r.lim.MaxMessageBytes > 0 {
		maxCovered = r.lim.MaxMessageBytes
	}
	fresh, withinCap := cs.add(ev.Offset, ev.Length, maxCovered)
	if !withinCap {
		return Outcome{Kind: OutcomeRejected, Key: k, Reason: ReasonConfirmOutOfRange}
	}
	if !fresh {
		return ignored(k, ReasonDuplicateConfirm)
	}
	r.stats.Confirmations++
	r.trimConfirms()
	// Deliberately no message-state creation or buffer allocation here. A
	// confirmation for an evicted (or never-seen) key is only a ledger entry;
	// it can never restore dropped fragment data.
	return Outcome{Kind: OutcomeConfirmed, Key: k, Reason: ReasonConfirmRecorded}
}

func (r *Receiver) totalTooLarge(total uint64) bool {
	if r.lim.MaxMessageBytes > 0 && total > uint64(r.lim.MaxMessageBytes) {
		return true
	}
	return total > uint64(maxIntValue())
}

func (r *Receiver) maybeDeliver(m *message) (Outcome, bool) {
	data, ok := completeData(m)
	if !ok {
		return Outcome{}, false
	}
	return r.finishDelivery(m, data, nil, nil), true
}

// finishDelivery releases the message's buffer and records delivery. m may or
// may not currently be in the in-flight map.
func (r *Receiver) finishDelivery(m *message, data []byte, ack *Ack, evicted []Key) Outcome {
	r.release(m)
	r.stats.DeliveredMessages++
	r.recordHistory(m.key, historyEntry{
		kind:       histDelivered,
		totalKnown: true,
		total:      m.total,
	})
	return Outcome{
		Kind:     OutcomeDelivered,
		Key:      m.key,
		Delivery: &Delivery{Key: m.key, Data: data},
		Ack:      ack,
		Evicted:  evicted,
	}
}

func (r *Receiver) quarantine(m *message, reason string) Outcome {
	r.release(m)
	r.quarantineDetached(m.key, m.totalKnown, m.total, reason)
	return Outcome{Kind: OutcomeQuarantined, Key: m.key, Reason: reason}
}

// release removes m from the in-flight set and returns its reserved quota. It
// is a no-op for a message that was never admitted to the map, which is the
// case for the single-fragment fast path.
func (r *Receiver) release(m *message) {
	if _, ok := r.inflight[m.key]; !ok {
		return
	}
	delete(r.inflight, m.key)
	for i, k := range r.order {
		if k == m.key {
			r.order = append(r.order[:i], r.order[i+1:]...)
			break
		}
	}
	r.usedBytes -= m.bytes
}

func (r *Receiver) quarantineDetached(k Key, totalKnown bool, total uint64, reason string) {
	r.stats.QuarantinedMessages++
	r.recordHistory(k, historyEntry{
		kind:       histQuarantined,
		totalKnown: totalKnown,
		total:      total,
		reason:     reason,
	})
}

func (r *Receiver) evict(m *message, evicted *[]Key) {
	r.release(m)
	r.stats.EvictedMessages++
	r.recordHistory(m.key, historyEntry{
		kind:       histEvicted,
		totalKnown: m.totalKnown,
		total:      m.total,
		reason:     ReasonEvicted,
	})
	*evicted = append(*evicted, m.key)
}

func (r *Receiver) addInflight(m *message) {
	r.inflight[m.key] = m
	r.order = append(r.order, m.key)
}

// ensureSlot guarantees room for one more in-flight message, evicting the
// oldest unconfirmed messages if necessary.
func (r *Receiver) ensureSlot(evicted *[]Key) bool {
	if r.lim.MaxInFlight <= 0 {
		return true
	}
	for len(r.inflight)+1 > r.lim.MaxInFlight {
		victim := r.oldestInflight(nil)
		if victim == nil {
			return false
		}
		r.evict(victim, evicted)
	}
	return true
}

// ensureBytes guarantees room for need additional bytes, excluding the
// message identified by exclude from eviction. It refuses immediately if the
// request can never fit at all.
func (r *Receiver) ensureBytes(evicted *[]Key, need int, exclude Key) bool {
	if r.lim.MaxBufferedBytes < 0 {
		return true
	}
	if need > r.lim.MaxBufferedBytes {
		return false
	}
	for r.usedBytes+need > r.lim.MaxBufferedBytes {
		victim := r.oldestInflight(&exclude)
		if victim == nil {
			return false
		}
		r.evict(victim, evicted)
	}
	return true
}

func (r *Receiver) oldestInflight(exclude *Key) *message {
	for _, k := range r.order {
		if exclude != nil && k == *exclude {
			continue
		}
		if m, ok := r.inflight[k]; ok {
			return m
		}
	}
	return nil
}

func (r *Receiver) recordHistory(k Key, e historyEntry) {
	if _, ok := r.history[k]; !ok {
		r.historyOrder = append(r.historyOrder, k)
	}
	r.history[k] = e
	if r.lim.MaxHistory < 0 {
		return
	}
	for len(r.history) > r.lim.MaxHistory {
		old := r.historyOrder[0]
		r.historyOrder = r.historyOrder[1:]
		delete(r.history, old)
	}
}

func (r *Receiver) takeTombstone(k Key) *historyEntry {
	h, ok := r.history[k]
	if !ok || h.kind != histEvicted {
		return nil
	}
	delete(r.history, k)
	for i, key := range r.historyOrder {
		if key == k {
			r.historyOrder = append(r.historyOrder[:i], r.historyOrder[i+1:]...)
			break
		}
	}
	return &h
}

func (r *Receiver) trimConfirms() {
	if r.lim.MaxHistory < 0 {
		return
	}
	for len(r.confirms) > r.lim.MaxHistory {
		old := r.confirmOrder[0]
		r.confirmOrder = r.confirmOrder[1:]
		delete(r.confirms, old)
	}
}

func (r *Receiver) nextAckSeq() uint64 {
	r.ackSeq++
	return r.ackSeq
}

func ignored(k Key, reason string) Outcome {
	return Outcome{Kind: OutcomeIgnored, Key: k, Reason: reason}
}

// planFragment verifies the overlapping bytes of data at off against segs and
// returns the uncovered sub-ranges to store. A conflict leaves every stored
// byte untouched. segs must be sorted and non-overlapping.
func planFragment(segs []segment, off int, data []byte) (conflict bool, pieces []segment) {
	end := off + len(data)
	for _, s := range segs {
		sEnd := s.off + len(s.data)
		lo, hi := maxInt(off, s.off), minInt(end, sEnd)
		if lo < hi && !bytes.Equal(s.data[lo-s.off:hi-s.off], data[lo-off:hi-off]) {
			return true, nil
		}
	}

	cursor := off
	for _, s := range segs {
		sEnd := s.off + len(s.data)
		lo, hi := maxInt(off, s.off), minInt(end, sEnd)
		if lo >= hi || hi <= cursor {
			continue
		}
		if lo > cursor {
			pieces = append(pieces, segment{off: cursor, data: cloneBytes(data[cursor-off : lo-off])})
			cursor = lo
		}
		if hi > cursor {
			cursor = hi
		}
	}
	if cursor < end {
		pieces = append(pieces, segment{off: cursor, data: cloneBytes(data[cursor-off:])})
	}
	return false, pieces
}

func applyPieces(m *message, pieces []segment) int {
	if len(pieces) == 0 {
		return 0
	}
	added := 0
	for _, p := range pieces {
		added += len(p.data)
	}
	m.segs = append(m.segs, pieces...)
	sort.Slice(m.segs, func(i, j int) bool { return m.segs[i].off < m.segs[j].off })
	m.segs = coalesce(m.segs)
	m.bytes += added
	return added
}

// coalesce merges adjacent segments, keeping the list sorted, non-overlapping,
// and maximally contiguous.
func coalesce(segs []segment) []segment {
	out := segs[:0]
	for _, s := range segs {
		if n := len(out); n > 0 && out[n-1].off+len(out[n-1].data) == s.off {
			prev := &out[n-1]
			if cap(prev.data) >= len(prev.data)+len(s.data) {
				prev.data = append(prev.data, s.data...)
			} else {
				merged := make([]byte, 0, len(prev.data)+len(s.data))
				merged = append(merged, prev.data...)
				merged = append(merged, s.data...)
				prev.data = merged
			}
			continue
		}
		out = append(out, s)
	}
	return out
}

// completeData returns a copy of the message bytes iff the stored range equals
// the authenticated total length exactly (byte count, not fragment count).
func completeData(m *message) ([]byte, bool) {
	if !m.totalKnown {
		return nil, false
	}
	if m.total == 0 && len(m.segs) == 0 {
		return []byte{}, true
	}
	if len(m.segs) != 1 {
		return nil, false
	}
	s := m.segs[0]
	if s.off == 0 && uint64(len(s.data)) == m.total {
		return cloneBytes(s.data), true
	}
	return nil, false
}

func cloneBytes(b []byte) []byte {
	if len(b) == 0 {
		return []byte{}
	}
	out := make([]byte, len(b))
	copy(out, b)
	return out
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func maxIntValue() int {
	return int(^uint(0) >> 1)
}
