package merklesigner

import (
	"errors"
	"sort"
	"sync"
)

// State-machine sentinel errors.
var (
	// ErrRequestConflict is returned when a known request ID is retried with a
	// different message digest.
	ErrRequestConflict = errors.New("merklesigner: request id reused with a different digest")
	// ErrTreeExhausted is returned when every leaf has been reserved.
	ErrTreeExhausted = errors.New("merklesigner: signature tree exhausted")
	// ErrCounterReverted is returned at Open when the counter medium reports a
	// lower value than the record area requires.
	ErrCounterReverted = errors.New("merklesigner: non-revertible counter rolled backwards")
	// ErrRecordCorrupt is returned when the record area fails structural or
	// cryptographic reconciliation.
	ErrRecordCorrupt = errors.New("merklesigner: record area failed reconciliation")
	// ErrInvalidRequest is returned for empty request IDs or wrong-length
	// digests.
	ErrInvalidRequest = errors.New("merklesigner: invalid request")
)

// Config wires the Signer to its tree, callbacks and two storage media.
type Config struct {
	Tree     *Tree
	Signer   LeafSigner
	Verifier LeafVerifier
	Counter  CounterStore
	Records  RecordStore
}

// Signer is the crash-resilient offline signing state machine.
type Signer struct {
	mu       sync.Mutex
	tree     *Tree
	signer   LeafSigner
	verifier LeafVerifier
	counter  CounterStore
	records  RecordStore

	reserved   int            // value of the non-revertible counter
	receipts   []Receipt      // sealed receipts, in sealing order
	skipped    []int          // reserved leaves that will never seal, sorted
	byRequest  map[string]int // request id -> index into receipts
	usedLeaves map[int]int    // leaf index -> index into receipts
}

// Open reconstructs a Signer from its two media, reconciling an ordinary
// (possibly older) record area against the higher non-revertible counter.
func Open(cfg Config) (*Signer, error) {
	if cfg.Tree == nil || cfg.Signer == nil || cfg.Verifier == nil ||
		cfg.Counter == nil || cfg.Records == nil {
		return nil, errors.New("merklesigner: incomplete signer configuration")
	}

	reserved, err := cfg.Counter.Get()
	if err != nil {
		return nil, err
	}
	if reserved < 0 || reserved > cfg.Tree.LeafCount() {
		return nil, errors.New("merklesigner: counter value outside tree bounds")
	}

	data, err := cfg.Records.Load()
	if err != nil {
		return nil, err
	}
	if len(data.Skipped) > 0 {
		// Defensive copy before normalising.
		data.Skipped = append([]int(nil), data.Skipped...)
	}

	s := &Signer{
		tree:       cfg.Tree,
		signer:     cfg.Signer,
		verifier:   cfg.Verifier,
		counter:    cfg.Counter,
		records:    cfg.Records,
		reserved:   reserved,
		byRequest:  make(map[string]int),
		usedLeaves: make(map[int]int),
	}

	// Reconcile the stored receipts. Every receipt is fully verified against
	// the tree root and its leaf signature is re-checked.
	maxLeaf := -1
	for i, r := range data.Receipts {
		if r.RequestID == "" || len(r.MsgDigest) != DigestSize {
			return nil, ErrRecordCorrupt
		}
		if _, dup := s.byRequest[r.RequestID]; dup {
			return nil, ErrRecordCorrupt
		}
		if r.LeafIndex < 0 || r.LeafIndex >= cfg.Tree.LeafCount() {
			return nil, ErrRecordCorrupt
		}
		if _, dup := s.usedLeaves[r.LeafIndex]; dup {
			return nil, ErrRecordCorrupt
		}
		if r.LeafIndex > maxLeaf {
			maxLeaf = r.LeafIndex
		}
		if err := verifyReceipt(cfg.Tree, cfg.Verifier, r); err != nil {
			return nil, err
		}
		s.byRequest[r.RequestID] = i
		s.usedLeaves[r.LeafIndex] = i
		s.receipts = append(s.receipts, r.clone())
	}

	// The counter may never be below any leaf the record area relies on.
	if maxLeaf >= reserved {
		return nil, ErrCounterReverted
	}

	// Every reserved leaf without a sealed receipt is accounted for as
	// skipped: this is the "void reserved leaf" after a crash, plus any
	// entries the older record area already recorded.
	have := make(map[int]bool, len(s.usedLeaves)+len(data.Skipped))
	for idx := range s.usedLeaves {
		have[idx] = true
	}
	for _, idx := range data.Skipped {
		if idx < 0 || idx >= reserved {
			return nil, ErrRecordCorrupt
		}
		have[idx] = true
	}
	skipped := make([]int, 0, reserved-len(s.usedLeaves))
	for idx := 0; idx < reserved; idx++ {
		if !have[idx] {
			skipped = append(skipped, idx)
		}
	}
	for _, idx := range data.Skipped {
		skipped = append(skipped, idx)
	}
	sort.Ints(skipped)
	s.skipped = skipped

	// Persist the reconciled view so later crashes start from a clean area.
	if err := s.persist(); err != nil {
		return nil, err
	}
	return s, nil
}

// Sign processes a request.
//
//   - same request ID, same digest: the previously sealed receipt is returned
//     without touching the counter or the leaf callback;
//   - same request ID, different digest: ErrRequestConflict;
//   - new request: reserve the next leaf on the counter, invoke the leaf
//     callback exactly once for it, and atomically seal the receipt in the
//     record area. A failure after reservation leaves the leaf permanently
//     skipped; it is never reused and the callback is never retried.
func (s *Signer) Sign(requestID string, msgDigest []byte) (Receipt, error) {
	if requestID == "" {
		return Receipt{}, ErrInvalidRequest
	}
	if len(msgDigest) != DigestSize {
		return Receipt{}, ErrInvalidRequest
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	if pos, ok := s.byRequest[requestID]; ok {
		existing := s.receipts[pos]
		if !equalBytes(existing.MsgDigest, msgDigest) {
			return Receipt{}, ErrRequestConflict
		}
		return existing.clone(), nil
	}

	if s.reserved >= s.tree.LeafCount() {
		return Receipt{}, ErrTreeExhausted
	}
	leafIndex := s.reserved
	next, err := s.counter.Add(1)
	if err != nil {
		// Reservation did not commit: no leaf is consumed and the request may
		// be retried.
		return Receipt{}, err
	}
	s.reserved = next

	// From here on leafIndex is durably reserved. Any failure voids the leaf
	// and records it as skipped; the callback is never invoked again for it.
	sig, err := s.signer.SignLeaf(leafIndex, msgDigest)
	if err != nil {
		s.markSkipped(leafIndex)
		_ = s.persist()
		return Receipt{}, err
	}

	leafPub, err := s.tree.LeafPublicKey(leafIndex)
	if err != nil {
		s.markSkipped(leafIndex)
		_ = s.persist()
		return Receipt{}, err
	}
	path, err := s.tree.AuthPath(leafIndex)
	if err != nil {
		s.markSkipped(leafIndex)
		_ = s.persist()
		return Receipt{}, err
	}
	receipt := Receipt{
		RequestID:  requestID,
		MsgDigest:  cloneDigest(msgDigest),
		LeafIndex:  leafIndex,
		Root:       s.tree.Root(),
		LeafPubKey: leafPub,
		AuthPath:   path,
		Signature:  sig,
	}
	if err := verifyReceipt(s.tree, s.verifier, receipt); err != nil {
		// Self-check failure: treat the reservation as voided rather than
		// sealing something the verifier would reject.
		s.markSkipped(leafIndex)
		_ = s.persist()
		return Receipt{}, err
	}

	pos := len(s.receipts)
	s.receipts = append(s.receipts, receipt)
	s.byRequest[requestID] = pos
	s.usedLeaves[leafIndex] = pos
	if err := s.persist(); err != nil {
		// The counter is already durable and the callback already spent the
		// one-time key. The leaf cannot be retried; record it as skipped.
		// Roll back the in-memory receipt so a retry does not claim a key it
		// can no longer use.
		delete(s.byRequest, requestID)
		delete(s.usedLeaves, leafIndex)
		s.receipts = s.receipts[:pos]
		s.markSkipped(leafIndex)
		_ = s.persist()
		return Receipt{}, err
	}
	return receipt.clone(), nil
}

func (s *Signer) markSkipped(leafIndex int) {
	if _, used := s.usedLeaves[leafIndex]; used {
		return
	}
	pos := sort.SearchInts(s.skipped, leafIndex)
	if pos < len(s.skipped) && s.skipped[pos] == leafIndex {
		return
	}
	s.skipped = append(s.skipped, 0)
	copy(s.skipped[pos+1:], s.skipped[pos:])
	s.skipped[pos] = leafIndex
}

func (s *Signer) persist() error {
	data := RecordData{
		Receipts: make([]Receipt, len(s.receipts)),
		Skipped:  append([]int(nil), s.skipped...),
	}
	for i, r := range s.receipts {
		data.Receipts[i] = r.clone()
	}
	return s.records.Save(data)
}

// ReservedCount returns the number of leaves reserved on the counter.
func (s *Signer) ReservedCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.reserved
}

// SkippedLeaves returns a sorted copy of reserved leaf numbers that will never
// carry a receipt (voided after a crash window or a callback failure).
func (s *Signer) SkippedLeaves() []int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]int(nil), s.skipped...)
}

// SealedCount returns how many receipts are currently sealed.
func (s *Signer) SealedCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.receipts)
}

// Lookup returns the sealed receipt for requestID, or ErrNoRecord.
func (s *Signer) Lookup(requestID string) (Receipt, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	pos, ok := s.byRequest[requestID]
	if !ok {
		return Receipt{}, ErrNoRecord
	}
	return s.receipts[pos].clone(), nil
}

// Root returns a copy of the tree root.
func (s *Signer) Root() []byte { return s.tree.Root() }
