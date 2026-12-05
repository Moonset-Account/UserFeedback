package pagemap

import (
	"context"
	"fmt"
	"sort"
	"sync"
)

// InitialState is the baseline mapping input used when a metadata directory is
// created for the first time: fixed logical sizes of objects and the fragment
// -> in-page byte interval mappings.
type InitialState struct {
	Sizes   map[ObjectID]uint64
	Extents []Extent
}

// Options configures a Store.
type Options struct {
	// Dir is the durable metadata directory (journal.log + root.json). It must
	// be a local filesystem path; tests pass t.TempDir().
	Dir string
	// PageSize is the physical page size in bytes. Defaults to 4096 when zero.
	// It is only used when bootstrapping a new directory; recovered roots carry
	// their own page size.
	PageSize uint64
	// Pages provides physical page bytes for reads. If nil, an empty
	// MemPageSpace is used (reads of mapped pages then fail until data is
	// loaded into the supplied space).
	Pages PageSpace
	// Allocator receives reclaimed whole pages. If nil, releases are tracked
	// but no-op'd.
	Allocator Allocator
	// Initial is the baseline mapping used only when Dir has no journal and no
	// root pointer.
	Initial *InitialState
	// Fault optionally injects interruptions at commit phases (tests/ops).
	Fault FaultHook
}

// Store is the versioned page-mapping library entry point. It is safe for
// concurrent use; commits are serialized and readers are immutable snapshots.
type Store struct {
	opts      Options
	j         *Journal
	pages     PageSpace
	allocator Allocator
	fault     FaultHook

	mu      sync.Mutex
	closed  bool
	current *Root
	roots   map[VersionID]*Root
	pins    map[VersionID]int
	// ledger maps a reclaimed/dropped page to its entry. Every page appears at
	// most once because root page sets only shrink under hole punching.
	ledger map[PageID]*ReclaimEntry
	// freed is the set of pages with a durable freed marker or a successful
	// in-process release.
	freed  map[PageID]struct{}
	nextID VersionID
	report RecoveryReport
}

// Open opens (or creates and bootstraps) the durable store in opts.Dir and
// runs recovery: replays the journal, selects the published root, rebuilds the
// reclaim ledger from the version chain and durable records, and completes
// any reclaim that is no longer blocked by pins (a fresh process has none).
func Open(ctx context.Context, opts Options) (*Store, error) {
	if opts.Dir == "" {
		return nil, fmt.Errorf("pagemap: Options.Dir is required")
	}
	if opts.PageSize == 0 {
		opts.PageSize = DefaultPageSize
	}
	pages := opts.Pages
	if pages == nil {
		pages = NewMemPageSpace(opts.PageSize)
	}
	alloc := opts.Allocator
	if alloc == nil {
		alloc = noopAllocator{}
	}
	j, err := OpenJournal(opts.Dir)
	if err != nil {
		return nil, err
	}
	s := &Store{
		opts:      opts,
		j:         j,
		pages:     pages,
		allocator: alloc,
		fault:     opts.Fault,
		roots:     make(map[VersionID]*Root),
		pins:      make(map[VersionID]int),
		ledger:    make(map[PageID]*ReclaimEntry),
		freed:     make(map[PageID]struct{}),
	}

	pointerID, pointerOK, err := j.ReadRootPointer()
	if err != nil {
		_ = j.Close()
		return nil, err
	}

	recs, rep, err := j.Replay()
	if err != nil {
		_ = j.Close()
		return nil, err
	}
	s.report = rep

	// Index every root frame, including unpublished candidates; the reachable
	// published chain is selected below.
	allRoots := make(map[VersionID]*Root)
	var maxID VersionID
	for _, rec := range recs {
		if rec.Type != "root" || rec.Root == nil {
			continue
		}
		r := rootFromDTO(rec.Root)
		allRoots[r.id] = r
		if r.id > maxID {
			maxID = r.id
		}
	}

	head := pointerID
	if !pointerOK {
		switch {
		case len(allRoots) > 0:
			// Crash in the tiny bootstrap window after the baseline root record
			// but before its pointer rename: complete publication of the newest
			// durable root so recovery lands on a complete version.
			head = maxID
			if err := j.WriteRootPointer(head); err != nil {
				_ = j.Close()
				return nil, err
			}
		case opts.Initial != nil:
			base, err := newBaselineRoot(opts.PageSize, opts.Initial)
			if err != nil {
				_ = j.Close()
				return nil, err
			}
			if err := j.AppendRoot(base); err != nil {
				_ = j.Close()
				return nil, err
			}
			if err := j.WriteRootPointer(base.id); err != nil {
				_ = j.Close()
				return nil, err
			}
			allRoots[base.id] = base
			head = base.id
			s.report.RootRecords++
		default:
			_ = j.Close()
			return nil, ErrInitialRequired
		}
	}

	headRoot, ok := allRoots[head]
	if !ok {
		_ = j.Close()
		return nil, fmt.Errorf("%w: published head %d has no root record", ErrRootPointer, head)
	}

	// Keep only roots reachable from the published head. Unpublished candidate
	// roots from an interrupted phase-A commit stay in the log but are not
	// part of any complete version readers can see.
	reachable := make(map[VersionID]*Root)
	for cur := headRoot; cur != nil; {
		reachable[cur.id] = cur
		if cur.parent == 0 {
			break
		}
		parent, ok := allRoots[cur.parent]
		if !ok {
			_ = j.Close()
			return nil, fmt.Errorf("pagemap: root %d references missing parent %d", cur.id, cur.parent)
		}
		cur = parent
	}
	s.roots = reachable
	s.current = headRoot
	s.nextID = maxID + 1
	if head >= s.nextID {
		s.nextID = head + 1
	}
	s.report.Head = head

	// Replay durable plan/freed markers.
	for _, rec := range recs {
		switch rec.Type {
		case "plan":
			if rec.Plan == nil {
				continue
			}
			for _, je := range rec.Plan.Entries {
				if _, exists := s.ledger[je.Page]; exists {
					continue
				}
				e := je.toEntry()
				s.ledger[je.Page] = &e
			}
		case "freed":
			if rec.Freed != nil {
				s.freed[rec.Freed.Page] = struct{}{}
			}
		}
	}

	// Reconstruct the reclaim list from the version chain; this fills entries
	// whose plan record was never written or was torn.
	for p, e := range chainDrops(s.roots, head) {
		if existing, ok := s.ledger[p]; ok {
			// Prefer chain-derived identity fields but keep durable extras.
			existing.DroppedAt = e.DroppedAt
			existing.FromVersion = e.FromVersion
			if len(existing.Users) == 0 {
				existing.Users = e.Users
			}
			if len(existing.OccupiedRanges) == 0 {
				existing.OccupiedRanges = e.OccupiedRanges
			}
		} else {
			eCopy := e
			s.ledger[p] = &eCopy
		}
	}
	for p := range s.freed {
		if e, ok := s.ledger[p]; ok {
			e.State = ReclaimReleased
		}
	}

	// Fresh process: no reader pins survive. Complete interrupted reclaims.
	if err := s.releaseDue(ctx); err != nil {
		// Recovery itself must not fail just because an external allocator
		// transiently errors; surface via report? Returning error is safer for
		// callers, but Open should still be usable. We return the error.
		_ = j.Close()
		return nil, err
	}
	return s, nil
}

// Recover re-reads the journal and reconciles the live store with durable
// state while preserving current reader pins. It is used after an injected
// in-process interruption or by operators that want to resync.
func (s *Store) Recover(ctx context.Context) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return ErrClosed
	}
	return s.reconcileLocked(ctx)
}

// reconcileLocked replays the log, rebuilds reachable roots and the ledger,
// preserving pins and the in-memory current selection (which must agree with
// the published pointer after a completed publish phase).
func (s *Store) reconcileLocked(ctx context.Context) error {
	recs, rep, err := s.j.Replay()
	if err != nil {
		return err
	}
	s.report = rep
	pointerID, pointerOK, err := s.j.ReadRootPointer()
	if err != nil {
		return err
	}
	allRoots := make(map[VersionID]*Root)
	var maxID VersionID
	for _, rec := range recs {
		if rec.Type == "root" && rec.Root != nil {
			r := rootFromDTO(rec.Root)
			allRoots[r.id] = r
			if r.id > maxID {
				maxID = r.id
			}
		}
	}
	head := s.current.id
	if pointerOK {
		head = pointerID
	}
	headRoot, ok := allRoots[head]
	if !ok {
		// Keep the live head if the log does not yet contain its record (should
		// not happen for a published root); otherwise report corruption.
		if _, live := s.roots[head]; !live {
			return fmt.Errorf("%w: head %d missing", ErrRootPointer, head)
		}
	} else {
		reachable := make(map[VersionID]*Root)
		for cur := headRoot; cur != nil; {
			reachable[cur.id] = cur
			if cur.parent == 0 {
				break
			}
			parent, ok := allRoots[cur.parent]
			if !ok {
				return fmt.Errorf("pagemap: root %d missing parent %d", cur.id, cur.parent)
			}
			cur = parent
		}
		s.roots = reachable
		s.current = headRoot
	}
	if maxID >= s.nextID {
		s.nextID = maxID + 1
	}
	s.report.Head = head

	for _, rec := range recs {
		if rec.Type == "plan" && rec.Plan != nil {
			for _, je := range rec.Plan.Entries {
				if _, exists := s.ledger[je.Page]; !exists {
					e := je.toEntry()
					s.ledger[je.Page] = &e
				}
			}
		} else if rec.Type == "freed" && rec.Freed != nil {
			s.freed[rec.Freed.Page] = struct{}{}
		}
	}
	for p, e := range chainDrops(s.roots, head) {
		if existing, ok := s.ledger[p]; ok {
			existing.DroppedAt = e.DroppedAt
			existing.FromVersion = e.FromVersion
		} else {
			eCopy := e
			s.ledger[p] = &eCopy
		}
	}
	for p := range s.freed {
		if e, ok := s.ledger[p]; ok {
			e.State = ReclaimReleased
		}
	}
	return s.releaseDueLocked(ctx)
}

// Version returns the currently published root version id.
func (s *Store) Version() VersionID {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.current == nil {
		return 0
	}
	return s.current.id
}

// Versions returns all root versions reachable from the published head,
// ascending.
func (s *Store) Versions() []VersionID {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := make([]VersionID, 0, len(s.roots))
	for id := range s.roots {
		out = append(out, id)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

// RecoveryReport returns a copy of the last replay report.
func (s *Store) RecoveryReport() RecoveryReport {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.report
}

// CurrentReader pins and returns a read interface for the newest published
// version. The caller must Close it.
func (s *Store) CurrentReader() (*Reader, error) {
	s.mu.Lock()
	id := s.current.id
	s.mu.Unlock()
	return s.acquireReader(id)
}

// Reader pins and returns a read interface for a specific committed version.
// The caller must Close it. A version whose reclaimable pages were already
// returned may still be opened; reads of those pages then fail with
// ErrPageReclaimed unless the version was pinned before reclamation.
func (s *Store) Reader(version VersionID) (*Reader, error) {
	return s.acquireReader(version)
}

func (s *Store) acquireReader(id VersionID) (*Reader, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil, ErrClosed
	}
	r, ok := s.roots[id]
	if !ok {
		return nil, fmt.Errorf("%w: %d", ErrUnknownVersion, id)
	}
	s.pins[id]++
	return &Reader{store: s, root: r}, nil
}

// releaseReader drops one pin and runs reclaim for pages that became unblocked.
func (s *Store) releaseReader(r *Reader) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		// Store is closing; just drop the pin bookkeeping.
		if s.pins[r.root.id] > 0 {
			s.pins[r.root.id]--
		}
		return nil
	}
	if s.pins[r.root.id] > 0 {
		s.pins[r.root.id]--
		if s.pins[r.root.id] == 0 {
			delete(s.pins, r.root.id)
		}
	}
	return s.releaseDueLocked(context.Background())
}

// pageReleased reports whether p is in the ledger and already returned. Used by
// the read path guard.
func (s *Store) pageReleased(p PageID) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	e, ok := s.ledger[p]
	return ok && e.State == ReclaimReleased
}

// ReclaimList returns a snapshot of the full reclamation list with current
// states and blocking version ids.
func (s *Store) ReclaimList() []ReclaimEntry {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.snapshotLedgerLocked()
}

func (s *Store) snapshotLedgerLocked() []ReclaimEntry {
	pages := make([]PageID, 0, len(s.ledger))
	for p := range s.ledger {
		pages = append(pages, p)
	}
	sort.Slice(pages, func(i, j int) bool { return pages[i] < pages[j] })
	out := make([]ReclaimEntry, 0, len(pages))
	for _, p := range pages {
		e := *s.ledger[p]
		if e.State != ReclaimReleased {
			blocking := s.blockingVersionsLocked(p)
			if len(blocking) > 0 {
				e.State = ReclaimBlocked
				e.BlockingVersions = blocking
			} else {
				e.State = ReclaimPending
				e.BlockingVersions = nil
			}
		} else {
			e.BlockingVersions = nil
		}
		// Clone slices so callers cannot mutate ledger state.
		if e.Users != nil {
			e.Users = append([]ObjectID(nil), e.Users...)
		}
		if e.OccupiedRanges != nil {
			e.OccupiedRanges = append([]PhysicalRange(nil), e.OccupiedRanges...)
		}
		if e.BlockingVersions != nil {
			e.BlockingVersions = append([]VersionID(nil), e.BlockingVersions...)
		}
		out = append(out, e)
	}
	return out
}

// blockingVersionsLocked returns the sorted pinned versions whose snapshots
// still reference page p. The caller holds s.mu.
func (s *Store) blockingVersionsLocked(p PageID) []VersionID {
	var blocking []VersionID
	for id, count := range s.pins {
		if count <= 0 {
			continue
		}
		if r, ok := s.roots[id]; ok && r.referencesPage(p) {
			blocking = append(blocking, id)
		}
	}
	sort.Slice(blocking, func(i, j int) bool { return blocking[i] < blocking[j] })
	return blocking
}

// PunchHoles applies a batch of hole intervals atomically as one new version:
//
//  1. write the new root mapping record to the journal (durable mapping write);
//  2. atomically publish the root pointer (new root becomes current);
//  3. persist the reclaim list and return all pages that no pin blocks to the
//     allocator (old pages reclamation).
//
// A FaultHook may interrupt any step; durable state on disk plus Recover/Open
// always yields one complete version.
func (s *Store) PunchHoles(ctx context.Context, holes []Hole) (*CommitResult, error) {
	if len(holes) == 0 {
		return nil, fmt.Errorf("%w: no holes", ErrInvalidHole)
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}

	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil, ErrClosed
	}

	parent := s.current
	newRoot, err := applyHoles(parent, holes)
	if err != nil {
		return nil, err
	}
	id := s.nextID
	s.nextID++
	newRoot.id = id
	newRoot.parent = parent.id

	// Phase 1: write new mapping durably.
	if err := s.j.AppendRoot(newRoot); err != nil {
		return nil, err
	}
	if s.fault != nil {
		if err := s.fault(FaultAfterMappingWrite, FaultInfo{Version: id}); err != nil {
			return nil, err
		}
	}

	// Phase 2: publish root atomically.
	if err := s.j.WriteRootPointer(id); err != nil {
		return nil, err
	}
	s.roots[id] = newRoot
	s.current = newRoot
	if s.fault != nil {
		if err := s.fault(FaultAfterRootPublish, FaultInfo{Version: id}); err != nil {
			return nil, err
		}
	}

	// Phase 3a: build and persist the reclamation list for this edge.
	dropped := dropEntries(parent, newRoot)
	for i := range dropped {
		e := dropped[i]
		s.ledger[e.Page] = &e
	}
	if len(dropped) > 0 {
		if err := s.j.AppendPlan(id, dropped); err != nil {
			return nil, err
		}
	}
	if s.fault != nil {
		if err := s.fault(FaultAfterReclaimPlan, FaultInfo{Version: id, Reclaim: dropped}); err != nil {
			return nil, err
		}
	}

	// Phase 3b: return unblocked pages to the allocator.
	if err := s.releaseDueLocked(ctx); err != nil {
		return nil, err
	}

	return &CommitResult{Version: id, Reclaim: s.entriesForVersionLocked(id)}, nil
}

// entriesForVersionLocked returns snapshot entries whose DroppedAt equals v.
func (s *Store) entriesForVersionLocked(v VersionID) []ReclaimEntry {
	var out []ReclaimEntry
	for _, e := range s.snapshotLedgerLocked() {
		if e.DroppedAt == v {
			out = append(out, e)
		}
	}
	if out == nil {
		out = []ReclaimEntry{}
	}
	return out
}

// releaseDue (re)evaluates the ledger and releases every page that is not
// already freed and not blocked by a pinned referencing version.
func (s *Store) releaseDue(ctx context.Context) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.releaseDueLocked(ctx)
}

// releaseDueLocked must be called with s.mu held.
func (s *Store) releaseDueLocked(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	pages := make([]PageID, 0, len(s.ledger))
	for p := range s.ledger {
		if _, done := s.freed[p]; done {
			continue
		}
		pages = append(pages, p)
	}
	sort.Slice(pages, func(i, j int) bool { return pages[i] < pages[j] })

	for _, p := range pages {
		e := s.ledger[p]
		blocking := s.blockingVersionsLocked(p)
		if len(blocking) > 0 {
			e.State = ReclaimBlocked
			e.BlockingVersions = blocking
			continue
		}
		// No pinned old version references the page and the published root does
		// not reference it (it is in the drop ledger). Hand it to the allocator.
		if err := s.allocator.Release([]PageID{p}); err != nil {
			return fmt.Errorf("pagemap: release page %d: %w", p, err)
		}
		if err := s.j.AppendFreed(p, e.DroppedAt); err != nil {
			// The allocator release may already have happened; recovery retries
			// idempotently. Surface the durability error.
			return err
		}
		s.freed[p] = struct{}{}
		e.State = ReclaimReleased
		e.BlockingVersions = nil
		if s.fault != nil {
			if err := s.fault(FaultAfterPageReleased, FaultInfo{
				Version: e.DroppedAt, Page: p,
			}); err != nil {
				return err
			}
		}
	}
	return nil
}

// Close closes the journal. Readers should be closed before the store; after
// Close most operations return ErrClosed.
func (s *Store) Close() error {
	s.mu.Lock()
	if s.closed {
		s.mu.Unlock()
		return nil
	}
	s.closed = true
	j := s.j
	s.mu.Unlock()
	return j.Close()
}

// toEntry converts a durable plan entry into a runtime ledger entry.
func (je journalEntry) toEntry() ReclaimEntry {
	return ReclaimEntry{
		Page:           je.Page,
		DroppedAt:      je.DroppedAt,
		FromVersion:    je.FromVersion,
		Users:          append([]ObjectID(nil), je.Users...),
		OccupiedRanges: append([]PhysicalRange(nil), je.OccupiedRanges...),
		State:          ReclaimPending,
	}
}
