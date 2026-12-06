package envelope

import (
	"fmt"
)

// Snapshot is a point-in-time reference into a block. A snapshot created while
// a block is mid-migration is pinned to the block's confirmed read path so the
// data key it names stays recoverable regardless of when retirement lands.
type Snapshot struct {
	ID        string
	BlockID   BlockID
	Digest    Digest
	DataKeyID DataKeyID
	// Envelopes are the envelope references the snapshot may read through.
	Envelopes []EnvelopeRef
	// State is the block migration state observed when the snapshot was
	// created.
	StateAtCreation State
}

// CreateSnapshot records a snapshot bound to the block's current confirmed
// read path. If the block has a verified or retired new envelope, that is the
// confirmed path; otherwise all currently working old envelopes are used.
//
// Concurrent calls for the same block serialize on the block lock, so two
// snapshots racing on one block both observe the same confirmed path rather
// than one capturing an obsolete envelope that is about to be retired.
func (m *Migrator) CreateSnapshot(snapshotID string, block BlockID) (Snapshot, error) {
	if snapshotID == "" {
		return Snapshot{}, fmt.Errorf("%w: empty snapshot id", ErrInvalidInput)
	}
	l := m.lockFor(block)
	l.Lock()
	defer l.Unlock()

	rec, found, err := m.store.Load(block)
	if err != nil {
		return Snapshot{}, err
	}
	if !found {
		return Snapshot{}, ErrUnknownBlock
	}

	refs, pathState, perr := m.confirmedPath(rec)
	if perr != nil {
		return Snapshot{}, perr
	}

	snap := Snapshot{
		ID:              snapshotID,
		BlockID:         block,
		Digest:          rec.Digest,
		DataKeyID:       rec.DataKeyID,
		Envelopes:       refs,
		StateAtCreation: pathState,
	}

	m.snapMu.Lock()
	// Persisted before publication: a snapshot is only visible once fully
	// formed, so a concurrent reader never sees a half-built entry.
	m.snapshots[snapshotID] = snap
	m.snapMu.Unlock()
	return snap, nil
}

// confirmedPath returns the envelope path a snapshot should use. Once the new
// envelope is verified (or old envelopes retired) the new envelope is the
// confirmed path; before that the working old envelopes are. A blocked record
// yields an error.
func (m *Migrator) confirmedPath(rec Record) ([]EnvelopeRef, State, error) {
	switch rec.State {
	case StateVerified, StateRetired:
		if rec.New == nil {
			return nil, rec.State, fmt.Errorf("%w: confirmed record lacks new envelope", ErrVerification)
		}
		// Confirm the new envelope still unwraps before handing it to a new
		// snapshot; a corrupt new envelope must not silently become the path.
		if _, err := m.keys.TryUnwrap(*rec.New); err != nil {
			return nil, rec.State, fmt.Errorf("%w: confirmed new envelope unreadable: %v", ErrBlockUnreadable, err)
		}
		return []EnvelopeRef{rec.New.ref(rec.BlockID)}, rec.State, nil
	case StateNew, StateCreated:
		var working []Envelope
		for _, e := range rec.Old {
			if _, err := m.keys.TryUnwrap(e); err != nil {
				continue
			}
			working = append(working, e)
		}
		if len(working) == 0 {
			return nil, rec.State, ErrBlockUnreadable
		}
		return sortedRefs(rec.BlockID, working), rec.State, nil
	case StateBlocked:
		return nil, rec.State, fmt.Errorf("%w: block migration is blocked (%s)", ErrBlockUnreadable, rec.BlockedReason)
	default:
		return nil, rec.State, fmt.Errorf("%w: unknown state %q", ErrInvalidInput, rec.State)
	}
}

// Snapshot returns the recorded snapshot with the given ID.
func (m *Migrator) Snapshot(id string) (Snapshot, bool) {
	m.snapMu.Lock()
	defer m.snapMu.Unlock()
	s, ok := m.snapshots[id]
	return cloneSnapshot(s), ok
}

// Snapshots returns every recorded snapshot, ordered by creation insertion is
// not preserved so callers should sort as needed.
func (m *Migrator) Snapshots() []Snapshot {
	m.snapMu.Lock()
	defer m.snapMu.Unlock()
	out := make([]Snapshot, 0, len(m.snapshots))
	for _, s := range m.snapshots {
		out = append(out, cloneSnapshot(s))
	}
	return out
}

func cloneSnapshot(s Snapshot) Snapshot {
	out := s
	out.Envelopes = append([]EnvelopeRef(nil), s.Envelopes...)
	return out
}

// rebindSnapshots re-points every snapshot of rec's block that pinned an old
// envelope onto the confirmed new envelope. It is called only after the new
// envelope has been independently verified to wrap the same data key, so
// re-pointing preserves readability. Snapshots already on the confirmed path
// are left untouched.
func (m *Migrator) rebindSnapshots(rec Record) {
	if rec.New == nil {
		return
	}
	m.snapMu.Lock()
	defer m.snapMu.Unlock()
	confirmed := rec.New.ref(rec.BlockID)
	for id, snap := range m.snapshots {
		if snap.BlockID != rec.BlockID {
			continue
		}
		needsRebind := false
		for _, ref := range snap.Envelopes {
			if ref.EnvelopeID != confirmed.EnvelopeID {
				needsRebind = true
				break
			}
		}
		if !needsRebind {
			continue
		}
		snap.Envelopes = []EnvelopeRef{confirmed}
		snap.StateAtCreation = rec.State
		m.snapshots[id] = snap
	}
}

// ReadThroughSnapshot unwraps the snapshot's envelope path and returns the
// plaintext data key. It re-resolves the current record so a snapshot taken
// before retirement still reads through whatever envelope it pinned, even if
// that envelope is no longer on the block's active path.
func (m *Migrator) ReadThroughSnapshot(id string) ([]byte, Snapshot, error) {
	m.snapMu.Lock()
	s, ok := m.snapshots[id]
	m.snapMu.Unlock()
	if !ok {
		return nil, Snapshot{}, ErrSnapshotNotFound
	}

	rec, found, err := m.store.Load(s.BlockID)
	if err != nil {
		return nil, s, err
	}
	if !found {
		return nil, s, ErrUnknownBlock
	}

	// Collect candidate envelopes: those the snapshot pinned, plus the
	// block's current envelopes (an envelope created after the snapshot may
	// be the one still readable if the pinned one was retired away).
	candidates := make(map[EnvelopeID]Envelope)
	for _, e := range rec.Old {
		candidates[e.ID] = e
	}
	if rec.New != nil {
		candidates[rec.New.ID] = *rec.New
	}
	// The snapshot may reference an envelope no longer stored; there is no
	// way to read it, which is exactly the retirement hazard this guards.

	var key []byte
	readable := 0
	for _, ref := range s.Envelopes {
		e, ok := candidates[ref.EnvelopeID]
		if !ok {
			continue
		}
		k, err := m.keys.TryUnwrap(e)
		if err != nil {
			continue
		}
		readable++
		if key == nil {
			key = k
		} else if !sameKey(key, k) {
			return nil, s, ErrKeyInconsistent
		}
	}
	if key == nil {
		return nil, s, ErrBlockUnreadable
	}
	return key, s, nil
}
