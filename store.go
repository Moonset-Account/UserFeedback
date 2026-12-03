package securepage

import (
	"errors"
	"fmt"
	"sort"
	"sync"
)

// DefaultPageSize is the fixed page length used when WithPageSize is absent.
const DefaultPageSize = 4096

// DefaultNumPages is the power-of-two leaf count used when WithNumPages is
// absent.
const DefaultNumPages = 16

// Options configures a Store.
type Options struct {
	PageSize int
	NumPages int
}

// Option changes Store options before opening or creating a store.
type Option func(*Options) error

// WithPageSize sets the exact fixed length of every page in bytes.
func WithPageSize(size int) Option {
	return func(o *Options) error {
		if size <= 0 {
			return fmt.Errorf("%w: page size must be positive", ErrInvalidPageSize)
		}
		o.PageSize = size
		return nil
	}
}

// WithNumPages sets the number of fixed pages. It must be a positive power of
// two because the integrity tree is a complete binary Merkle tree.
func WithNumPages(count int) Option {
	return func(o *Options) error {
		if count <= 0 || count&(count-1) != 0 {
			return fmt.Errorf("%w: %d", ErrInvalidTreeSize, count)
		}
		o.NumPages = count
		return nil
	}
}

func resolveOptions(options []Option) (Options, error) {
	cfg := Options{PageSize: DefaultPageSize, NumPages: DefaultNumPages}
	for _, option := range options {
		if option == nil {
			continue
		}
		if err := option(&cfg); err != nil {
			return Options{}, err
		}
	}
	return cfg, nil
}

// PageUpdate is one page write in a batch. Repeating the same Index in one
// batch is allowed; the last occurrence wins.
type PageUpdate struct {
	Index uint64
	Data  []byte
}

// Change describes one coalesced page write in a committed batch.
type Change struct {
	Index    uint64
	LeafHash Hash
	PageSlot uint64
}

// Commit is the durable result of a whole batch.
type Commit struct {
	Version uint64
	Root    Hash
	Changes []Change
}

// Store is a crash-safe, versioned collection of fixed-length pages backed by
// an atomic-slot Device.
type Store struct {
	device Device
	cfg    Options

	mu          sync.RWMutex
	current     *rootRecord
	versions    []uint64
	rootsByHash map[Hash]uint64
	closed      bool
}

// Open recovers a Store from device. If the device has no root slot zero, it
// formats a genesis version whose pages are all zero. Recovery selects the
// highest contiguous valid root record; pages referenced by older root
// records are never overwritten in place.
func Open(device Device, options ...Option) (*Store, error) {
	if device == nil {
		return nil, fmt.Errorf("securepage: nil device")
	}
	cfg, err := resolveOptions(options)
	if err != nil {
		return nil, err
	}

	s := &Store{
		device:      device,
		cfg:         cfg,
		rootsByHash: make(map[Hash]uint64),
	}

	var latest *rootRecord
	for slot := uint64(0); ; slot++ {
		frame, readErr := device.ReadRootSlot(slot)
		if readErr != nil {
			if isSlotNotFound(readErr) {
				break
			}
			return nil, readErr
		}

		record, decodeErr := decodeRootRecord(frame)
		if decodeErr != nil {
			if latest == nil {
				return nil, decodeErr
			}
			// A later slot is unreadable/invalid at a recovery boundary. The
			// previous complete root is the recoverable whole version.
			break
		}
		if validateErr := s.validateRootRecord(record, slot); validateErr != nil {
			if latest == nil {
				return nil, validateErr
			}
			break
		}

		latest = record
		s.versions = append(s.versions, record.Version)
		s.rootsByHash[record.Root] = record.Version
	}

	if latest == nil {
		latest, err = s.newGenesisRecord()
		if err != nil {
			return nil, err
		}
		frame, err := encodeRootRecord(latest)
		if err != nil {
			return nil, err
		}
		if err := device.WriteRootSlot(0, frame); err != nil {
			return nil, err
		}
		s.versions = append(s.versions, latest.Version)
		s.rootsByHash[latest.Root] = latest.Version
	}

	s.current = latest
	return s, nil
}

// Recover opens a device and performs crash recovery. It is an explicit
// semantic alias for Open: recovery scans committed root slots and selects the
// latest complete valid version.
func Recover(device Device, options ...Option) (*Store, error) {
	return Open(device, options...)
}

func isSlotNotFound(err error) bool {
	return errors.Is(err, ErrSlotNotFound)
}

func (s *Store) validateRootRecord(record *rootRecord, slot uint64) error {
	if record.Version != slot {
		return fmt.Errorf("%w: root slot %d contains version %d",
			ErrCorruptRootRecord, slot, record.Version)
	}
	if int(record.NumPages) != s.cfg.NumPages {
		return fmt.Errorf("%w: record has %d pages, store configured %d",
			ErrCorruptRootRecord, record.NumPages, s.cfg.NumPages)
	}
	if int(record.PageSize) != s.cfg.PageSize {
		return fmt.Errorf("%w: record page size %d, store configured %d",
			ErrCorruptRootRecord, record.PageSize, s.cfg.PageSize)
	}
	if MerkleRoot(record.LeafHashes) != record.Root {
		return fmt.Errorf("%w: recomputed Merkle root does not match record",
			ErrCorruptRootRecord)
	}
	return nil
}

func (s *Store) newGenesisRecord() (*rootRecord, error) {
	zeroPage := make([]byte, s.cfg.PageSize)
	leaves := make([]Hash, s.cfg.NumPages)
	for i := range leaves {
		leaves[i] = LeafHash(uint64(i), zeroPage)
	}
	return &rootRecord{
		Version:      0,
		NumPages:     uint64(s.cfg.NumPages),
		PageSize:     uint32(s.cfg.PageSize),
		Root:         MerkleRoot(leaves),
		NextPageSlot: 1,
		LeafHashes:   leaves,
		PageSlots:    make([]uint64, s.cfg.NumPages),
	}, nil
}

// PageSize returns the configured fixed page size.
func (s *Store) PageSize() int { return s.cfg.PageSize }

// NumPages returns the configured power-of-two leaf count.
func (s *Store) NumPages() int { return s.cfg.NumPages }

// CurrentVersion returns the version of the latest committed whole batch.
func (s *Store) CurrentVersion() uint64 {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.current.Version
}

// CurrentRoot returns the latest committed Merkle root.
func (s *Store) CurrentRoot() Hash {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.current.Root
}

// CommittedVersions returns all root versions found during recovery and all
// versions committed by this Store instance, in ascending order.
func (s *Store) CommittedVersions() []uint64 {
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make([]uint64, len(s.versions))
	copy(out, s.versions)
	return out
}

// ReadPage reads one page from the latest committed version. The returned
// slice is a copy and may be modified by the caller.
func (s *Store) ReadPage(index uint64) ([]byte, error) {
	s.mu.RLock()
	if s.closed {
		s.mu.RUnlock()
		return nil, ErrStoreClosed
	}
	if index >= uint64(s.cfg.NumPages) {
		s.mu.RUnlock()
		return nil, fmt.Errorf("%w: index %d", ErrPageIndexOutOfRange, index)
	}
	slot := s.current.PageSlots[index]
	pageSize := s.cfg.PageSize
	s.mu.RUnlock()

	return s.readPageSlot(slot, pageSize)
}

// ReadPageAtVersion reads one page from an immutable committed root version.
func (s *Store) ReadPageAtVersion(version uint64, index uint64) ([]byte, error) {
	record, err := s.loadRootRecord(version)
	if err != nil {
		return nil, err
	}
	if index >= record.NumPages {
		return nil, fmt.Errorf("%w: index %d", ErrPageIndexOutOfRange, index)
	}
	return s.readPageSlot(record.PageSlots[index], int(record.PageSize))
}

// ReadPageForRoot reads one page from the committed version whose root equals
// trustedRoot. A verifier can independently check the returned proof with that
// same root.
func (s *Store) ReadPageForRoot(trustedRoot Hash, index uint64) ([]byte, error) {
	version, err := s.VersionForRoot(trustedRoot)
	if err != nil {
		return nil, err
	}
	return s.ReadPageAtVersion(version, index)
}

func (s *Store) readPageSlot(slot uint64, pageSize int) ([]byte, error) {
	// Slot zero is the implicit all-zero genesis page. Later allocations start
	// at one and are never reused for a different committed version.
	if slot == 0 {
		return make([]byte, pageSize), nil
	}
	page, err := s.device.ReadPageSlot(slot)
	if err != nil {
		return nil, err
	}
	if len(page) != pageSize {
		return nil, fmt.Errorf("%w: page slot %d has length %d, want %d",
			ErrCorruptRootRecord, slot, len(page), pageSize)
	}
	return append(make([]byte, 0, len(page)), page...), nil
}

// VersionForRoot returns a committed version associated with root.
func (s *Store) VersionForRoot(root Hash) (uint64, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.closed {
		return 0, ErrStoreClosed
	}
	version, ok := s.rootsByHash[root]
	if !ok {
		return 0, fmt.Errorf("%w: %x", ErrRootNotFound, root)
	}
	return version, nil
}

// Proof returns a read proof for index against the latest committed root.
func (s *Store) Proof(index uint64) (*Proof, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.closed {
		return nil, ErrStoreClosed
	}
	if index >= uint64(s.cfg.NumPages) {
		return nil, fmt.Errorf("%w: index %d", ErrPageIndexOutOfRange, index)
	}
	proof, err := merkleProof(s.current.LeafHashes, index)
	if err != nil {
		return nil, err
	}
	proof.Version = s.current.Version
	proof.PageSize = s.cfg.PageSize
	return proof, nil
}

// ProofAtVersion returns a proof for an old committed root version. The root
// record and its page slots remain available after later batches.
func (s *Store) ProofAtVersion(version uint64, index uint64) (*Proof, error) {
	record, err := s.loadRootRecord(version)
	if err != nil {
		return nil, err
	}
	if index >= record.NumPages {
		return nil, fmt.Errorf("%w: index %d", ErrPageIndexOutOfRange, index)
	}
	proof, err := merkleProof(record.LeafHashes, index)
	if err != nil {
		return nil, err
	}
	proof.Version = record.Version
	proof.PageSize = int(record.PageSize)
	return proof, nil
}

// ProofForRoot returns a proof for the committed record with root. This lets a
// terminal answer a proof request from a verifier that retained an older root.
func (s *Store) ProofForRoot(root Hash, index uint64) (*Proof, error) {
	version, err := s.VersionForRoot(root)
	if err != nil {
		return nil, err
	}
	return s.ProofAtVersion(version, index)
}

func (s *Store) loadRootRecord(version uint64) (*rootRecord, error) {
	s.mu.RLock()
	if s.closed {
		s.mu.RUnlock()
		return nil, ErrStoreClosed
	}
	s.mu.RUnlock()

	frame, err := s.device.ReadRootSlot(version)
	if err != nil {
		return nil, err
	}
	record, err := decodeRootRecord(frame)
	if err != nil {
		return nil, err
	}
	if err := s.validateRootRecord(record, version); err != nil {
		return nil, err
	}
	return record, nil
}

// ApplyBatch atomically commits one logical batch. All input validation happens
// before any persistent write. Duplicate page indices are coalesced in input
// order, so the final occurrence for each index is the only page written.
//
// Durability order is:
//  1. one atomic page-slot write per distinct updated page, sorted by index;
//  2. one atomic root-slot write containing the complete new version.
//
// A power failure between these writes leaves the previous root as the only
// recoverable whole version. A failure after the root-slot write leaves the
// new version committed.
func (s *Store) ApplyBatch(updates []PageUpdate) (*Commit, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil, ErrStoreClosed
	}

	if len(updates) == 0 {
		return &Commit{Version: s.current.Version, Root: s.current.Root}, nil
	}

	// Validate and coalesce first. The map assignment follows input order;
	// replacing Data means the last update for an index wins.
	finalUpdates := make(map[uint64][]byte, len(updates))
	for _, update := range updates {
		if update.Index >= uint64(s.cfg.NumPages) {
			return nil, fmt.Errorf("%w: index %d", ErrPageIndexOutOfRange, update.Index)
		}
		if len(update.Data) != s.cfg.PageSize {
			return nil, fmt.Errorf("%w: page %d has %d bytes, want %d",
				ErrInvalidPageSize, update.Index, len(update.Data), s.cfg.PageSize)
		}
		finalUpdates[update.Index] = append(make([]byte, 0, len(update.Data)), update.Data...)
	}

	indices := make([]uint64, 0, len(finalUpdates))
	for index := range finalUpdates {
		indices = append(indices, index)
	}
	sort.Slice(indices, func(i, j int) bool { return indices[i] < indices[j] })

	current := s.current
	newLeaves := append([]Hash(nil), current.LeafHashes...)
	newPageSlots := append([]uint64(nil), current.PageSlots...)
	nextPageSlot := current.NextPageSlot
	changes := make([]Change, 0, len(indices))

	for _, index := range indices {
		page := finalUpdates[index]
		pageSlot := nextPageSlot
		nextPageSlot++

		if err := s.device.WritePageSlot(pageSlot, page); err != nil {
			return nil, err
		}

		leaf := LeafHash(index, page)
		newLeaves[index] = leaf
		newPageSlots[index] = pageSlot
		changes = append(changes, Change{
			Index:    index,
			LeafHash: leaf,
			PageSlot: pageSlot,
		})
	}

	newRoot := MerkleRoot(newLeaves)
	newRecord := &rootRecord{
		Version:      current.Version + 1,
		NumPages:     uint64(s.cfg.NumPages),
		PageSize:     uint32(s.cfg.PageSize),
		Root:         newRoot,
		NextPageSlot: nextPageSlot,
		LeafHashes:   newLeaves,
		PageSlots:    newPageSlots,
	}

	frame, err := encodeRootRecord(newRecord)
	if err != nil {
		return nil, err
	}
	if err := s.device.WriteRootSlot(newRecord.Version, frame); err != nil {
		// The page slots may already be durable as unreferenced orphans. The
		// committed root remains current until recovery reopens the device.
		return nil, err
	}

	s.current = newRecord
	s.versions = append(s.versions, newRecord.Version)
	s.rootsByHash[newRecord.Root] = newRecord.Version

	return &Commit{
		Version: newRecord.Version,
		Root:    newRoot,
		Changes: changes,
	}, nil
}

// Close closes the underlying device.
func (s *Store) Close() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil
	}
	s.closed = true
	return s.device.Close()
}
