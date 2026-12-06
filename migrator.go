package envelope

import (
	"crypto/sha256"
	"fmt"
	"sync"
)

// Input is everything the state machine needs to start migrating one block.
type Input struct {
	// BlockID identifies the data block.
	BlockID BlockID
	// Digest is the SHA-256 of the block's ciphertext. It must never change.
	Digest Digest
	// DataKeyID names the data key that encrypts the block.
	DataKeyID DataKeyID
	// OldMaster is the master key currently wrapping the data key.
	OldMaster MasterKeyID
	// OldEnvelopes is the current set of envelopes, each possibly readable.
	OldEnvelopes []Envelope
	// NewMaster is the master key the block should migrate to.
	NewMaster MasterKeyID
	// Ciphertext optionally supplies the block ciphertext. When non-nil the
	// engine verifies Digest matches it at Begin.
	Ciphertext []byte
}

func (in Input) validate() error {
	if in.BlockID == "" {
		return fmt.Errorf("%w: empty block id", ErrInvalidInput)
	}
	if in.DataKeyID == "" {
		return fmt.Errorf("%w: empty data key id", ErrInvalidInput)
	}
	if in.OldMaster == "" || in.NewMaster == "" {
		return fmt.Errorf("%w: empty master key id", ErrInvalidInput)
	}
	if in.OldMaster == in.NewMaster {
		return fmt.Errorf("%w: old and new master key are the same", ErrInvalidInput)
	}
	if len(in.OldEnvelopes) == 0 {
		return fmt.Errorf("%w: no old envelopes supplied", ErrInvalidInput)
	}
	seen := make(map[EnvelopeID]struct{}, len(in.OldEnvelopes))
	for _, e := range in.OldEnvelopes {
		if e.ID == "" {
			return fmt.Errorf("%w: dirty envelope id", ErrInvalidInput)
		}
		if _, dup := seen[e.ID]; dup {
			return fmt.Errorf("%w: duplicate envelope id %q", ErrInvalidInput, e.ID)
		}
		seen[e.ID] = struct{}{}
		if e.DataKeyID != in.DataKeyID {
			return fmt.Errorf("%w: envelope %q wraps data key %q, want %q",
				ErrInvalidInput, e.ID, e.DataKeyID, in.DataKeyID)
		}
		if e.MasterKeyID != in.OldMaster {
			return fmt.Errorf("%w: envelope %q bound to master %q, want %q",
				ErrInvalidInput, e.ID, e.MasterKeyID, in.OldMaster)
		}
		// Only blank the plaintext data key; Wrapped is opaque material.
	}
	return nil
}

// StepOutcome names what one Advance call accomplished.
type StepOutcome string

const (
	OutcomeTrial        StepOutcome = "trial-unwrap"
	OutcomeCreated      StepOutcome = "created-new-envelope"
	OutcomeVerified     StepOutcome = "verified-new-envelope"
	OutcomeRetired      StepOutcome = "retired-old-envelopes"
	OutcomeAlreadyDone  StepOutcome = "already-retired"
	OutcomeBlocked      StepOutcome = "blocked"
	OutcomeVerifyFailed StepOutcome = "verify-failed"
	OutcomeCorruptNoted StepOutcome = "corrupt-envelope-noted"
)

// StepResult is the report from a single Advance call.
type StepResult struct {
	BlockID BlockID
	State   State
	Outcome StepOutcome

	// DataKeyReachable is true when at least one envelope could be unwrapped.
	DataKeyReachable bool
	// WorkingEnvelopes lists envelopes that unwrapped successfully.
	WorkingEnvelopes []EnvelopeRef
	// CorruptEnvelopes lists envelopes that failed to unwrap. It is set even
	// when other paths keep the block readable.
	CorruptEnvelopes []EnvelopeRef
	// Reason is a human-readable summary, and the persisted blocker reason
	// when the state is blocked.
	Reason string

	// Err is the sentinel describing why the step stopped, nil on progress.
	Err error
}

func (r StepResult) ok() bool {
	switch r.Outcome {
	case OutcomeTrial, OutcomeCreated, OutcomeVerified, OutcomeRetired,
		OutcomeAlreadyDone, OutcomeCorruptNoted:
		return true
	default:
		return false
	}
}

// Migrator drives per-block migrations. It is safe for concurrent use; work
// on a single block is serialized by that block's lock.
type Migrator struct {
	keys  KeyModule
	store Store

	mu    sync.Mutex
	locks map[BlockID]*sync.Mutex

	snapMu    sync.Mutex
	snapshots map[string]Snapshot
}

// New returns a Migrator backed by keys and store.
func New(keys KeyModule, store Store) *Migrator {
	return &Migrator{
		keys:      keys,
		store:     store,
		locks:     make(map[BlockID]*sync.Mutex),
		snapshots: make(map[string]Snapshot),
	}
}

func (m *Migrator) lockFor(block BlockID) *sync.Mutex {
	m.mu.Lock()
	defer m.mu.Unlock()
	l, ok := m.locks[block]
	if !ok {
		l = &sync.Mutex{}
		m.locks[block] = l
	}
	return l
}

// Begin persists the initial migration record for a block. It is idempotent:
// calling it again with equal input on a non-terminal record is a no-op, and
// calling it with conflicting input returns ErrInputConflict. Beginning an
// already-retired block is a no-op success.
func (m *Migrator) Begin(in Input) error {
	if err := in.validate(); err != nil {
		return err
	}
	if in.Ciphertext != nil {
		got := DigestOf(in.Ciphertext)
		if got != in.Digest {
			return fmt.Errorf("%w: supplied ciphertext hashes to %x, input fixed %x",
				ErrDigestMismatch, got[:6], in.Digest[:6])
		}
	}

	l := m.lockFor(in.BlockID)
	l.Lock()
	defer l.Unlock()

	existing, found, err := m.store.Load(in.BlockID)
	if err != nil {
		return err
	}
	if found {
		// Records are compared on the fields that must stay stable. A restart
		// legitimately re-supplies the same input; a divergent one does not.
		if existing.Digest != in.Digest ||
			existing.DataKeyID != in.DataKeyID ||
			existing.OldMaster != in.OldMaster ||
			existing.NewMaster != in.NewMaster {
			return fmt.Errorf("%w: block %q already began with a different digest or key ids",
				ErrInputConflict, in.BlockID)
		}
		// Keep the persisted record, including any progress already made.
		return nil
	}

	rec := Record{
		BlockID:   in.BlockID,
		Digest:    in.Digest,
		DataKeyID: in.DataKeyID,
		OldMaster: in.OldMaster,
		NewMaster: in.NewMaster,
		State:     StateNew,
		Old:       cloneEnvelopes(in.OldEnvelopes),
		Revision:  1,
	}
	return m.store.Save(rec)
}

func cloneEnvelopes(in []Envelope) []Envelope {
	out := make([]Envelope, len(in))
	for i, e := range in {
		out[i] = e.clone()
	}
	return out
}

// Advance performs exactly one persisted phase of a block's migration.
//
// The returned StepResult reports what happened, including whether the data
// key is reachable through any envelope and which envelopes are corrupt. When
// the state is blocked, StepResult.Err explains whether the block is entirely
// unreadable or merely cannot advance while old masters still protect it.
func (m *Migrator) Advance(block BlockID) (StepResult, error) {
	l := m.lockFor(block)
	l.Lock()
	defer l.Unlock()
	return m.advanceLocked(block)
}

func (m *Migrator) advanceLocked(block BlockID) (StepResult, error) {
	rec, found, err := m.store.Load(block)
	if err != nil {
		return StepResult{}, err
	}
	if !found {
		return StepResult{BlockID: block, Err: ErrUnknownBlock}, ErrUnknownBlock
	}
	return m.advanceRecord(rec)
}

func (m *Migrator) advanceRecord(rec Record) (StepResult, error) {
	switch rec.State {
	case StateNew:
		return m.trial(rec)
	case StateCreated:
		return m.verify(rec)
	case StateVerified:
		return m.retire(rec)
	case StateRetired:
		return StepResult{
			BlockID: rec.BlockID, State: StateRetired, Outcome: OutcomeAlreadyDone,
			DataKeyReachable: true, Reason: "already retired",
		}, nil
	case StateBlocked:
		// Re-probe the retained envelopes so the report distinguishes a block
		// that is wholly unreadable from one that still has a readable path
		// (the latter only being blocked because working envelopes disagree).
		res := StepResult{
			BlockID: rec.BlockID, State: StateBlocked, Outcome: OutcomeBlocked,
			Reason: rec.BlockedReason,
			Err:    ErrBlockUnreadable,
		}
		for _, e := range rec.Old {
			if _, err := m.keys.TryUnwrap(e); err != nil {
				res.CorruptEnvelopes = append(res.CorruptEnvelopes, e.ref(rec.BlockID))
				continue
			}
			res.WorkingEnvelopes = append(res.WorkingEnvelopes, e.ref(rec.BlockID))
		}
		res.DataKeyReachable = len(res.WorkingEnvelopes) > 0
		if rec.BlockedReason == errKeyInconsistentText {
			res.Err = ErrKeyInconsistent
		}
		return res, res.Err
	default:
		return StepResult{BlockID: rec.BlockID, Err: fmt.Errorf("%w: unknown state %q", ErrInvalidInput, rec.State)}, nil
	}
}

const errKeyInconsistentText = "working envelopes disagree on the data key"

// trial unwraps the old envelope set. It blocks the record when no envelope
// yields the data key, or when two working envelopes yield different keys.
// Corrupted envelopes are recorded but do not block as long as another path
// remains readable.
func (m *Migrator) trial(rec Record) (StepResult, error) {
	res := StepResult{BlockID: rec.BlockID, Outcome: OutcomeTrial}

	var canonical []byte
	var canonicalRef EnvelopeRef
	for _, e := range rec.Old {
		key, err := m.keys.TryUnwrap(e)
		if err != nil {
			res.CorruptEnvelopes = append(res.CorruptEnvelopes, e.ref(rec.BlockID))
			continue
		}
		res.WorkingEnvelopes = append(res.WorkingEnvelopes, e.ref(rec.BlockID))
		if canonical == nil {
			canonical = key
			canonicalRef = e.ref(rec.BlockID)
			continue
		}
		if !sameKey(canonical, key) {
			rec.State = StateBlocked
			rec.BlockedReason = errKeyInconsistentText
			rec.Revision++
			if err := m.store.Save(rec); err != nil {
				return StepResult{}, err
			}
			res.State = StateBlocked
			res.Outcome = OutcomeBlocked
			res.DataKeyReachable = true
			res.Reason = errKeyInconsistentText
			res.Err = ErrKeyInconsistent
			return res, ErrKeyInconsistent
		}
	}

	if canonical == nil {
		reason := "no old envelope could be unwrapped; block unreadable"
		rec.State = StateBlocked
		rec.BlockedReason = reason
		rec.Revision++
		if err := m.store.Save(rec); err != nil {
			return StepResult{}, err
		}
		res.State = StateBlocked
		res.Outcome = OutcomeBlocked
		res.DataKeyReachable = false
		res.Reason = reason
		res.Err = ErrBlockUnreadable
		return res, ErrBlockUnreadable
	}

	// The data key is reachable. Fix its fingerprint so later independent
	// verification survives a restart without re-reading old envelopes.
	fp := sha256.Sum256(canonical)
	rec.DataKeyFingerprint = Digest(fp)

	env, err := m.keys.Wrap(rec.NewMaster, rec.DataKeyID, canonical)
	if err != nil {
		// Do not advance; the record keeps StateNew so a retry re-tries the
		// wrap. Report the reachable paths we observed.
		res.State = rec.State
		res.DataKeyReachable = true
		res.Reason = fmt.Sprintf("wrapping under new master failed: %v", err)
		res.Err = err
		return res, err
	}
	if env.ID == "" {
		env.ID = EnvelopeID(fmt.Sprintf("%s->%s:%s", rec.BlockID, rec.NewMaster, rec.DataKeyID))
	}
	env.DataKeyID = rec.DataKeyID
	env.MasterKeyID = rec.NewMaster
	rec.New = &env
	rec.State = StateCreated
	rec.Revision++
	if err := m.store.Save(rec); err != nil {
		return StepResult{}, err
	}

	res.State = StateCreated
	res.DataKeyReachable = true
	if len(res.CorruptEnvelopes) > 0 {
		res.Outcome = OutcomeCorruptNoted
		res.Reason = fmt.Sprintf("new envelope wrapped under %q; %d old envelope(s) corrupt, block still readable via %s",
			rec.NewMaster, len(res.CorruptEnvelopes), canonicalRef)
	} else {
		res.Outcome = OutcomeCreated
		res.Reason = fmt.Sprintf("new envelope wrapped under %q", rec.NewMaster)
	}
	return res, nil
}

// verify re-reads the persisted record through the Store and unwraps the new
// envelope from that independent copy. Only an exact match against the
// fingerprint fixed at trial allows retirement.
func (m *Migrator) verify(rec Record) (StepResult, error) {
	res := StepResult{BlockID: rec.BlockID, State: StateCreated, Outcome: OutcomeVerified}

	// Independent read path: reload from the store rather than trusting the
	// rec we were handed.
	fresh, found, err := m.store.Load(rec.BlockID)
	if err != nil {
		return StepResult{}, err
	}
	if !found || fresh.New == nil {
		return StepResult{BlockID: rec.BlockID, Err: fmt.Errorf("%w: persisted record lost its new envelope", ErrVerification)}, ErrVerification
	}
	if fresh.State != StateCreated {
		// Another step already advanced this record; re-drive from its state.
		return m.advanceRecord(fresh)
	}

	key, uerr := m.keys.TryUnwrap(*fresh.New)
	if uerr != nil {
		res.Outcome = OutcomeVerifyFailed
		res.Reason = fmt.Sprintf("independent unwrap of new envelope %q failed: %v; old envelopes retained", fresh.New.ID, uerr)
		res.Err = fmt.Errorf("%w: %v", ErrVerification, uerr)
		return res, res.Err
	}
	got := sha256.Sum256(key)
	if Digest(got) != fresh.DataKeyFingerprint {
		res.Outcome = OutcomeVerifyFailed
		res.Reason = fmt.Sprintf("new envelope %q unwrapped to a different data key; old envelopes retained", fresh.New.ID)
		res.Err = ErrVerification
		return res, res.Err
	}

	fresh.State = StateVerified
	fresh.Revision++
	if err := m.store.Save(fresh); err != nil {
		return StepResult{}, err
	}

	// Any snapshot of this block that pinned an old envelope is now stale:
	// the old envelopes are about to be retired. Because the new envelope has
	// been confirmed to wrap the same data key, re-point those snapshots at
	// the confirmed path so they stay readable after retirement.
	m.rebindSnapshots(fresh)

	res.State = StateVerified
	res.Outcome = OutcomeVerified
	res.DataKeyReachable = true
	res.Reason = fmt.Sprintf("new envelope %q confirmed via independent read; old envelopes removable", fresh.New.ID)
	return res, nil
}

// retire removes the old envelopes from the read path. It is only reachable
// from StateVerified, which is only reachable after a successful independent
// verification.
func (m *Migrator) retire(rec Record) (StepResult, error) {
	res := StepResult{BlockID: rec.BlockID, State: StateVerified, Outcome: OutcomeRetired}
	if rec.New == nil {
		return StepResult{BlockID: rec.BlockID, Err: fmt.Errorf("%w: verified record has no new envelope", ErrVerification)}, ErrVerification
	}
	retired := rec.Old
	rec.Old = nil
	rec.State = StateRetired
	rec.Revision++
	if err := m.store.Save(rec); err != nil {
		return StepResult{}, err
	}
	res.State = StateRetired
	res.DataKeyReachable = true
	res.Reason = fmt.Sprintf("retired %d old envelope(s); block now reads only through %q", len(retired), rec.New.ID)
	return res, nil
}

// Run drives a block to a terminal state (retired or blocked), returning every
// step it took. It is the restart-friendly entry point: after a crash the same
// call simply resumes from the persisted phase.
func (m *Migrator) Run(block BlockID) ([]StepResult, error) {
	var steps []StepResult
	for i := 0; i < 16; i++ {
		res, err := m.Advance(block)
		steps = append(steps, res)
		if err != nil {
			return steps, err
		}
		if res.State == StateRetired {
			return steps, nil
		}
	}
	return steps, fmt.Errorf("%w: migration did not converge", ErrInvalidInput)
}

// RegenerateNewEnvelope discards an unverified new envelope and re-wraps under
// the new master. It is intended to recover from a persistently corrupt new
// envelope observed during verification. Only valid in StateCreated.
func (m *Migrator) RegenerateNewEnvelope(block BlockID) error {
	l := m.lockFor(block)
	l.Lock()
	defer l.Unlock()

	rec, found, err := m.store.Load(block)
	if err != nil {
		return err
	}
	if !found {
		return ErrUnknownBlock
	}
	if rec.State != StateCreated {
		return fmt.Errorf("%w: regenerate requires state %q, have %q", ErrInvalidInput, StateCreated, rec.State)
	}

	key, kerr := m.recoverDataKey(rec)
	if kerr != nil {
		return kerr
	}
	env, werr := m.keys.Wrap(rec.NewMaster, rec.DataKeyID, key)
	if werr != nil {
		return werr
	}
	if env.ID == "" {
		env.ID = EnvelopeID(fmt.Sprintf("%s->%s:%s", rec.BlockID, rec.NewMaster, rec.DataKeyID))
	}
	env.DataKeyID = rec.DataKeyID
	env.MasterKeyID = rec.NewMaster
	rec.New = &env
	rec.Revision++
	return m.store.Save(rec)
}

// recoverDataKey returns the plaintext data key from the first unwrappable
// envelope, checking every working one agrees with the stored fingerprint.
func (m *Migrator) recoverDataKey(rec Record) ([]byte, error) {
	var key []byte
	for _, e := range rec.Old {
		k, err := m.keys.TryUnwrap(e)
		if err != nil {
			continue
		}
		if key == nil {
			key = k
			continue
		}
		if !sameKey(key, k) {
			return nil, ErrKeyInconsistent
		}
	}
	if key == nil {
		return nil, ErrBlockUnreadable
	}
	if Digest(sha256.Sum256(key)) != rec.DataKeyFingerprint {
		return nil, ErrKeyInconsistent
	}
	return key, nil
}
