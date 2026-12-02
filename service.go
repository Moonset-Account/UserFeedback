// Package semset implements a bounded counting-semaphore set with
// all-or-nothing multi-resource requests, per-session refund ledgers,
// and FIFO waiter scanning.
//
// # Model
//
// A Service owns a fixed set of counters. Each counter has an upper
// bound (capacity) and a current value in [0, capacity], where the value
// counts the units currently held (acquired). A session is an identity
// issued by OpenSession; revoke-marked operations that commit for a
// session are recorded in that session's ledger, and when the session
// disconnects the net ledger is refunded exactly once.
//
// A Request is an ordered list of Operations evaluated against one
// temporary snapshot of every counter, in list order. The same counter
// may appear many times. A request either commits all of its steps and
// ledger entries together, or changes nothing at all: clients can never
// observe an intermediate state of a request.
//
// When a request cannot complete, Submit returns an error immediately
// (Request.Wait == false) or the whole request is queued (Wait == true).
// After any change to counter values, queued requests are scanned in
// arrival order; the first request that can complete is committed and
// the scan restarts from the head, so a single change may admit several
// waiters one after another. Zero conditions take part in the same scan.
//
// Refunds on disconnect are clamped: a counter touched by a refund is
// held within [0, capacity] rather than allowed to cross either bound.
package semset

import (
	"context"
	"errors"
	"fmt"
	"math"
	"sync"
)

// Sentinel errors returned by Service operations. All errors produced by
// this package support errors.Is against these values.
var (
	ErrUnknownCounter = errors.New("semset: unknown counter")
	ErrBadOperation   = errors.New("semset: invalid operation")
	ErrInvalidConfig  = errors.New("semset: invalid configuration")
	ErrOverflow       = errors.New("semset: arithmetic overflow")
	ErrInsufficient   = errors.New("semset: request cannot complete within bounds")
	ErrNotZero        = errors.New("semset: counter is not zero")
	ErrClosed         = errors.New("semset: service closed")
	ErrUnknownSession = errors.New("semset: unknown or foreign session")
	ErrSessionClosed  = errors.New("semset: session closed")
)

// Op is one ordered step of a Request. Exactly one of two forms is valid:
//
//   - Delta != 0, Zero == false: add Delta units to Counter. A positive
//     Delta takes units (raises the value); a negative Delta returns
//     units (lowers the value). After the step the counter must remain in
//     [0, capacity]. Revoke marks the delta as session-owned: it is added
//     to the session ledger when the request commits and is refunded if
//     the session disconnects.
//
//   - Zero == true, Delta == 0, Revoke == false: require Counter to equal
//     exactly zero at this point of the request. Zero is a condition and
//     changes nothing.
type Op struct {
	Counter string
	Delta   int64
	Zero    bool
	Revoke  bool
}

// Add returns a revoke-marked op that adds n (n > 0) units to counter.
// Adding raises the held count (acquiring capacity).
func Add(counter string, n int64) Op {
	return Op{Counter: counter, Delta: n, Revoke: true}
}

// Sub returns a revoke-marked op that subtracts n (n > 0) units from
// counter. Subtracting lowers the held count (releasing capacity).
func Sub(counter string, n int64) Op {
	return Op{Counter: counter, Delta: -n, Revoke: true}
}

// AddPlain returns an op that adds n (n > 0) units to counter without
// recording anything in the session ledger.
func AddPlain(counter string, n int64) Op {
	return Op{Counter: counter, Delta: n}
}

// SubPlain returns an op that subtracts n (n > 0) units from counter
// without recording anything in the session ledger.
func SubPlain(counter string, n int64) Op {
	return Op{Counter: counter, Delta: -n}
}

// Zero returns an op requiring counter to equal zero at this point.
func Zero(counter string) Op {
	return Op{Counter: counter, Zero: true}
}

// Request is one all-or-nothing group of operations.
type Request struct {
	// Ops are executed in order against a temporary snapshot.
	Ops []Op
	// Wait selects the failure mode. False: return the failure to the
	// caller immediately. True: queue the whole request and block until
	// it commits, the session disconnects, ctx is done, or the service
	// closes.
	Wait bool
}

// Config describes the counters owned by a Service.
type Config struct {
	// Capacity maps every counter name to its upper bound. Bounds must
	// be >= 0. Names must be non-empty.
	Capacity map[string]int64
	// Initial optionally sets starting values, each within
	// [0, Capacity[name]]. Missing counters start at zero.
	Initial map[string]int64
}

// Session is an identity with a ledger of committed revoke-marked deltas.
// Obtain one from Service.OpenSession. A Session is not safe for use
// without going through its Service; concurrent requests from one
// session are fine because they serialize inside the Service.
type Session struct {
	svc     *Service
	id      uint64
	name    string
	closed  bool
	ledger  map[string]int64
	waiters []*waiter
}

// ID returns the unique session identifier.
func (sess *Session) ID() uint64 { return sess.id }

// Name returns the caller-supplied session name (possibly empty).
func (sess *Session) Name() string { return sess.name }

// Ledger returns a copy of the session's committed net revoke deltas.
func (sess *Session) Ledger() map[string]int64 {
	sess.svc.mu.Lock()
	defer sess.svc.mu.Unlock()
	out := make(map[string]int64, len(sess.ledger))
	for name, d := range sess.ledger {
		out[name] = d
	}
	return out
}

type waiter struct {
	ops      []Op
	sess     *Session
	result   chan error
	resolved bool
}

// Service coordinates a bounded counting-semaphore set.
type Service struct {
	mu       sync.Mutex
	caps     map[string]int64
	values   map[string]int64
	waiters  []*waiter // global FIFO in arrival order
	sessions map[uint64]*Session
	nextID   uint64
	closed   bool
}

// New validates cfg and constructs the Service.
func New(cfg Config) (*Service, error) {
	if cfg.Capacity == nil {
		return nil, fmt.Errorf("%w: capacity map is required", ErrInvalidConfig)
	}
	caps := make(map[string]int64, len(cfg.Capacity))
	for name, limit := range cfg.Capacity {
		if name == "" {
			return nil, fmt.Errorf("%w: empty counter name", ErrInvalidConfig)
		}
		if limit < 0 {
			return nil, fmt.Errorf("%w: counter %q has negative capacity %d", ErrInvalidConfig, name, limit)
		}
		caps[name] = limit
	}
	values := make(map[string]int64, len(caps))
	for name := range caps {
		values[name] = 0
	}
	for name, v := range cfg.Initial {
		limit, ok := caps[name]
		if !ok {
			return nil, fmt.Errorf("%w: initial value for unknown counter %q", ErrInvalidConfig, name)
		}
		if v < 0 || v > limit {
			return nil, fmt.Errorf("%w: counter %q initial value %d outside [0,%d]", ErrInvalidConfig, name, v, limit)
		}
		values[name] = v
	}
	return &Service{
		caps:     caps,
		values:   values,
		sessions: make(map[uint64]*Session),
	}, nil
}

// OpenSession registers a new session identity.
func (s *Service) OpenSession(name string) (*Session, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil, ErrClosed
	}
	s.nextID++
	sess := &Session{
		svc:    s,
		id:     s.nextID,
		name:   name,
		ledger: make(map[string]int64),
	}
	s.sessions[sess.id] = sess
	return sess, nil
}

// Submit executes req for sess.
func (s *Service) Submit(sess *Session, req Request) error {
	return s.SubmitContext(context.Background(), sess, req)
}

// SubmitContext is Submit with a cancellation context. A queued request
// that is cancelled before it commits is withdrawn and never observes any
// change. nil ctx is treated as context.Background().
func (s *Service) SubmitContext(ctx context.Context, sess *Session, req Request) error {
	if ctx == nil {
		ctx = context.Background()
	}
	if sess == nil {
		return ErrUnknownSession
	}
	if err := validateOps(req.Ops, s.capsForCheck()); err != nil {
		return err
	}

	s.mu.Lock()
	if s.closed {
		s.mu.Unlock()
		return ErrClosed
	}
	if sess.svc != s {
		s.mu.Unlock()
		return ErrUnknownSession
	}
	if sess.closed {
		s.mu.Unlock()
		return ErrSessionClosed
	}
	if !s.knownLocked(sess) {
		s.mu.Unlock()
		return ErrUnknownSession
	}
	values, ledger, err := simulate(req.Ops, s.values, s.caps)
	if err == nil {
		s.applyLocked(sess, values, ledger)
		s.scanLocked()
		s.mu.Unlock()
		return nil
	}
	if !req.Wait {
		s.mu.Unlock()
		return err
	}
	w := &waiter{ops: cloneOps(req.Ops), sess: sess, result: make(chan error, 1)}
	s.waiters = append(s.waiters, w)
	sess.waiters = append(sess.waiters, w)
	s.mu.Unlock()

	select {
	case err := <-w.result:
		return err
	case <-ctx.Done():
		s.mu.Lock()
		if !w.resolved {
			w.resolved = true
			s.removeWaiterLocked(w)
			s.mu.Unlock()
			return ctx.Err()
		}
		s.mu.Unlock()
		// A resolution raced the cancellation; report the real outcome.
		return <-w.result
	}
}

// CloseSession disconnects sess. Queued requests of the session fail with
// ErrSessionClosed, and the session's ledger net is refunded exactly once,
// with resulting values clamped to [0, capacity] per counter. It is
// idempotent, and it never undoes requests that already committed.
func (s *Service) CloseSession(sess *Session) error {
	if sess == nil {
		return ErrUnknownSession
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if sess.svc != s {
		return ErrUnknownSession
	}
	if sess.closed {
		return nil
	}
	if !s.knownLocked(sess) {
		return ErrUnknownSession
	}
	sess.closed = true
	pending := sess.waiters
	sess.waiters = nil
	for _, w := range pending {
		if w.resolved {
			continue
		}
		w.resolved = true
		s.removeWaiterLocked(w)
		w.result <- ErrSessionClosed
	}
	changed := false
	for name, net := range sess.ledger {
		if net == 0 {
			continue
		}
		s.values[name] = clampSub(s.values[name], net, 0, s.caps[name])
		changed = true
	}
	sess.ledger = nil
	delete(s.sessions, sess.id)
	if changed {
		s.scanLocked()
	}
	return nil
}

// Value returns the current value of one counter.
func (s *Service) Value(name string) (int64, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	v, ok := s.values[name]
	if !ok {
		return 0, fmt.Errorf("%w: %q", ErrUnknownCounter, name)
	}
	return v, nil
}

// Snapshot returns an isolated copy of all current counter values.
func (s *Service) Snapshot() map[string]int64 {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := make(map[string]int64, len(s.values))
	for name, v := range s.values {
		out[name] = v
	}
	return out
}

// Pending returns the number of queued requests.
func (s *Service) Pending() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.waiters)
}

// Close shuts the service down: queued requests fail with ErrClosed and
// later operations return ErrClosed.
func (s *Service) Close() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil
	}
	s.closed = true
	for _, w := range s.waiters {
		if !w.resolved {
			w.resolved = true
			w.result <- ErrClosed
		}
	}
	for _, sess := range s.sessions {
		sess.closed = true
		sess.waiters = nil
	}
	s.waiters = nil
	return nil
}

func (s *Service) capsForCheck() map[string]int64 {
	// Immutable after New; safe to read without the lock.
	return s.caps
}

func (s *Service) knownLocked(sess *Session) bool {
	_, ok := s.sessions[sess.id]
	return ok
}

// applyLocked installs simulated values and records ledger deltas for sess.
func (s *Service) applyLocked(sess *Session, values, ledger map[string]int64) {
	for name, v := range values {
		s.values[name] = v
	}
	s.recordLedger(sess, ledger)
}

func (s *Service) recordLedger(sess *Session, ledger map[string]int64) {
	for name, d := range ledger {
		if d == 0 {
			continue
		}
		sess.ledger[name] = addSat(sess.ledger[name], d)
		if sess.ledger[name] == 0 {
			delete(sess.ledger, name)
		}
	}
}

// scanLocked walks the queue in arrival order. It commits the first
// satisfiable request and restarts from the head, so one value change can
// admit several waiters in turn. Unsatisfiable requests are skipped
// without blocking satisfiable ones behind them, and zero conditions are
// evaluated by the same scan.
func (s *Service) scanLocked() {
	for {
		admitted := false
		for i := 0; i < len(s.waiters); i++ {
			w := s.waiters[i]
			values, ledger, err := simulate(w.ops, s.values, s.caps)
			if err != nil {
				continue
			}
			s.applyLocked(w.sess, values, ledger)
			s.waiters = append(s.waiters[:i], s.waiters[i+1:]...)
			removeSessionWaiter(w)
			w.resolved = true
			w.result <- nil
			admitted = true
			break
		}
		if !admitted {
			return
		}
	}
}

// removeWaiterLocked drops w from both queues. The caller holds s.mu.
func (s *Service) removeWaiterLocked(w *waiter) {
	for i, other := range s.waiters {
		if other == w {
			s.waiters = append(s.waiters[:i], s.waiters[i+1:]...)
			break
		}
	}
	removeSessionWaiter(w)
}

func removeSessionWaiter(w *waiter) {
	if w.sess == nil || w.sess.waiters == nil {
		return
	}
	for i, other := range w.sess.waiters {
		if other == w {
			w.sess.waiters = append(w.sess.waiters[:i], w.sess.waiters[i+1:]...)
			return
		}
	}
}

// cloneOps copies a request's operation slice so a queued waiter is
// insulated from later mutation of the caller's slice.
func cloneOps(ops []Op) []Op {
	if len(ops) == 0 {
		return nil
	}
	out := make([]Op, len(ops))
	copy(out, ops)
	return out
}

// validateOps checks names and the structural validity of every op.
func validateOps(ops []Op, caps map[string]int64) error {
	for i, op := range ops {
		if op.Counter == "" {
			return fmt.Errorf("%w: op %d has empty counter", ErrBadOperation, i)
		}
		if _, ok := caps[op.Counter]; !ok {
			return fmt.Errorf("%w: %q", ErrUnknownCounter, op.Counter)
		}
		if op.Zero {
			if op.Delta != 0 || op.Revoke {
				return fmt.Errorf("%w: op %d: zero condition must have no delta and no revoke marker", ErrBadOperation, i)
			}
			continue
		}
		if op.Delta == 0 {
			return fmt.Errorf("%w: op %d: zero delta without zero condition", ErrBadOperation, i)
		}
		if op.Delta == math.MinInt64 {
			return fmt.Errorf("%w: op %d: delta magnitude is not representable", ErrBadOperation, i)
		}
	}
	return nil
}

// simulate executes ops in order on a temporary copy. It returns the
// resulting values and the net revoke-marked delta per counter, or the
// first error that makes the request unable to complete. The input maps
// are never modified.
func simulate(ops []Op, values, caps map[string]int64) (map[string]int64, map[string]int64, error) {
	tmp := make(map[string]int64, len(values))
	for name, v := range values {
		tmp[name] = v
	}
	ledger := make(map[string]int64)
	for i, op := range ops {
		cur := tmp[op.Counter]
		if op.Zero {
			if cur != 0 {
				return nil, nil, fmt.Errorf("%w: op %d: counter %q=%d", ErrNotZero, i, op.Counter, cur)
			}
			continue
		}
		next, ok := addChecked(cur, op.Delta)
		if !ok {
			return nil, nil, fmt.Errorf("%w: op %d: counter %q=%d delta=%d", ErrOverflow, i, op.Counter, cur, op.Delta)
		}
		if next < 0 {
			return nil, nil, fmt.Errorf("%w: op %d: counter %q=%d cannot return %d units", ErrInsufficient, i, op.Counter, cur, -op.Delta)
		}
		if limit := caps[op.Counter]; next > limit {
			return nil, nil, fmt.Errorf("%w: op %d: counter %q=%d capacity=%d delta=%d", ErrInsufficient, i, op.Counter, cur, limit, op.Delta)
		}
		tmp[op.Counter] = next
		if op.Revoke {
			sum, ok := addChecked(ledger[op.Counter], op.Delta)
			if !ok {
				return nil, nil, fmt.Errorf("%w: op %d: ledger for %q", ErrOverflow, i, op.Counter)
			}
			ledger[op.Counter] = sum
		}
	}
	return tmp, ledger, nil
}

func addChecked(a, b int64) (int64, bool) {
	if b > 0 && a > math.MaxInt64-b {
		return 0, false
	}
	if b < 0 && a < math.MinInt64-b {
		return 0, false
	}
	return a + b, true
}

// addSat adds while saturating at the int64 range.
func addSat(a, b int64) int64 {
	sum, ok := addChecked(a, b)
	if ok {
		return sum
	}
	if b > 0 {
		return math.MaxInt64
	}
	return math.MinInt64
}

// clampSub returns clamp(v-d, lo, hi) without overflowing.
func clampSub(v, d, lo, hi int64) int64 {
	if d > 0 && v < math.MinInt64+d {
		return lo
	}
	if d < 0 && v > math.MaxInt64+d {
		return hi
	}
	return clamp(v-d, lo, hi)
}

func clamp(v, lo, hi int64) int64 {
	if v < lo {
		return lo
	}
	if v > hi {
		return hi
	}
	return v
}
