package envelope

import (
	"crypto/subtle"
	"fmt"
	"sort"
)

// State is the persisted phase of a block's migration.
type State string

const (
	// StateNew is the initial state after Begin: old envelopes are the only
	// read path, no new envelope has been created yet.
	StateNew State = "new"
	// StateCreated means a new envelope has been wrapped and persisted but
	// has not yet been confirmed by an independent read.
	StateCreated State = "created"
	// StateVerified means the new envelope was re-read from persistence and
	// unwrapped to the original data key; old envelopes may now be retired.
	StateVerified State = "verified"
	// StateRetired means old envelopes have been removed from the active
	// read path; the block reads only through the new envelope.
	StateRetired State = "retired"
	// StateBlocked means the block cannot be migrated because no envelope can
	// be unwrapped, or the surviving old envelopes disagree on the data key.
	// The migration record is retained for audit and a later re-evaluation.
	StateBlocked State = "blocked"
)

// Record is the complete persisted migration state for one block. It is a
// value type with no pointers so a clone is just a copy plus slice deep
// copies (see clone).
type Record struct {
	BlockID BlockID
	Digest  Digest

	DataKeyID DataKeyID
	OldMaster MasterKeyID
	NewMaster MasterKeyID

	State State

	// Old holds envelopes bound to OldMaster. They are the read path until
	// the new envelope is verified, then are retired.
	Old []Envelope
	// New holds at most one freshly wrapped envelope under NewMaster. It is
	// nil until the created phase.
	New *Envelope

	// DataKeyFingerprint is the SHA-256 of the recovered plaintext data key,
	// fixed during the trial phase. It lets verification confirm the new
	// envelope yields the same key after a restart, without depending on the
	// old envelopes remaining available.
	DataKeyFingerprint Digest

	// BlockedReason records why State reached StateBlocked.
	BlockedReason string

	// Revision increments on every successful Save of a change; used by the
	// restart logic to detect that work already happened.
	Revision uint64
}

func (r Record) clone() Record {
	out := r
	out.Old = make([]Envelope, len(r.Old))
	for i, e := range r.Old {
		out.Old[i] = e.clone()
	}
	if r.New != nil {
		n := r.New.clone()
		out.New = &n
	}
	return out
}

// ActiveEnvelopes returns every envelope currently on the block's read path,
// old first then new. Blocked records expose no active path beyond whatever
// envelopes are still stored, so callers can inspect them.
func (r Record) ActiveEnvelopes() []Envelope {
	out := make([]Envelope, 0, len(r.Old)+1)
	for _, e := range r.Old {
		out = append(out, e.clone())
	}
	if r.New != nil {
		out = append(out, r.New.clone())
	}
	return out
}

// Retired reports whether the old envelopes are off the read path.
func (r Record) Retired() bool {
	return r.State == StateRetired
}

func (r Record) snapshotDigest() Digest { return r.Digest }

// sameKey reports whether two recovered data keys are byte-identical in a
// timing-insensitive comparison.
func sameKey(a, b []byte) bool {
	if len(a) != len(b) {
		return false
	}
	return subtle.ConstantTimeCompare(a, b) == 1
}

// ok reports whether the record is in a terminal-good state.
func (r Record) done() bool {
	return r.State == StateRetired
}

// String renders a compact, non-secret description for logs and READMEs.
func (r Record) String() string {
	return fmt.Sprintf("block=%s state=%s rev=%d old=%d new=%v digest=%x",
		r.BlockID, r.State, r.Revision, len(r.Old), r.New != nil, r.Digest[:6])
}

// sortedRefs returns envelope references ordered by envelope ID for stable
// output.
func sortedRefs(block BlockID, envs []Envelope) []EnvelopeRef {
	refs := make([]EnvelopeRef, len(envs))
	for i, e := range envs {
		refs[i] = e.ref(block)
	}
	sort.Slice(refs, func(i, j int) bool { return refs[i].EnvelopeID < refs[j].EnvelopeID })
	return refs
}
