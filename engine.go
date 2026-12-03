package stripejournal

import (
	"errors"
	"fmt"
	"sort"
	"sync"
)

// Sentinel errors callers can match with errors.Is.
var (
	// ErrInvalidConfig indicates Config failed validation.
	ErrInvalidConfig = errors.New("stripejournal: invalid configuration")
	// ErrLogFull means the open batch's reservation window cannot hold the
	// new slot keys of a request. The whole request waits; no partial
	// reservation is made. Retry after a revocation or a seal frees slots.
	ErrLogFull = errors.New("stripejournal: log reservation capacity exceeded; request must wait")
	// ErrUnknownRequest means no active request has the given ID.
	ErrUnknownRequest = errors.New("stripejournal: unknown or already revoked request ID")
	// ErrDuplicateRequest means an active request already uses the ID.
	ErrDuplicateRequest = errors.New("stripejournal: duplicate request ID")
	// ErrEmptyBatch means Seal/Plan was called with no active requests.
	ErrEmptyBatch = errors.New("stripejournal: cannot seal an empty batch")
	// ErrEngineFailed means a durable persistence error left the engine in a
	// state that must be resolved by Recover (or restart) before further use.
	ErrEngineFailed = errors.New("stripejournal: engine failed after a durable-log error; call Recover or restart")
)

// Config configures an Engine.
type Config struct {
	// Layout is the block geometry of every stripe.
	Layout Layout
	// Stripes is the total number of stripes in the array (>= 1).
	Stripes int
	// LogSlots is the maximum number of distinct slot keys that one open
	// batch may reserve. Each distinct final data block and each affected
	// stripe's parity slot counts as one.
	LogSlots int
}

func (c Config) validate() error {
	if err := c.Layout.Validate(); err != nil {
		return fmt.Errorf("%w: %v", ErrInvalidConfig, err)
	}
	if c.Stripes <= 0 {
		return fmt.Errorf("%w: Stripes must be positive, got %d", ErrInvalidConfig, c.Stripes)
	}
	if c.LogSlots <= 0 {
		return fmt.Errorf("%w: LogSlots must be positive, got %d", ErrInvalidConfig, c.LogSlots)
	}
	return nil
}

// SlotKind-keyed identity of a reserved log slot. Parity uses block = -1.
type slotKey struct {
	kind   SlotKind
	stripe int
	block  int
}

func dataKey(stripe, block int) slotKey {
	return slotKey{kind: SlotData, stripe: stripe, block: block}
}

func parityKey(stripe int) slotKey {
	return slotKey{kind: SlotParity, stripe: stripe, block: -1}
}

// StripeImage is the committed image of one stripe.
type StripeImage struct {
	Stripe int
	// Data has length Layout.DataBlocks; each entry has BlockSize bytes.
	Data [][]byte
	// Parity has BlockSize bytes.
	Parity []byte
}

// ArraySnapshot is a deep copy of the committed array state.
type ArraySnapshot struct {
	Layout  Layout
	Stripes []StripeImage
}

// PlannedSlot is one slot of the sealed batch plan.
type PlannedSlot struct {
	Kind   SlotKind
	Stripe int
	Block  int // data block index; -1 for parity
	Image  []byte
}

// BatchPlan is the coalesced, deterministic slot plan for the open batch.
type BatchPlan struct {
	// Slots are ordered: data slots by (stripe, block), then parity slots by
	// stripe. This order is also the slot landing order.
	Slots []PlannedSlot
	// DataSlots is the number of distinct final data blocks.
	DataSlots int
	// ParitySlots is the number of affected stripes (one parity slot each).
	ParitySlots int
	// AffectedStripes is the sorted, unique set of touched stripes.
	AffectedStripes []int
}

// SlotCount returns the total number of log slots the batch occupies.
func (p *BatchPlan) SlotCount() int { return len(p.Slots) }

// BatchResult is returned by a successful Seal.
type BatchResult struct {
	BatchID uint64
	Plan    *BatchPlan
}

// RecoveryReport summarizes Recover.
type RecoveryReport struct {
	// ReplayedBatches are committed batch IDs applied in log order.
	ReplayedBatches []uint64
	// DiscardedBatches are batch IDs whose slot records lacked a commit marker.
	DiscardedBatches []uint64
	// SlotsApplied is the number of slot records replayed.
	SlotsApplied int
	// PrunedRecords is the number of trailing uncommitted records removed.
	PrunedRecords int
}

// pendingRequest is an admitted request with its arrival sequence and the
// set of slot keys it touches.
type pendingRequest struct {
	req  Request
	seq  uint64
	keys map[slotKey]struct{}
}

// Engine is the log reservation layer. It is safe for concurrent use; the
// public methods serialize on an internal mutex.
type Engine struct {
	cfg   Config
	store LogStore

	mu sync.Mutex

	// committed is the last committed array image, indexed by stripe.
	committed []StripeImage

	// Open batch state.
	requests      []*pendingRequest // arrival order
	byID          map[string]*pendingRequest
	reserved      map[slotKey]struct{}
	reservedCount int

	nextSeq     uint64
	nextBatchID uint64
	failed      bool
}

// NewEngine creates an engine backed by store. The committed array starts as
// zero-filled blocks unless SeedStripe is used; call Recover after opening a
// store that may contain prior committed batches.
func NewEngine(cfg Config, store LogStore) (*Engine, error) {
	if err := cfg.validate(); err != nil {
		return nil, err
	}
	if store == nil {
		return nil, fmt.Errorf("%w: LogStore must not be nil", ErrInvalidConfig)
	}
	e := &Engine{
		cfg:         cfg,
		store:       store,
		byID:        make(map[string]*pendingRequest),
		reserved:    make(map[slotKey]struct{}),
		nextBatchID: 1,
	}
	for s := 0; s < cfg.Stripes; s++ {
		st := StripeImage{
			Stripe: s,
			Data:   make([][]byte, cfg.Layout.DataBlocks),
		}
		for b := range st.Data {
			st.Data[b] = make([]byte, cfg.Layout.BlockSize)
		}
		st.Parity = make([]byte, cfg.Layout.BlockSize)
		e.committed = append(e.committed, st)
	}
	return e, nil
}

// Layout returns the configured layout.
func (e *Engine) Layout() Layout { return e.cfg.Layout }

// CapacitySlots returns the reservation window size in slots.
func (e *Engine) CapacitySlots() int { return e.cfg.LogSlots }

// ReservedSlots returns the number of distinct slot keys currently reserved
// by the open batch (coalesced across all active requests).
func (e *Engine) ReservedSlots() int {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.reservedCount
}

// AvailableSlots returns CapacitySlots minus ReservedSlots.
func (e *Engine) AvailableSlots() int {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.cfg.LogSlots - e.reservedCount
}

// Pending returns deep copies of the active requests in arrival order.
func (e *Engine) Pending() []Request {
	e.mu.Lock()
	defer e.mu.Unlock()
	out := make([]Request, 0, len(e.requests))
	for _, p := range e.requests {
		out = append(out, cloneRequest(p.req))
	}
	return out
}

// SeedStripe installs the committed image of one stripe, representing
// pre-existing array content (or a synthetic base in tests). A nil parity
// block is recomputed from data. The inputs are copied.
func (e *Engine) SeedStripe(stripe int, data [][]byte, parity []byte) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.failed {
		return ErrEngineFailed
	}
	if stripe < 0 || stripe >= e.cfg.Stripes {
		return fmt.Errorf("stripejournal: seed stripe %d out of range [0,%d)", stripe, e.cfg.Stripes)
	}
	if len(data) != e.cfg.Layout.DataBlocks {
		return fmt.Errorf("stripejournal: seed stripe %d wants %d data blocks, got %d",
			stripe, e.cfg.Layout.DataBlocks, len(data))
	}
	st := e.committed[stripe]
	for b, img := range data {
		if len(img) != e.cfg.Layout.BlockSize {
			return fmt.Errorf("stripejournal: seed data block %d length %d != block size %d", b, len(img), e.cfg.Layout.BlockSize)
		}
		st.Data[b] = append([]byte(nil), img...)
	}
	if parity == nil {
		p, err := e.cfg.Layout.Parity(st.Data)
		if err != nil {
			return err
		}
		st.Parity = p
	} else {
		if len(parity) != e.cfg.Layout.BlockSize {
			return fmt.Errorf("stripejournal: seed parity length %d != block size %d", len(parity), e.cfg.Layout.BlockSize)
		}
		st.Parity = append([]byte(nil), parity...)
	}
	e.committed[stripe] = st
	return nil
}

// Snapshot returns a deep copy of the whole committed array.
func (e *Engine) Snapshot() ArraySnapshot {
	e.mu.Lock()
	defer e.mu.Unlock()
	return snapshotLocked(e.cfg.Layout, e.committed)
}

// Stripe returns a deep copy of one committed stripe image.
func (e *Engine) Stripe(stripe int) (StripeImage, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if stripe < 0 || stripe >= e.cfg.Stripes {
		return StripeImage{}, fmt.Errorf("stripejournal: stripe %d out of range [0,%d)", stripe, e.cfg.Stripes)
	}
	return cloneStripe(e.committed[stripe]), nil
}

func snapshotLocked(l Layout, src []StripeImage) ArraySnapshot {
	snap := ArraySnapshot{Layout: l, Stripes: make([]StripeImage, len(src))}
	for i, st := range src {
		snap.Stripes[i] = cloneStripe(st)
	}
	return snap
}

func cloneStripe(st StripeImage) StripeImage {
	cp := StripeImage{Stripe: st.Stripe, Data: make([][]byte, len(st.Data)), Parity: append([]byte(nil), st.Parity...)}
	for i, b := range st.Data {
		cp.Data[i] = append([]byte(nil), b...)
	}
	return cp
}

// requestKeys computes the distinct slot keys a request touches: one data key
// per distinct (stripe, block) write target and one parity key per affected
// stripe.
func requestKeys(r Request) map[slotKey]struct{} {
	keys := make(map[slotKey]struct{})
	stripes := make(map[int]struct{})
	for _, w := range r.Writes {
		keys[dataKey(w.Stripe, w.Block)] = struct{}{}
		stripes[w.Stripe] = struct{}{}
	}
	for s := range stripes {
		keys[parityKey(s)] = struct{}{}
	}
	return keys
}

// Admit validates req and reserves all new slot keys it introduces.
//
// Admission is atomic with respect to the log window: if the request's new
// keys do not fit in AvailableSlots, ErrLogFull is returned and the request
// is neither stored nor partially reserved. On success it returns the monotonic
// arrival sequence assigned to the request.
func (e *Engine) Admit(req Request) (uint64, error) {
	if err := req.validate(e.cfg.Layout, e.cfg.Stripes); err != nil {
		return 0, err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.failed {
		return 0, ErrEngineFailed
	}
	if _, exists := e.byID[req.ID]; exists {
		return 0, fmt.Errorf("%w: %q", ErrDuplicateRequest, req.ID)
	}

	keys := requestKeys(req)
	newKeys := make([]slotKey, 0, len(keys))
	for k := range keys {
		if _, held := e.reserved[k]; !held {
			newKeys = append(newKeys, k)
		}
	}
	if e.reservedCount+len(newKeys) > e.cfg.LogSlots {
		return 0, fmt.Errorf("%w: request %q needs %d new slot(s), only %d available",
			ErrLogFull, req.ID, len(newKeys), e.cfg.LogSlots-e.reservedCount)
	}

	// Commit the reservation only after the capacity check succeeds.
	for _, k := range newKeys {
		e.reserved[k] = struct{}{}
	}
	e.reservedCount += len(newKeys)

	cp := cloneRequest(req)
	p := &pendingRequest{req: cp, seq: e.nextSeq, keys: keys}
	e.nextSeq++
	e.requests = append(e.requests, p)
	e.byID[req.ID] = p
	return p.seq, nil
}

// Revoke removes an admitted request before sealing. Its exclusive slot
// keys are released; keys still used by surviving requests remain reserved,
// and the reservation count plus projected final images are recomputed.
func (e *Engine) Revoke(requestID string) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.failed {
		return ErrEngineFailed
	}
	p, ok := e.byID[requestID]
	if !ok {
		return fmt.Errorf("%w: %q", ErrUnknownRequest, requestID)
	}
	idx := -1
	for i, q := range e.requests {
		if q == p {
			idx = i
			break
		}
	}
	if idx < 0 {
		return fmt.Errorf("%w: %q", ErrUnknownRequest, requestID)
	}
	e.requests = append(e.requests[:idx], e.requests[idx+1:]...)
	delete(e.byID, requestID)
	e.rebuildReservationsLocked()
	return nil
}

// rebuildReservationsLocked recomputes the reserved key set from all active
// requests. Called after revocation so shared keys survive while keys used
// only by the revoked request are released.
func (e *Engine) rebuildReservationsLocked() {
	e.reserved = make(map[slotKey]struct{})
	for _, p := range e.requests {
		for k := range p.keys {
			e.reserved[k] = struct{}{}
		}
	}
	e.reservedCount = len(e.reserved)
}

// Plan computes the coalesced final-image plan for the current open batch
// without persisting or mutating committed state. It returns an empty plan
// (no error) when no requests are active.
func (e *Engine) Plan() (*BatchPlan, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.failed {
		return nil, ErrEngineFailed
	}
	return e.buildPlanLocked()
}

// buildPlanLocked merges active requests in arrival order onto committed
// block images and derives one parity image per affected stripe.
func (e *Engine) buildPlanLocked() (*BatchPlan, error) {
	// finals holds the accumulated final image per distinct data key.
	finals := make(map[slotKey][]byte)
	for _, p := range e.requests {
		for _, w := range p.req.Writes {
			k := dataKey(w.Stripe, w.Block)
			img, ok := finals[k]
			if !ok {
				base := e.committed[w.Stripe].Data[w.Block]
				img = append([]byte(nil), base...)
				finals[k] = img
			}
			if w.Offset+len(w.Data) > len(img) {
				// Defensive: Admit validated against Layout.BlockSize and the
				// committed image always has that length.
				return nil, fmt.Errorf("stripejournal: internal merge overflow for %+v", w)
			}
			copy(img[w.Offset:], w.Data)
		}
	}

	dataKeys := make([]slotKey, 0, len(finals))
	stripeSet := make(map[int]struct{})
	for k := range finals {
		dataKeys = append(dataKeys, k)
		stripeSet[k.stripe] = struct{}{}
	}
	sort.Slice(dataKeys, func(i, j int) bool {
		if dataKeys[i].stripe != dataKeys[j].stripe {
			return dataKeys[i].stripe < dataKeys[j].stripe
		}
		return dataKeys[i].block < dataKeys[j].block
	})
	stripes := make([]int, 0, len(stripeSet))
	for s := range stripeSet {
		stripes = append(stripes, s)
	}
	sort.Ints(stripes)

	plan := &BatchPlan{AffectedStripes: stripes}
	for _, k := range dataKeys {
		plan.Slots = append(plan.Slots, PlannedSlot{
			Kind:   SlotData,
			Stripe: k.stripe,
			Block:  k.block,
			Image:  append([]byte(nil), finals[k]...),
		})
		plan.DataSlots++
	}
	for _, s := range stripes {
		dataImages := make([][]byte, e.cfg.Layout.DataBlocks)
		for b := 0; b < e.cfg.Layout.DataBlocks; b++ {
			if img, ok := finals[dataKey(s, b)]; ok {
				dataImages[b] = img
			} else {
				dataImages[b] = e.committed[s].Data[b]
			}
		}
		parity, err := e.cfg.Layout.Parity(dataImages)
		if err != nil {
			return nil, err
		}
		plan.Slots = append(plan.Slots, PlannedSlot{
			Kind:   SlotParity,
			Stripe: s,
			Block:  -1,
			Image:  parity,
		})
		plan.ParitySlots++
	}
	return plan, nil
}

// Seal persists the plan slot by slot, then writes the batch commit marker,
// and only then applies the images to the committed array and clears the open
// batch.
//
// If a persistence call fails after some slots landed, the engine is marked
// failed; the durable log contains a possibly partial batch with no marker,
// and Recover (or a fresh engine over the same store) discards it.
func (e *Engine) Seal() (*BatchResult, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.failed {
		return nil, ErrEngineFailed
	}
	if len(e.requests) == 0 {
		return nil, ErrEmptyBatch
	}
	plan, err := e.buildPlanLocked()
	if err != nil {
		return nil, err
	}
	batchID := e.nextBatchID

	// Phase 1: land every slot individually. Each Append is durable on return.
	for i, ps := range plan.Slots {
		slot := Slot{
			BatchID: batchID,
			Kind:    ps.Kind,
			Stripe:  ps.Stripe,
			Block:   ps.Block,
			Image:   append([]byte(nil), ps.Image...),
		}
		if err := e.store.AppendSlot(slot); err != nil {
			e.failed = true
			return nil, fmt.Errorf("stripejournal: seal batch %d failed persisting slot %d/%d: %w",
				batchID, i+1, len(plan.Slots), err)
		}
	}

	// Phase 2: the commit marker is the atomic commit decision.
	if err := e.store.AppendCommit(CommitMarker{BatchID: batchID, SlotCount: len(plan.Slots)}); err != nil {
		e.failed = true
		return nil, fmt.Errorf("stripejournal: seal batch %d failed writing commit marker: %w", batchID, err)
	}

	// Phase 3: apply the now-committed images to the in-memory array.
	for _, ps := range plan.Slots {
		if len(ps.Image) != e.cfg.Layout.BlockSize {
			e.failed = true
			return nil, fmt.Errorf("stripejournal: committed batch %d slot (%s stripe %d block %d) has image length %d",
				batchID, ps.Kind, ps.Stripe, ps.Block, len(ps.Image))
		}
		switch ps.Kind {
		case SlotData:
			if ps.Stripe < 0 || ps.Stripe >= e.cfg.Stripes || ps.Block < 0 || ps.Block >= e.cfg.Layout.DataBlocks {
				e.failed = true
				return nil, fmt.Errorf("stripejournal: committed batch %d has out-of-range data slot stripe=%d block=%d", batchID, ps.Stripe, ps.Block)
			}
			e.committed[ps.Stripe].Data[ps.Block] = append([]byte(nil), ps.Image...)
		case SlotParity:
			if ps.Stripe < 0 || ps.Stripe >= e.cfg.Stripes {
				e.failed = true
				return nil, fmt.Errorf("stripejournal: committed batch %d has out-of-range parity slot stripe=%d", batchID, ps.Stripe)
			}
			e.committed[ps.Stripe].Parity = append([]byte(nil), ps.Image...)
		default:
			e.failed = true
			return nil, fmt.Errorf("stripejournal: committed batch %d has unknown slot kind %d", batchID, ps.Kind)
		}
	}

	// Commit succeeded: the open batch is consumed and its reservations freed.
	e.requests = nil
	e.byID = make(map[string]*pendingRequest)
	e.reserved = make(map[slotKey]struct{})
	e.reservedCount = 0
	e.nextBatchID++
	return &BatchResult{BatchID: batchID, Plan: plan}, nil
}

// Recover replays the durable log. A batch is applied only if its commit
// marker is present and its slot count matches; batches without a marker are
// discarded (and their trailing records pruned when the store supports it).
// After recovery the engine has no open requests and its next batch ID is one
// past the highest committed batch ID.
func (e *Engine) Recover() (RecoveryReport, error) {
	e.mu.Lock()
	defer e.mu.Unlock()

	recs, err := e.store.Load()
	if err != nil {
		return RecoveryReport{}, err
	}

	type batchState struct {
		slots  []Slot
		commit *CommitMarker
	}
	batches := make(map[uint64]*batchState)
	var order []uint64
	committedIDs := make(map[uint64]struct{})

	for _, r := range recs {
		switch {
		case r.Slot != nil:
			id := r.Slot.BatchID
			b := batches[id]
			if b == nil {
				b = &batchState{}
				batches[id] = b
				order = append(order, id)
			}
			b.slots = append(b.slots, *r.Slot)
		case r.Commit != nil:
			id := r.Commit.BatchID
			b := batches[id]
			if b == nil {
				b = &batchState{}
				batches[id] = b
				order = append(order, id)
			}
			b.commit = r.Commit
			committedIDs[id] = struct{}{}
		default:
			return RecoveryReport{}, fmt.Errorf("stripejournal: recovery encountered empty log record")
		}
	}

	rep := RecoveryReport{ReplayedBatches: []uint64{}, DiscardedBatches: []uint64{}}
	maxCommitted := uint64(0)

	for _, id := range order {
		b := batches[id]
		if b.commit == nil {
			// Crash landed in the slot/marker window: the whole batch is
			// invisible. No slot of it is applied, even if every slot landed.
			rep.DiscardedBatches = append(rep.DiscardedBatches, id)
			continue
		}
		if b.commit.SlotCount != len(b.slots) {
			return rep, fmt.Errorf("stripejournal: commit marker for batch %d declares %d slots but log has %d",
				id, b.commit.SlotCount, len(b.slots))
		}
		for i := range b.slots {
			sl := b.slots[i]
			if len(sl.Image) != e.cfg.Layout.BlockSize {
				return rep, fmt.Errorf("stripejournal: batch %d slot %d image length %d != block size %d",
					id, i, len(sl.Image), e.cfg.Layout.BlockSize)
			}
			if err := e.applyRecoveredSlotLocked(sl); err != nil {
				return rep, err
			}
			rep.SlotsApplied++
		}
		rep.ReplayedBatches = append(rep.ReplayedBatches, id)
		if id > maxCommitted {
			maxCommitted = id
		}
	}

	e.nextBatchID = maxCommitted + 1
	// A recovered process has no in-memory open requests.
	e.requests = nil
	e.byID = make(map[string]*pendingRequest)
	e.reserved = make(map[slotKey]struct{})
	e.reservedCount = 0
	e.failed = false

	// Drop trailing records belonging to uncommitted batches so the durable
	// log itself no longer contains the abandoned new batch.
	if tr, ok := e.store.(LogTailTruncator); ok && len(recs) > 0 {
		keep := len(recs)
		for keep > 0 {
			rid := recordBatchID(recs[keep-1])
			if _, ok := committedIDs[rid]; ok {
				break
			}
			keep--
		}
		if keep < len(recs) {
			if err := tr.TruncateRecords(keep); err != nil {
				return rep, err
			}
			rep.PrunedRecords = len(recs) - keep
		}
	}
	return rep, nil
}

func (e *Engine) applyRecoveredSlotLocked(sl Slot) error {
	switch sl.Kind {
	case SlotData:
		if sl.Stripe < 0 || sl.Stripe >= e.cfg.Stripes || sl.Block < 0 || sl.Block >= e.cfg.Layout.DataBlocks {
			return fmt.Errorf("stripejournal: recovered data slot batch %d has out-of-range stripe=%d block=%d",
				sl.BatchID, sl.Stripe, sl.Block)
		}
		e.committed[sl.Stripe].Data[sl.Block] = append([]byte(nil), sl.Image...)
	case SlotParity:
		if sl.Stripe < 0 || sl.Stripe >= e.cfg.Stripes {
			return fmt.Errorf("stripejournal: recovered parity slot batch %d has out-of-range stripe=%d", sl.BatchID, sl.Stripe)
		}
		e.committed[sl.Stripe].Parity = append([]byte(nil), sl.Image...)
	default:
		return fmt.Errorf("stripejournal: recovered slot batch %d has unknown kind %d", sl.BatchID, sl.Kind)
	}
	return nil
}

func recordBatchID(r LogRecord) uint64 {
	if r.Slot != nil {
		return r.Slot.BatchID
	}
	if r.Commit != nil {
		return r.Commit.BatchID
	}
	return 0
}
