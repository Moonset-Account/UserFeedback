package caplru

import (
	"fmt"
	"sync"
)

// Correction amends the byte size of an earlier access in the base version.
//
// Target selection:
//
//   - If ID is non-empty, the correction targets the event carrying that
//     stable ID anywhere in the base version's effective sequence.
//   - Otherwise Index is the zero-based position of the target access in
//     the base version's effective sequence (the sequence visible when
//     the batch is applied).
//
// Corrections only affect the new child version; the parent version and all
// its saved analysis results remain untouched and queryable.
type Correction struct {
	ID    string
	Index int
	Size  int64
}

// Batch is one incremental ingest unit. Events are new accesses appended to
// the base sequence; Corrections amend sizes of previous accesses. Either
// slice may be empty.
type Batch struct {
	Events      []Event
	Corrections []Correction
}

// Version is an immutable, named analysis snapshot of one effective
// access sequence inside a Library. A Version owns its sequence and lazily
// memoizes its partition report. Multiple versions form a branch tree:
// ApplyFrom creates a child from any saved version without moving the
// library head.
type Version struct {
	id       int64
	parentID int64
	domain   Domain
	seq      []Event // never mutated after publication

	once   sync.Once
	report *Report
	err    error
}

// ID returns the library-unique version identifier (0 is the empty root).
func (v *Version) ID() int64 { return v.id }

// ParentID returns the parent version ID (0 for the root).
func (v *Version) ParentID() int64 { return v.parentID }

// Domain returns the capacity domain used for this version's analysis.
func (v *Version) Domain() Domain { return v.domain }

// Sequence returns a defensive copy of the version's effective event
// sequence (corrections applied, batch events appended).
func (v *Version) Sequence() []Event {
	return append([]Event(nil), v.seq...)
}

// Partition returns the minimal constant-signature partition for this
// version. The result is computed once and memoized; Version is safe for
// concurrent use.
func (v *Version) Partition() (*Report, error) {
	v.once.Do(func() {
		v.report, v.err = Analyze(v.seq, v.domain)
	})
	return v.report, v.err
}

// Query answers a point query at capacity for this (possibly old or
// branched) version.
func (v *Version) Query(capacity int64) (Signature, error) {
	rep, err := v.Partition()
	if err != nil {
		return Signature{}, err
	}
	return rep.Query(capacity)
}

// Library is the incremental, versioned entry point of the analysis
// service. It keeps every created version alive so old versions can still
// answer point queries after newer batches or branches are created.
//
// Typical linear workflow:
//
//	lib := caplru.NewLibrary()
//	v1, _ := lib.Apply(caplru.Batch{Events: batch1})
//	v2, _ := lib.Apply(caplru.Batch{Corrections: ..., Events: batch2})
//	sig, _ := v1.Query(12345) // old version still answers
//
// Branching workflow:
//
//	branch, _ := lib.ApplyFrom(v1, caplru.Batch{Events: trialBatch})
//	// v1 and the current head are unchanged.
type Library struct {
	mu          sync.Mutex
	domain      Domain
	root        *Version
	head        *Version
	versions    map[int64]*Version
	nextVersion int64
	nextEventID int64
}

// NewLibrary creates a versioned library over the default domain [1,2^40].
func NewLibrary() *Library {
	d := DefaultDomain()
	l := &Library{
		domain:   d,
		versions: map[int64]*Version{},
	}
	l.root = &Version{id: 0, domain: d}
	l.head = l.root
	l.versions[0] = l.root
	return l
}

// NewLibraryWithDomain creates a versioned library over a custom domain
// (useful for small exhaustive verification; production use NewLibrary).
func NewLibraryWithDomain(domain Domain) (*Library, error) {
	if err := domain.Validate(); err != nil {
		return nil, err
	}
	l := NewLibrary()
	l.domain = domain
	l.root.domain = domain
	return l, nil
}

// Domain returns the library's analysis domain.
func (l *Library) Domain() Domain {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.domain
}

// Head returns the current linear head version (the root before any Apply).
func (l *Library) Head() *Version {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.head
}

// Root returns the empty initial version.
func (l *Library) Root() *Version {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.root
}

// Version looks up a previously created version by ID. All versions ever
// created through the library remain available.
func (l *Library) Version(id int64) (*Version, bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	v, ok := l.versions[id]
	return v, ok
}

// Apply applies a batch to the current head, creates a new version and
// advances the head to it. The previous head stays saved and queryable.
func (l *Library) Apply(batch Batch) (*Version, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	v, err := l.applyLocked(l.head, batch)
	if err != nil {
		return nil, err
	}
	l.head = v
	return v, nil
}

// ApplyFrom branches from parent (nil selects the root) by applying batch.
// Neither parent nor the current head is modified; the returned version is
// a new branch node registered in the library and immediately queryable.
func (l *Library) ApplyFrom(parent *Version, batch Batch) (*Version, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if parent == nil {
		parent = l.root
	}
	if got, ok := l.versions[parent.id]; !ok || got != parent {
		return nil, fmt.Errorf("caplru: unknown or foreign parent version id %d", parent.id)
	}
	if parent.domain != l.domain {
		return nil, fmt.Errorf("caplru: parent version domain %+v does not match library domain %+v", parent.domain, l.domain)
	}
	return l.applyLocked(parent, batch)
}

// applyLocked materializes the child sequence, validates the batch and
// registers the new version. Caller holds l.mu.
func (l *Library) applyLocked(parent *Version, batch Batch) (*Version, error) {
	seq := make([]Event, len(parent.seq))
	copy(seq, parent.seq)

	// Apply size corrections to the parent's effective sequence.
	for ci, cor := range batch.Corrections {
		if cor.Size < 0 {
			return nil, fmt.Errorf("caplru: correction %d has negative size %d", ci, cor.Size)
		}
		idx := -1
		if cor.ID != "" {
			for i := range seq {
				if seq[i].ID == cor.ID {
					idx = i
					break
				}
			}
			if idx < 0 {
				return nil, fmt.Errorf("caplru: correction %d references unknown event ID %q", ci, cor.ID)
			}
		} else {
			idx = cor.Index
			if idx < 0 || idx >= len(seq) {
				return nil, fmt.Errorf(
					"caplru: correction %d index %d out of range; base version has %d events",
					ci, cor.Index, len(seq))
			}
		}
		seq[idx].Size = cor.Size
	}

	// Index existing explicit IDs so duplicate identities are rejected.
	seenIDs := make(map[string]struct{}, len(seq)+len(batch.Events))
	for _, e := range seq {
		if e.ID != "" {
			seenIDs[e.ID] = struct{}{}
		}
	}

	added := make([]Event, len(batch.Events))
	for i, e := range batch.Events {
		if e.Key == "" {
			return nil, fmt.Errorf("caplru: batch event %d has an empty key", i)
		}
		if e.Size < 0 {
			return nil, fmt.Errorf("caplru: batch event %d (key %q) has negative size %d", i, e.Key, e.Size)
		}
		if e.ID == "" {
			l.nextEventID++
			e.ID = fmt.Sprintf("ev-%d", l.nextEventID)
		} else if _, dup := seenIDs[e.ID]; dup {
			return nil, fmt.Errorf("caplru: duplicate event ID %q in version sequence", e.ID)
		}
		seenIDs[e.ID] = struct{}{}
		added[i] = e
	}

	seq = append(seq, added...)

	l.nextVersion++
	v := &Version{
		id:       l.nextVersion,
		parentID: parent.id,
		domain:   l.domain,
		seq:      seq,
	}
	l.versions[v.id] = v
	return v, nil
}
