package filterflow

import (
	"sync/atomic"
)

// Delivery is one matching message handed to a subscriber, together with the
// filter version that evaluated it. A batch can contain deliveries from more
// than one version when it spans a cutover.
type Delivery struct {
	Message Message
	Version Version
}

// Batch is the result of one Deliver call.
type Batch struct {
	// Deliveries are the matching messages, in position order.
	Deliveries []Delivery
	// Skipped lists positions that were evaluated and filtered out. They
	// advanced the durable read frontier but were never handed to the caller.
	Skipped []Position
	// ReadThrough is the highest position evaluated by this call, or
	// NoPosition when nothing was evaluated.
	ReadThrough Position
	// AtTail is true when the cursor has passed the last appended message.
	AtTail bool
}

// Session is a subscriber's view of one partition. It is bound to the
// generation and owner epoch that were current when it was opened; once either
// advances the session is fenced and every further Deliver or Ack fails.
type Session struct {
	d          *Dispatcher
	p          *partition
	id         uint64
	generation uint64
	epoch      uint64

	// The fields below are guarded by p.mu.
	cursor   Position // next position to evaluate
	readHigh Position // highest position this session evaluated
	ackHigh  Position // highest position this session acknowledged
	closed   bool
}

var sessionSeq uint64

// Subscribe opens a session at the durable boundary of a partition, so a fresh
// or reconnecting subscriber resumes exactly where durable progress stopped.
func (d *Dispatcher) Subscribe(id PartitionID) (*Session, error) {
	return d.SubscribeFrom(id, NoPosition)
}

// SubscribeFrom opens a session at from. NoPosition resumes at the durable
// boundary. It fails while the partition is migrating. The boundary is read and
// the session bound in one critical section so a concurrent cutover cannot slip
// between them.
func (d *Dispatcher) SubscribeFrom(id PartitionID, from Position) (*Session, error) {
	p, err := d.partition(id)
	if err != nil {
		return nil, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.migrating {
		return nil, ErrMigrating
	}
	if from == NoPosition {
		b, err := p.boundary()
		if err != nil {
			return nil, err
		}
		from = b + 1
	}
	return attachLocked(d, p, from), nil
}

// Reconnect resumes a subscriber that last observed the given generation. It is
// only admitted while that generation is still current and the partition is not
// migrating; the caller then resumes at the durable boundary, exactly like a
// fresh subscriber, rather than at any offset it claims for itself. This is the
// "only accept the current generation's confirmation" rule: a reconnecting
// subscriber cannot ack on behalf of a generation it no longer belongs to, and
// it cannot skip ahead of durable progress.
func (d *Dispatcher) Reconnect(id PartitionID, generation uint64) (*Session, error) {
	p, err := d.partition(id)
	if err != nil {
		return nil, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.migrating {
		return nil, ErrMigrating
	}
	if generation != p.generation {
		return nil, ErrStaleGeneration
	}
	b, err := p.boundary()
	if err != nil {
		return nil, err
	}
	return attachLocked(d, p, b+1), nil
}

// attachLocked creates and registers a session. Must be called with p.mu held.
func attachLocked(d *Dispatcher, p *partition, from Position) *Session {
	s := &Session{
		d:          d,
		p:          p,
		id:         atomic.AddUint64(&sessionSeq, 1),
		generation: p.generation,
		epoch:      p.epoch,
		cursor:     from,
		readHigh:   NoPosition,
		ackHigh:    NoPosition,
	}
	if s.cursor < 0 {
		s.cursor = 0
	}
	p.sessions[s] = struct{}{}
	return s
}

// Generation returns the generation this session was opened under.
func (s *Session) Generation() uint64 { return s.generation }

// Epoch returns the owner epoch this session was opened under.
func (s *Session) Epoch() uint64 { return s.epoch }

// ID returns the unique session identifier.
func (s *Session) ID() uint64 { return s.id }

// Close detaches the session. It is safe to call more than once.
func (s *Session) Close() error {
	s.p.mu.Lock()
	defer s.p.mu.Unlock()
	if s.closed {
		return ErrSessionClosed
	}
	s.closed = true
	delete(s.p.sessions, s)
	return nil
}

func (s *Session) fenceCheckLocked() error {
	if s.closed {
		return ErrSessionClosed
	}
	if s.p.generation != s.generation {
		return ErrStaleGeneration
	}
	if s.p.epoch != s.epoch {
		return ErrStaleEpoch
	}
	return nil
}

// Deliver evaluates up to max positions starting at the cursor, returning the
// matching ones and skipping the rest. A single batch can straddle a cutover,
// in which case deliveries carry different versions. The read frontier is made
// durable before the batch is returned, so skipped positions immediately count
// toward the acknowledgement boundary. max <= 0 uses the configured default.
//
// A session is never handed a position at or below the durable boundary, even
// if it was opened at an older offset: those positions are already settled under
// their original filters and replaying them cannot change the outcome. The
// cursor is clamped to boundary+1 before the batch is built.
func (s *Session) Deliver(max int) (Batch, error) {
	if max <= 0 {
		max = s.d.cfg.DefaultBatchSize
	}
	p := s.p
	p.mu.Lock()
	defer p.mu.Unlock()
	if err := s.fenceCheckLocked(); err != nil {
		return Batch{}, err
	}
	if max <= 0 {
		return Batch{}, ErrInvalidBatch
	}

	b, err := p.boundary()
	if err != nil {
		return Batch{}, err
	}
	if s.cursor <= b {
		s.cursor = b + 1
		if s.readHigh < b {
			s.readHigh = b
		}
	}

	var batch Batch
	batch.ReadThrough = NoPosition
	next := s.cursor
	evaluated := 0
	for next <= p.high && evaluated < max {
		pos := next
		next++
		evaluated++
		batch.ReadThrough = pos
		v := p.versionAt(pos)
		if p.matchesAt(pos) {
			batch.Deliveries = append(batch.Deliveries, Delivery{
				Message: p.msgs[pos],
				Version: v,
			})
		} else {
			batch.Skipped = append(batch.Skipped, pos)
		}
	}

	// Persist the read frontier covering every position we evaluated, skipped
	// or not, then commit local progress. Persisting before committing ensures
	// a failed store append does not advance the session.
	if batch.ReadThrough >= 0 {
		r := Receipt{
			Partition:  p.id,
			Kind:       ReceiptRead,
			Through:    batch.ReadThrough,
			Generation: s.generation,
			Epoch:      s.epoch,
			Session:    s.id,
		}
		if err := p.appendReceipt(r); err != nil {
			return Batch{}, err
		}
		s.readHigh = batch.ReadThrough
		s.cursor = next
	} else {
		s.cursor = next
	}
	batch.AtTail = s.cursor > p.high
	return batch, nil
}

// Ack durably acknowledges every position through through for this partition.
// The session must be current (generation and epoch unchanged) and must already
// have evaluated through. Re-acknowledging an older position is a no-op.
func (s *Session) Ack(through Position) error {
	p := s.p
	p.mu.Lock()
	defer p.mu.Unlock()
	if err := s.fenceCheckLocked(); err != nil {
		return err
	}
	if through < 0 {
		return ErrInvalidAck
	}
	if through > s.readHigh || through > p.high {
		return ErrAckBeyondDelivered
	}
	if through <= s.ackHigh {
		return nil
	}
	r := Receipt{
		Partition:  p.id,
		Kind:       ReceiptAck,
		Through:    through,
		Generation: s.generation,
		Epoch:      s.epoch,
		Session:    s.id,
	}
	if err := p.appendReceipt(r); err != nil {
		return err
	}
	s.ackHigh = through
	return nil
}

// Cursor returns the next position this session will evaluate.
func (s *Session) Cursor() Position {
	s.p.mu.Lock()
	defer s.p.mu.Unlock()
	return s.cursor
}

// ReadHigh returns the highest position this session has evaluated.
func (s *Session) ReadHigh() Position {
	s.p.mu.Lock()
	defer s.p.mu.Unlock()
	return s.readHigh
}

// Fenced reports whether a session has been detached or superseded by a newer
// generation or owner epoch. A fenced session refuses Deliver and Ack.
func (s *Session) Fenced() bool {
	s.p.mu.Lock()
	defer s.p.mu.Unlock()
	return s.fenceCheckLocked() != nil
}

// rewindLocked moves an attached session back to one past the durable boundary
// so the caller re-delivers its unconfirmed prefix. Every position it replays is
// evaluated with the version that applies at that position, so a message read
// but not acknowledged before a cutover is re-delivered under its original
// filter. Positions already confirmed never move. It is invoked when a cutover
// is installed and must be called with p.mu held.
func (s *Session) rewindLocked() {
	if s.closed {
		return
	}
	b, err := s.p.boundary()
	if err != nil {
		return
	}
	next := b + 1
	if next >= s.cursor {
		// The cursor is already at or before the boundary: nothing this session
		// evaluated remains unconfirmed, so there is nothing to replay.
		return
	}
	if next < 0 {
		next = 0
	}
	s.cursor = next
	if s.readHigh >= next {
		s.readHigh = next - 1
	}
	if s.ackHigh >= next {
		s.ackHigh = next - 1
	}
}

func (p *partition) appendReceipt(r Receipt) error {
	if p.store == nil {
		return nil
	}
	return p.store.Append(r)
}
