package filterflow

import (
	"sort"
	"sync"
)

// cutover marks the first position evaluated with a given version.
type cutover struct {
	at      Position // inclusive: positions >= at use version
	version Version
}

// partition holds the log, the installed filter timeline, and the delivery
// state for one partition. msgs[i].Position == Position(i); trimming is not
// performed, so positions are stable for the lifetime of the dispatcher.
type partition struct {
	id PartitionID

	msgs  []Message
	high  Position     // last appended offset, NoPosition when empty
	store ReceiptStore // durable receipt sink; shared with the host

	// timeline is sorted by cutover.at ascending; the first entry is always
	// version v0 at at=NoPosition. Entries stay in place after release so a
	// position's original filter version remains reportable.
	timeline []cutover
	preds    map[Version]Predicate
	retired  map[Version]bool

	// settled is the highest position known to be acked-or-skipped for good.
	// Every position <= settled is either acknowledged or was filtered out
	// under the version that applied to it, and cutovers are only ever
	// installed above it, so its decision can never be rewritten. It bounds
	// the contiguous-boundary scan and makes releasing a version safe: the
	// positions a released version covered are all <= settled.
	settled Position

	generation uint64 // current subscription generation
	epoch      uint64 // current owner epoch, bumped when a migration starts
	migrating  bool

	mu       sync.Mutex
	sessions map[*Session]struct{}
}

// Dispatcher is the embeddable, partition-based message dispatcher.
type Dispatcher struct {
	mu       sync.RWMutex
	cfg      Config
	parts    map[PartitionID]*partition
	order    []PartitionID
	released map[Version]bool // versions retired across every partition
}

// Config controls dispatcher-wide defaults.
type Config struct {
	// DefaultBatchSize bounds Deliver when the caller passes a non-positive
	// max. Defaults to 64.
	DefaultBatchSize int
}

// New creates a dispatcher. Every partition starts at generation 0, epoch 0,
// with filter version 0 installed for all positions.
func New(cfg Config) *Dispatcher {
	if cfg.DefaultBatchSize <= 0 {
		cfg.DefaultBatchSize = 64
	}
	return &Dispatcher{
		cfg:      cfg,
		parts:    make(map[PartitionID]*partition),
		released: make(map[Version]bool),
	}
}

func (d *Dispatcher) partition(id PartitionID) (*partition, error) {
	d.mu.RLock()
	p, ok := d.parts[id]
	d.mu.RUnlock()
	if !ok {
		return nil, ErrUnknownPartition
	}
	return p, nil
}

// CreatePartition registers a partition. v0 is installed for every position.
// store is the durable receipt sink; passing nil selects an in-memory store
// private to the partition.
func (d *Dispatcher) CreatePartition(id PartitionID, store ReceiptStore, v0 Version, pred Predicate) error {
	if pred == nil {
		return ErrNilPredicate
	}
	if store == nil {
		store = NewMemoryStore()
	}
	d.mu.Lock()
	defer d.mu.Unlock()
	if _, ok := d.parts[id]; ok {
		return ErrPartitionExists
	}
	p := &partition{
		id:       id,
		high:     NoPosition,
		store:    store,
		settled:  NoPosition,
		timeline: []cutover{{at: NoPosition, version: v0}},
		preds:    map[Version]Predicate{v0: pred},
		retired:  make(map[Version]bool),
		sessions: make(map[*Session]struct{}),
	}
	d.parts[id] = p
	d.order = append(d.order, id)
	return nil
}

// Partitions returns every registered partition in creation order.
func (d *Dispatcher) Partitions() []PartitionID {
	d.mu.RLock()
	defer d.mu.RUnlock()
	out := make([]PartitionID, len(d.order))
	copy(out, d.order)
	return out
}

// FilterAt returns the filter version that evaluates a position.
func (d *Dispatcher) FilterAt(id PartitionID, pos Position) (Version, error) {
	p, err := d.partition(id)
	if err != nil {
		return 0, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.versionAt(pos), nil
}

// Versions returns every installed filter version for a partition in ascending
// order.
func (d *Dispatcher) Versions(id PartitionID) ([]Version, error) {
	p, err := d.partition(id)
	if err != nil {
		return nil, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	out := make([]Version, 0, len(p.timeline))
	for _, c := range p.timeline {
		out = append(out, c.version)
	}
	return out, nil
}

// Append adds a message to the tail of a partition's log and returns its
// position.
func (d *Dispatcher) Append(id PartitionID, payload string) (Position, error) {
	p, err := d.partition(id)
	if err != nil {
		return NoPosition, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	p.high++
	p.msgs = append(p.msgs, Message{Position: p.high, Payload: payload})
	return p.high, nil
}

// AppendBatch appends several payloads and returns their positions.
func (d *Dispatcher) AppendBatch(id PartitionID, payloads ...string) ([]Position, error) {
	p, err := d.partition(id)
	if err != nil {
		return nil, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	out := make([]Position, len(payloads))
	for i, payload := range payloads {
		p.high++
		p.msgs = append(p.msgs, Message{Position: p.high, Payload: payload})
		out[i] = p.high
	}
	return out, nil
}

// InstallCutover declares that positions at or after at use newVersion.
// Positions before at keep the version already assigned to them, so a message
// read but not acknowledged before the cutover is re-delivered under the old
// filter. The cutover may lie beyond the currently delivered offset; it then
// takes effect when delivery reaches it.
func (d *Dispatcher) InstallCutover(id PartitionID, at Position, newVersion Version, pred Predicate) error {
	if at < 0 {
		return ErrInvalidCutover
	}
	if pred == nil {
		return ErrNilPredicate
	}
	p, err := d.partition(id)
	if err != nil {
		return err
	}
	p.mu.Lock()
	defer p.mu.Unlock()

	last := p.timeline[len(p.timeline)-1]
	if newVersion == last.version {
		return ErrVersionExists
	}
	if newVersion < last.version {
		return ErrVersionOrder
	}
	if _, exists := p.preds[newVersion]; exists {
		return ErrVersionExists
	}
	if p.retired[newVersion] {
		return ErrVersionExists
	}
	if at <= last.at {
		return ErrCutoverConflict
	}
	// A new version can never be installed below the durable boundary: those
	// positions are already evaluated under their original filters.
	b, err := p.boundary()
	if err != nil {
		return err
	}
	if at <= b {
		return ErrCutoverConflict
	}

	p.preds[newVersion] = pred
	idx := sort.Search(len(p.timeline), func(i int) bool { return p.timeline[i].at > at })
	p.timeline = append(p.timeline, cutover{})
	copy(p.timeline[idx+1:], p.timeline[idx:])
	p.timeline[idx] = cutover{at: at, version: newVersion}

	// Subscribers still attached keep their generation but must observe the
	// new timeline, so rewind them to their unacknowledged prefix.
	for s := range p.sessions {
		s.rewindLocked()
	}
	return nil
}

// Migrate fences the current owner of a partition. Existing subscriptions keep
// their connection but their generation and owner epoch become stale, so they
// can no longer move the durable boundary. New subscriptions are rejected until
// CompleteMigration. If newGeneration is greater than the current generation it
// is adopted, which forces any reconnecting subscriber that still claims the
// old generation to be refused. The boundary the outgoing owner had reached is
// frozen into a carry-over acknowledgement under the new identity, so real
// progress survives while later receipts from the superseded owner are ignored.
func (d *Dispatcher) Migrate(id PartitionID, newGeneration uint64) error {
	p, err := d.partition(id)
	if err != nil {
		return err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.migrating {
		return ErrMigrating
	}
	// Freeze the progress the outgoing owner achieved while its receipts are
	// still valid, then re-stamp it under the incoming owner's identity. This is
	// what survives the handoff, since receipts from the superseded owner are
	// otherwise ignored.
	progress, err := p.boundary()
	if err != nil {
		return err
	}
	p.migrating = true
	if newGeneration > p.generation {
		p.generation = newGeneration
	}
	p.epoch++
	if err := p.carryProgressLocked(progress); err != nil {
		return err
	}
	return nil
}

// CompleteMigration hands the partition to a new owner and makes it available
// for subscriptions again. The epoch assigned by Migrate stays authoritative
// even when no subscription is opened, so receipts written by the previous
// owner remain rejected. newGeneration may advance the generation further.
func (d *Dispatcher) CompleteMigration(id PartitionID, newGeneration uint64) error {
	p, err := d.partition(id)
	if err != nil {
		return err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if !p.migrating {
		return ErrNotMigrating
	}
	if newGeneration > p.generation {
		// Advancing the generation here would strand the carry-over receipt
		// written by Migrate, so re-freeze and re-stamp progress under the new
		// identity in one step.
		progress, err := p.boundary()
		if err != nil {
			return err
		}
		p.generation = newGeneration
		if err := p.carryProgressLocked(progress); err != nil {
			return err
		}
	}
	p.migrating = false
	return nil
}

// Generation returns the partition's current subscription generation.
func (d *Dispatcher) Generation(id PartitionID) (uint64, error) {
	p, err := d.partition(id)
	if err != nil {
		return 0, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.generation, nil
}

// Epoch returns the partition's current owner epoch.
func (d *Dispatcher) Epoch(id PartitionID) (uint64, error) {
	p, err := d.partition(id)
	if err != nil {
		return 0, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.epoch, nil
}

// Migrating reports whether a partition is temporarily unavailable because a
// migration is in progress.
func (d *Dispatcher) Migrating(id PartitionID) (bool, error) {
	p, err := d.partition(id)
	if err != nil {
		return false, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.migrating, nil
}

// HighWater returns the last appended position of a partition.
func (d *Dispatcher) HighWater(id PartitionID) (Position, error) {
	p, err := d.partition(id)
	if err != nil {
		return NoPosition, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.high, nil
}

// versionAt must be called with p.mu held.
func (p *partition) versionAt(pos Position) Version {
	idx := sort.Search(len(p.timeline), func(i int) bool { return p.timeline[i].at > pos })
	return p.timeline[idx-1].version
}

// matchesAt reports whether the payload at pos passes its applicable filter.
// It must be called with p.mu held. A released version has no predicate left;
// by the time a version is released every position it covered is already
// accounted for, so a released position is never deliverable.
func (p *partition) matchesAt(pos Position) bool {
	pred, ok := p.preds[p.versionAt(pos)]
	if !ok {
		return false
	}
	return pred(p.msgs[pos].Payload)
}
