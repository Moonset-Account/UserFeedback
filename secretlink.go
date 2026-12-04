// Package secretlink implements the receiving side of a confidential link
// that splits every fixed-length message into two XOR shares and sends the
// shares over two independent routes.
//
// A Receiver accepts share deliveries keyed by (stream, sequence, batch). A
// message is reconstructed only when both positions of the same batch have
// arrived, and it is published to subscribers only after the injected
// whole-message verifier accepts the reconstructed bytes.
//
// Per stream, messages are released to subscribers in sequence order: a
// later sequence that is verified early waits until every preceding sequence
// has been published or has received a trusted-side signed explicit skip.
//
// If two different byte strings arrive for the same (batch, position), the
// whole batch is sealed and waits for a replacement batch carrying a new
// batch code. Shares of the sealed batch are never paired with shares of a
// replacement batch because every assembly is keyed by batch identity.
//
// Identical bytes re-delivered at the same position are treated as
// retransmission and never cause a second publication. Exported snapshots can
// be reloaded after a power loss; sequences already confirmed (published) are
// remembered and are never published again.
package secretlink

import (
	"bytes"
	"errors"
	"fmt"
	"sync"
)

// Position identifies which of the two XOR shares a delivery carries.
//
// For a fixed-length message M and a per-message random mask R, route A
// carries R (PositionRouteA) and route B carries M XOR R
// (PositionRouteB). Reconstruction is M = A XOR B.
type Position uint8

const (
	// PositionRouteA is the first XOR share (the mask).
	PositionRouteA Position = 0
	// PositionRouteB is the second XOR share (message XOR mask).
	PositionRouteB Position = 1
)

// Delivery is one share arriving on one route.
type Delivery struct {
	// StreamID identifies the stream the message belongs to. Required.
	StreamID string
	// Seq is the per-stream sequence number.
	Seq uint64
	// BatchID identifies the delivery batch. A conflicted batch is replaced
	// by a new batch with a different BatchID; batches are never mixed.
	BatchID string
	// Position is PositionRouteA or PositionRouteB.
	Position Position
	// Data is the share byte string.
	Data []byte
	// Auth is the trusted-side authentication value for the whole message.
	// It is handed to the injected MessageVerifier together with the
	// XOR-reconstructed message.
	Auth []byte
}

// Message is a reconstructed, authenticated message released to subscribers.
type Message struct {
	StreamID string
	Seq      uint64
	BatchID  string
	Data     []byte
	Auth     []byte
}

// Subscriber receives published messages. The callback is invoked outside the
// Receiver lock so it may call back into the Receiver (for example Export).
// Messages released by a single state transition are delivered in sequence
// order.
type Subscriber func(Message)

// MessageVerifier authenticates the reconstructed whole message against the
// trusted-side authentication value. It must return true only when the
// message is authentic. Implementations are typically HMAC or a signature
// check; the package never assumes a particular scheme.
type MessageVerifier func(message, auth []byte) bool

// SkipVerifier checks a trusted-side signed explicit skip for
// (streamID, seq, proof). It must return true only for a valid signature.
type SkipVerifier func(streamID string, seq uint64, proof []byte) bool

// Status classifies the outcome of a Receive or Skip call.
type Status int

const (
	// StatusAccepted means the delivery was stored but the message is not
	// yet fully assembled or not yet released by the ordering gate.
	StatusAccepted Status = iota
	// StatusReady means both shares arrived and verification passed, but the
	// sequence is still waiting for preceding sequences.
	StatusReady
	// StatusPublished means one or more messages were released to subscribers
	// as a result of the call (see Receipt.Published).
	StatusPublished
	// StatusRetransmitted means identical bytes were already stored at the
	// same position; the delivery is a mere retransmission.
	StatusRetransmitted
	// StatusSealed means the target batch is sealed because conflicting bytes
	// were observed at one position, or the call touched an already sealed
	// batch.
	StatusSealed
	// StatusAlreadyConfirmed means the sequence was already published; the
	// delivery was ignored for publication purposes.
	StatusAlreadyConfirmed
	// StatusVerifyFailed means the injected verifier rejected the
	// reconstructed message.
	StatusVerifyFailed
	// StatusSkipped means the sequence already carries a valid signed skip.
	StatusSkipped
)

// Receipt reports what a Receive/Skip call did.
type Receipt struct {
	// Status is the classified outcome.
	Status Status
	// StreamID is the addressed stream.
	StreamID string
	// Seq is the addressed sequence.
	Seq uint64
	// BatchID is the addressed batch (empty for Skip calls).
	BatchID string
	// Position is the addressed share position (invalid for Skip calls).
	Position Position
	// Published lists the messages released to subscribers because of this
	// call, in per-stream sequence order. It is empty when nothing was
	// published.
	Published []Message
}

// Sentinel errors returned by the component. Callers should use errors.Is.
var (
	// ErrInvalidStream is returned when StreamID is empty.
	ErrInvalidStream = errors.New("secretlink: stream id is required")
	// ErrInvalidBatch is returned when BatchID is empty.
	ErrInvalidBatch = errors.New("secretlink: batch id is required")
	// ErrInvalidPosition is returned when Position is neither 0 nor 1.
	ErrInvalidPosition = errors.New("secretlink: share position must be PositionRouteA or PositionRouteB")
	// ErrEmptyShare is returned when a share carries no bytes.
	ErrEmptyShare = errors.New("secretlink: share data must not be empty")
	// ErrLengthMismatch is returned when a share length disagrees with the
	// configured fixed message size.
	ErrLengthMismatch = errors.New("secretlink: share length does not match configured message size")
	// ErrShareLengthMismatch is returned when the two shares of one batch have
	// different lengths and cannot be XORed.
	ErrShareLengthMismatch = errors.New("secretlink: the two XOR shares have different lengths")
	// ErrVerificationFailed is returned when the injected verifier rejects the
	// reconstructed message.
	ErrVerificationFailed = errors.New("secretlink: whole-message authentication failed")
	// ErrConflictSealed is returned (wrapped by *ConflictError) when different
	// bytes arrive at the same batch position and the batch is sealed.
	ErrConflictSealed = errors.New("secretlink: conflicting bytes at the same position; batch sealed")
	// ErrBatchSealed is returned when a delivery targets a sealed batch.
	ErrBatchSealed = errors.New("secretlink: batch is sealed and awaits a replacement batch")
	// ErrAlreadyConfirmed is returned when a delivery targets an already
	// published sequence.
	ErrAlreadyConfirmed = errors.New("secretlink: sequence already confirmed and published")
	// ErrNoVerifier is returned when no MessageVerifier was injected and a
	// pair becomes complete. The component fails closed instead of publishing
	// unverified content.
	ErrNoVerifier = errors.New("secretlink: no message verifier injected")
	// ErrNoSkipVerifier is returned when a Skip call is made without an
	// injected SkipVerifier.
	ErrNoSkipVerifier = errors.New("secretlink: no skip verifier injected")
	// ErrSkipRejected is returned when a signed skip proof fails verification.
	ErrSkipRejected = errors.New("secretlink: signed explicit skip was rejected")
	// ErrNilSnapshot is returned when loading a nil snapshot.
	ErrNilSnapshot = errors.New("secretlink: nil snapshot")
	// ErrSnapshotVersion is returned when a snapshot uses an unsupported
	// version.
	ErrSnapshotVersion = errors.New("secretlink: unsupported snapshot version")
)

// ConflictError details a same-position byte conflict that sealed a batch.
type ConflictError struct {
	StreamID string
	Seq      uint64
	BatchID  string
	Position Position
	Existing []byte
	Incoming []byte
}

// Error implements error.
func (e *ConflictError) Error() string {
	return fmt.Sprintf("secretlink: conflicting bytes at the same position; batch sealed: stream=%s seq=%d batch=%s position=%d",
		e.StreamID, e.Seq, e.BatchID, e.Position)
}

// Unwrap exposes ErrConflictSealed for errors.Is.
func (e *ConflictError) Unwrap() error { return ErrConflictSealed }

// config holds construction options.
type config struct {
	verifier     MessageVerifier
	skipVerifier SkipVerifier
	messageSize  int
	startSeq     uint64
}

// Option configures a Receiver at construction.
type Option func(*config)

// WithMessageVerifier injects the whole-message authentication function. It
// is required for publication: a Receiver without one fails closed.
func WithMessageVerifier(v MessageVerifier) Option {
	return func(c *config) { c.verifier = v }
}

// WithSkipVerifier injects the checker for trusted-side signed explicit skips.
func WithSkipVerifier(v SkipVerifier) Option {
	return func(c *config) { c.skipVerifier = v }
}

// WithMessageSize fixes the length of every message (and therefore every
// share). When set, deliveries whose byte length differs are rejected. When
// unset, the two shares of a batch are required to have equal lengths and the
// reconstructed length is inferred.
func WithMessageSize(n int) Option {
	return func(c *config) { c.messageSize = n }
}

// WithStartSeq sets the first expected sequence number of every stream
// (default 1). The ordering gate waits for all sequences from StartSeq up to
// the addressed sequence.
func WithStartSeq(seq uint64) Option {
	return func(c *config) { c.startSeq = seq }
}

// Receiver is the receiving component. Instances are safe for concurrent use.
type Receiver struct {
	mu      sync.Mutex
	cfg     config
	streams map[string]*streamState

	subMu   sync.Mutex
	subs    []subscription
	nextSub uint64
}

type subscription struct {
	id uint64
	fn Subscriber
}

// streamState is the per-stream ordering and assembly state.
type streamState struct {
	id        string
	nextSeq   uint64 // smallest sequence not yet contiguous-resolved
	confirmed map[uint64]*PublishedRecord
	skipped   map[uint64]*SkipRecord
	seqs      map[uint64]*seqState
}

// PublishedRecord is the durable confirmation of a published sequence.
type PublishedRecord struct {
	Seq     uint64
	BatchID string
	Data    []byte
	Auth    []byte
}

// SkipRecord records a verified signed explicit skip.
type SkipRecord struct {
	Seq   uint64
	Proof []byte
}

// seqState holds all batches seen for one (stream, seq) and the currently
// verified message waiting at the ordering gate.
type seqState struct {
	seq        uint64
	batches    map[string]*batchAssembly
	readyBatch string // batch whose verified message is waiting; "" if none
	ready      *Message
}

// batchAssembly holds the two share slots of one batch and its seal state.
type batchAssembly struct {
	batchID      string
	parts        [2]*sharePart
	auth         []byte // first non-empty whole-message auth seen for the batch
	sealed       bool
	sealPosition Position
	sealReason   string
	verified     bool // last reconstruction passed the verifier
	verifyFailed bool // last reconstruction was rejected by the verifier
	plaintext    []byte
}

type sharePart struct {
	data []byte
	auth []byte
}

// New creates a Receiver with the given options.
func New(opts ...Option) *Receiver {
	cfg := config{startSeq: 1}
	for _, opt := range opts {
		opt(&cfg)
	}
	if cfg.messageSize < 0 {
		cfg.messageSize = 0
	}
	return &Receiver{
		cfg:     cfg,
		streams: make(map[string]*streamState),
	}
}

// Subscribe registers a subscriber. The returned function unsubscribes and is
// safe to call multiple times.
func (r *Receiver) Subscribe(fn Subscriber) func() {
	r.subMu.Lock()
	id := r.nextSub
	r.nextSub++
	r.subs = append(r.subs, subscription{id: id, fn: fn})
	r.subMu.Unlock()

	var once sync.Once
	return func() {
		once.Do(func() {
			r.subMu.Lock()
			for i, s := range r.subs {
				if s.id == id {
					r.subs = append(r.subs[:i], r.subs[i+1:]...)
					break
				}
			}
			r.subMu.Unlock()
		})
	}
}

// emit delivers messages to all current subscribers in order. Callers must
// not hold r.mu.
func (r *Receiver) emit(msgs []Message) {
	if len(msgs) == 0 {
		return
	}
	r.subMu.Lock()
	subs := make([]Subscriber, len(r.subs))
	for i, s := range r.subs {
		subs[i] = s.fn
	}
	r.subMu.Unlock()
	for _, fn := range subs {
		for _, m := range msgs {
			fn(m)
		}
	}
}

// Receive ingests one share delivery, reassembles and verifies when both
// positions of the batch are present, and advances the per-stream ordering
// gate. It returns a Receipt describing the outcome and a non-nil error for
// exceptional outcomes (conflict seal, verification failure, etc.).
func (r *Receiver) Receive(d Delivery) (Receipt, error) {
	if err := validateDelivery(d, r.cfg.messageSize); err != nil {
		return Receipt{}, err
	}

	r.mu.Lock()
	receipt, emitted, err := r.receiveLocked(d)
	r.mu.Unlock()

	r.emit(emitted)
	return receipt, err
}

func validateDelivery(d Delivery, fixedSize int) error {
	if d.StreamID == "" {
		return ErrInvalidStream
	}
	if d.BatchID == "" {
		return ErrInvalidBatch
	}
	if d.Position != PositionRouteA && d.Position != PositionRouteB {
		return fmt.Errorf("%w: position=%d", ErrInvalidPosition, d.Position)
	}
	if len(d.Data) == 0 {
		return ErrEmptyShare
	}
	if fixedSize > 0 && len(d.Data) != fixedSize {
		return fmt.Errorf("%w: stream=%s seq=%d batch=%s want=%d got=%d",
			ErrLengthMismatch, d.StreamID, d.Seq, d.BatchID, fixedSize, len(d.Data))
	}
	return nil
}

func (r *Receiver) streamLocked(id string) *streamState {
	s := r.streams[id]
	if s == nil {
		s = &streamState{
			id:        id,
			nextSeq:   r.cfg.startSeq,
			confirmed: make(map[uint64]*PublishedRecord),
			skipped:   make(map[uint64]*SkipRecord),
			seqs:      make(map[uint64]*seqState),
		}
		r.streams[id] = s
	}
	return s
}

func (r *Receiver) receiveLocked(d Delivery) (Receipt, []Message, error) {
	base := Receipt{StreamID: d.StreamID, Seq: d.Seq, BatchID: d.BatchID, Position: d.Position}
	s := r.streamLocked(d.StreamID)

	// A confirmed sequence is terminal: never publish it again.
	if _, ok := s.confirmed[d.Seq]; ok {
		base.Status = StatusAlreadyConfirmed
		return base, nil, fmt.Errorf("%w: stream=%s seq=%d batch=%s",
			ErrAlreadyConfirmed, d.StreamID, d.Seq, d.BatchID)
	}

	// An explicitly skipped sequence is terminal for ordering; late shares are
	// not assembled or published.
	if _, ok := s.skipped[d.Seq]; ok {
		base.Status = StatusSkipped
		return base, nil, nil
	}

	seq := s.seqs[d.Seq]
	if seq == nil {
		seq = &seqState{seq: d.Seq, batches: make(map[string]*batchAssembly)}
		s.seqs[d.Seq] = seq
	}

	asm := seq.batches[d.BatchID]
	if asm == nil {
		asm = &batchAssembly{batchID: d.BatchID}
		seq.batches[d.BatchID] = asm
	}

	// A sealed batch is frozen; only a new BatchID can replace it.
	if asm.sealed {
		base.Status = StatusSealed
		return base, nil, fmt.Errorf("%w: stream=%s seq=%d batch=%s (sealed at position=%d: %s)",
			ErrBatchSealed, d.StreamID, d.Seq, d.BatchID, asm.sealPosition, asm.sealReason)
	}

	pos := int(d.Position)
	if part := asm.parts[pos]; part != nil {
		if bytes.Equal(part.data, d.Data) {
			// Same bytes at the same position: pure retransmission.
			base.Status = StatusRetransmitted
			return base, nil, nil
		}

		// Different bytes at the same position: seal this batch and withdraw
		// any verified-but-unpublished message derived from it.
		asm.sealed = true
		asm.sealPosition = d.Position
		asm.sealReason = fmt.Sprintf("conflicting bytes at position %d", d.Position)
		if seq.ready != nil && seq.readyBatch == d.BatchID {
			seq.ready = nil
			seq.readyBatch = ""
		}
		base.Status = StatusSealed
		conflict := &ConflictError{
			StreamID: d.StreamID,
			Seq:      d.Seq,
			BatchID:  d.BatchID,
			Position: d.Position,
			Existing: append([]byte(nil), part.data...),
			Incoming: append([]byte(nil), d.Data...),
		}
		return base, nil, conflict
	}

	// Fresh slot: store defensive copies so caller buffers cannot mutate state.
	asm.parts[pos] = &sharePart{data: cloneBytes(d.Data), auth: cloneBytes(d.Auth)}
	if len(asm.auth) == 0 && len(d.Auth) > 0 {
		asm.auth = cloneBytes(d.Auth)
	}

	base.Status = StatusAccepted

	// Completion requires both positions of THIS batch. No cross-batch pairing.
	if asm.parts[0] == nil || asm.parts[1] == nil {
		return base, nil, nil
	}

	a := asm.parts[PositionRouteA].data
	b := asm.parts[PositionRouteB].data
	if len(a) != len(b) {
		return base, nil, fmt.Errorf("%w: stream=%s seq=%d batch=%s lengths=%d/%d",
			ErrShareLengthMismatch, d.StreamID, d.Seq, d.BatchID, len(a), len(b))
	}
	if r.cfg.verifier == nil {
		return base, nil, fmt.Errorf("%w: stream=%s seq=%d batch=%s",
			ErrNoVerifier, d.StreamID, d.Seq, d.BatchID)
	}

	plain := xorBytes(a, b)
	// The whole-message tag is carried by each share input; the tag of the
	// delivery that completes the pair is the one presented to the verifier.
	// If that delivery carried no tag, fall back to the first tag seen.
	auth := d.Auth
	if len(auth) == 0 {
		auth = asm.auth
	}
	if !r.cfg.verifier(plain, auth) {
		asm.verified = false
		asm.verifyFailed = true
		base.Status = StatusVerifyFailed
		return base, nil, fmt.Errorf("%w: stream=%s seq=%d batch=%s",
			ErrVerificationFailed, d.StreamID, d.Seq, d.BatchID)
	}

	asm.verified = true
	asm.verifyFailed = false
	asm.plaintext = plain
	asm.auth = cloneBytes(auth)

	msg := Message{
		StreamID: d.StreamID,
		Seq:      d.Seq,
		BatchID:  d.BatchID,
		Data:     cloneBytes(plain),
		Auth:     cloneBytes(auth),
	}
	seq.ready = &msg
	seq.readyBatch = d.BatchID

	emitted := r.advanceLocked(s)
	if len(emitted) > 0 {
		base.Status = StatusPublished
		base.Published = emitted
	} else {
		base.Status = StatusReady
	}
	return base, emitted, nil
}

// SkipRequest is a trusted-side signed explicit skip for one sequence.
type SkipRequest struct {
	StreamID string
	Seq      uint64
	Proof    []byte
}

// Skip verifies a trusted-side signed explicit skip and advances the ordering
// gate. A valid skip records the sequence as resolved so later sequences can
// be released.
func (r *Receiver) Skip(req SkipRequest) (Receipt, error) {
	if req.StreamID == "" {
		return Receipt{}, ErrInvalidStream
	}
	if r.cfg.skipVerifier == nil {
		return Receipt{StreamID: req.StreamID, Seq: req.Seq}, ErrNoSkipVerifier
	}
	if !r.cfg.skipVerifier(req.StreamID, req.Seq, req.Proof) {
		return Receipt{StreamID: req.StreamID, Seq: req.Seq, Status: StatusAccepted},
			fmt.Errorf("%w: stream=%s seq=%d", ErrSkipRejected, req.StreamID, req.Seq)
	}

	r.mu.Lock()
	s := r.streamLocked(req.StreamID)

	if _, ok := s.confirmed[req.Seq]; ok {
		r.mu.Unlock()
		return Receipt{StreamID: req.StreamID, Seq: req.Seq, Status: StatusAlreadyConfirmed}, nil
	}
	if _, ok := s.skipped[req.Seq]; ok {
		r.mu.Unlock()
		return Receipt{StreamID: req.StreamID, Seq: req.Seq, Status: StatusSkipped}, nil
	}

	s.skipped[req.Seq] = &SkipRecord{Seq: req.Seq, Proof: cloneBytes(req.Proof)}
	emitted := r.advanceLocked(s)
	r.mu.Unlock()

	r.emit(emitted)

	receipt := Receipt{StreamID: req.StreamID, Seq: req.Seq, Status: StatusSkipped, Published: emitted}
	if len(emitted) > 0 {
		receipt.Status = StatusPublished
	}
	return receipt, nil
}

// advanceLocked releases the longest contiguous prefix of resolved sequences
// starting at s.nextSeq. A sequence is resolved when it is confirmed or
// skipped; a verified message at the cursor is published. It returns the
// messages released in order. The caller must hold r.mu.
func (r *Receiver) advanceLocked(s *streamState) []Message {
	var emitted []Message
	for {
		n := s.nextSeq

		if _, ok := s.confirmed[n]; ok {
			s.nextSeq++
			continue
		}
		if _, ok := s.skipped[n]; ok {
			// An explicit skip wins over any verified-but-unpublished assembly
			// for the same sequence: it is never published.
			if sq, ok := s.seqs[n]; ok && sq.ready != nil {
				sq.ready = nil
				sq.readyBatch = ""
			}
			s.nextSeq++
			continue
		}

		sq := s.seqs[n]
		if sq == nil || sq.ready == nil {
			return emitted
		}

		msg := *sq.ready
		msg.Data = cloneBytes(msg.Data)
		msg.Auth = cloneBytes(msg.Auth)

		s.confirmed[n] = &PublishedRecord{
			Seq:     n,
			BatchID: msg.BatchID,
			Data:    cloneBytes(msg.Data),
			Auth:    cloneBytes(msg.Auth),
		}
		sq.ready = nil
		sq.readyBatch = ""
		s.nextSeq++
		emitted = append(emitted, msg)
	}
}

// HasPublished reports whether the sequence was already confirmed and
// published.
func (r *Receiver) HasPublished(streamID string, seq uint64) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	s := r.streams[streamID]
	if s == nil {
		return false
	}
	_, ok := s.confirmed[seq]
	return ok
}

// Phase is the coarse lifecycle phase of a sequence.
type Phase int

const (
	// PhaseUnknown means the Receiver has no state for the sequence.
	PhaseUnknown Phase = iota
	// PhaseReceiving means shares are still missing (or reconstruction has
	// not been attempted).
	PhaseReceiving
	// PhaseVerifyFailed means a completed reconstruction was rejected.
	PhaseVerifyFailed
	// PhaseReady means verification passed and the message waits at the gate.
	PhaseReady
	// PhasePublished means the message was released to subscribers.
	PhasePublished
	// PhaseSkipped means a valid signed skip resolved the sequence.
	PhaseSkipped
	// PhaseSealed means every observed batch is sealed (or the active batch
	// carrying the latest state is sealed and no replacement is ready).
	PhaseSealed
)

// BatchView is an immutable snapshot of one batch's assembly state.
type BatchView struct {
	BatchID      string
	HasPosition  [2]bool
	Sealed       bool
	SealReason   string
	Verified     bool
	VerifyFailed bool
}

// SeqView is an immutable snapshot of one sequence's state.
type SeqView struct {
	StreamID string
	Seq      uint64
	Phase    Phase
	Batches  []BatchView
}

// Inspect returns the current view of a (stream, seq) and whether any state
// exists for it.
func (r *Receiver) Inspect(streamID string, seq uint64) (SeqView, bool) {
	r.mu.Lock()
	defer r.mu.Unlock()

	view := SeqView{StreamID: streamID, Seq: seq, Phase: PhaseUnknown}
	s := r.streams[streamID]
	if s == nil {
		return view, false
	}
	if _, ok := s.confirmed[seq]; ok {
		view.Phase = PhasePublished
	} else if _, ok := s.skipped[seq]; ok {
		view.Phase = PhaseSkipped
	}

	sq := s.seqs[seq]
	if sq == nil {
		if view.Phase == PhaseUnknown {
			return view, false
		}
		return view, true
	}

	batches := make([]BatchView, 0, len(sq.batches))
	anySealed := false
	anyVerifyFailed := false
	anyComplete := false
	for _, asm := range sq.batches {
		bv := BatchView{
			BatchID:      asm.batchID,
			HasPosition:  [2]bool{asm.parts[0] != nil, asm.parts[1] != nil},
			Sealed:       asm.sealed,
			SealReason:   asm.sealReason,
			Verified:     asm.verified,
			VerifyFailed: asm.verifyFailed,
		}
		if asm.sealed {
			anySealed = true
		}
		if asm.verifyFailed {
			anyVerifyFailed = true
		}
		if asm.parts[0] != nil && asm.parts[1] != nil {
			anyComplete = true
		}
		batches = append(batches, bv)
	}
	// Stable order for deterministic inspection.
	sortBatchViews(batches)
	view.Batches = batches

	switch {
	case view.Phase == PhasePublished || view.Phase == PhaseSkipped:
		// terminal phases win
	case sq.ready != nil:
		view.Phase = PhaseReady
	case anySealed && !anyComplete:
		view.Phase = PhaseSealed
	case anySealed:
		// A sealed batch exists alongside other batches; report sealed only if
		// no non-sealed batch made progress.
		activeProgress := false
		for _, bv := range batches {
			if !bv.Sealed && (bv.Verified || bv.HasPosition[0] || bv.HasPosition[1]) {
				activeProgress = true
			}
		}
		if !activeProgress {
			view.Phase = PhaseSealed
		} else if anyVerifyFailed {
			view.Phase = PhaseVerifyFailed
		} else {
			view.Phase = PhaseReceiving
		}
	case anyVerifyFailed:
		view.Phase = PhaseVerifyFailed
	case anyComplete:
		view.Phase = PhaseReceiving
	default:
		view.Phase = PhaseReceiving
	}
	return view, true
}

func sortBatchViews(b []BatchView) {
	// insertion sort by BatchID (small N, no import of sort needed otherwise)
	for i := 1; i < len(b); i++ {
		for j := i; j > 0 && b[j-1].BatchID > b[j].BatchID; j-- {
			b[j-1], b[j] = b[j], b[j-1]
		}
	}
}

// XOR returns a XOR b. The two slices must have equal length; this is the
// public reconstruction primitive used by the Receiver internally.
func XOR(a, b []byte) ([]byte, error) {
	if len(a) != len(b) {
		return nil, fmt.Errorf("%w: lengths=%d/%d", ErrShareLengthMismatch, len(a), len(b))
	}
	return xorBytes(a, b), nil
}

func xorBytes(a, b []byte) []byte {
	out := make([]byte, len(a))
	for i := range a {
		out[i] = a[i] ^ b[i]
	}
	return out
}

func cloneBytes(in []byte) []byte {
	if in == nil {
		return nil
	}
	out := make([]byte, len(in))
	copy(out, in)
	return out
}

// String returns the stable textual name of a receipt status.
func (s Status) String() string {
	switch s {
	case StatusAccepted:
		return "accepted"
	case StatusReady:
		return "ready"
	case StatusPublished:
		return "published"
	case StatusRetransmitted:
		return "retransmitted"
	case StatusSealed:
		return "sealed"
	case StatusAlreadyConfirmed:
		return "already-confirmed"
	case StatusVerifyFailed:
		return "verify-failed"
	case StatusSkipped:
		return "skipped"
	default:
		return fmt.Sprintf("Status(%d)", int(s))
	}
}

// String returns the stable textual name of a sequence phase.
func (p Phase) String() string {
	switch p {
	case PhaseUnknown:
		return "unknown"
	case PhaseReceiving:
		return "receiving"
	case PhaseVerifyFailed:
		return "verify-failed"
	case PhaseReady:
		return "ready"
	case PhasePublished:
		return "published"
	case PhaseSkipped:
		return "skipped"
	case PhaseSealed:
		return "sealed"
	default:
		return fmt.Sprintf("Phase(%d)", int(p))
	}
}
