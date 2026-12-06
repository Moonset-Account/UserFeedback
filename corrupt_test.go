package envelope

import (
	"errors"
	"testing"
)

// TestCorruptOneOfTwoEnvelopesStillReadable: with two old envelopes, damaging
// one must not block migration; the state machine reports the corrupt one but
// still advances through the surviving path.
func TestCorruptOneOfTwoEnvelopesStillReadable(t *testing.T) {
	keys := NewSyntheticKeyModule()
	keys.AddMaster(oldMaster, []byte("old-master-material-000"))
	keys.AddMaster(newMaster, []byte("new-master-material-111"))

	dataKey := []byte("0123456789abcdef0123456789abcdef")
	envA, err := keys.Wrap(oldMaster, "dk-1", dataKey)
	if err != nil {
		t.Fatalf("wrap A: %v", err)
	}
	envB, err := keys.Wrap(oldMaster, "dk-1", dataKey)
	if err != nil {
		t.Fatalf("wrap B: %v", err)
	}
	keys.CorruptEnvelope(envA.ID)

	block := BlockID("block-multi")
	cipher := []byte("ciphertext for multi-envelope block")
	digest := DigestOf(cipher)
	store := NewMemoryStore()
	mig := New(keys, store)

	in := Input{
		BlockID:      block,
		Digest:       digest,
		DataKeyID:    "dk-1",
		OldMaster:    oldMaster,
		OldEnvelopes: []Envelope{envA, envB},
		NewMaster:    newMaster,
		Ciphertext:   cipher,
	}
	if err := mig.Begin(in); err != nil {
		t.Fatalf("begin: %v", err)
	}

	res, err := mig.Advance(block)
	if err != nil {
		t.Fatalf("trial with one corrupt envelope should still succeed: %v", err)
	}
	if !res.DataKeyReachable {
		t.Fatalf("data key should be reachable via surviving envelope")
	}
	if len(res.WorkingEnvelopes) != 1 {
		t.Fatalf("expected 1 working envelope, got %d", len(res.WorkingEnvelopes))
	}
	if len(res.CorruptEnvelopes) != 1 {
		t.Fatalf("expected 1 corrupt envelope, got %d", len(res.CorruptEnvelopes))
	}
	if res.CorruptEnvelopes[0].EnvelopeID != envA.ID {
		t.Fatalf("expected corrupt ref %q, got %q", envA.ID, res.CorruptEnvelopes[0].EnvelopeID)
	}
	if res.Outcome != OutcomeCorruptNoted {
		t.Fatalf("expected corrupt-noted outcome, got %s", res.Outcome)
	}

	// Continue to retirement; the corrupt old envelope is dropped with the
	// rest and the block reads through the verified new envelope.
	steps, err := mig.Run(block)
	if err != nil {
		t.Fatalf("run: %v", err)
	}
	last := steps[len(steps)-1]
	if last.State != StateRetired {
		t.Fatalf("expected retired, got %s", last.State)
	}
	key, err := mig.keys.TryUnwrap(recNew(t, mig, block))
	if err != nil {
		t.Fatalf("new envelope unwrap after retirement: %v", err)
	}
	equalKeys(t, key, dataKey, "retired key with corrupt sibling")
}

// TestAllOldEnvelopesCorruptBlocks: when every envelope is damaged the block
// is unreadable and the migration blocks, retaining blocking references.
func TestAllOldEnvelopesCorruptBlocks(t *testing.T) {
	keys := NewSyntheticKeyModule()
	keys.AddMaster(oldMaster, []byte("old-master-material-000"))
	keys.AddMaster(newMaster, []byte("new-master-material-111"))

	dataKey := []byte("0123456789abcdef0123456789abcdef")
	envA, _ := keys.Wrap(oldMaster, "dk-1", dataKey)
	envB, _ := keys.Wrap(oldMaster, "dk-1", dataKey)
	keys.CorruptEnvelope(envA.ID)
	keys.CorruptEnvelope(envB.ID)

	block := BlockID("block-doomed")
	cipher := []byte("ciphertext for doomed block")
	store := NewMemoryStore()
	mig := New(keys, store)
	in := Input{
		BlockID: block, Digest: DigestOf(cipher), DataKeyID: "dk-1",
		OldMaster: oldMaster, OldEnvelopes: []Envelope{envA, envB},
		NewMaster: newMaster, Ciphertext: cipher,
	}
	if err := mig.Begin(in); err != nil {
		t.Fatalf("begin: %v", err)
	}

	res, err := mig.Advance(block)
	if !errors.Is(err, ErrBlockUnreadable) {
		t.Fatalf("expected ErrBlockUnreadable, got %v", err)
	}
	if res.DataKeyReachable {
		t.Fatalf("no path should be reported reachable")
	}
	if len(res.CorruptEnvelopes) != 2 {
		t.Fatalf("expected 2 corrupt, got %d", len(res.CorruptEnvelopes))
	}
	if res.State != StateBlocked {
		t.Fatalf("record should be blocked, got %s", res.State)
	}

	rec, _, _ := store.Load(block)
	if len(rec.Old) != 2 {
		t.Fatalf("blocked record must retain old envelopes for audit, have %d", len(rec.Old))
	}
	if rec.New != nil {
		t.Fatalf("blocked record must not have produced a new envelope")
	}

	rep, err := mig.RetirementReport(oldMaster)
	if err != nil {
		t.Fatalf("report: %v", err)
	}
	if rep.Retirable {
		t.Fatalf("old master must not be retirable while block is blocked")
	}
	if len(rep.BlockingRefs) != 2 {
		t.Fatalf("expected 2 blocking refs, got %d", len(rep.BlockingRefs))
	}
	if len(rep.BlockedBlocks) != 1 || rep.BlockedBlocks[0] != block {
		t.Fatalf("expected blocked block %q, got %v", block, rep.BlockedBlocks)
	}
}

// TestBlockUnreadableVersusOtherPath: the same damaged envelope is reported
// differently depending on whether another path exists.
func TestBlockUnreadableVersusOtherPath(t *testing.T) {
	keys := NewSyntheticKeyModule()
	keys.AddMaster(oldMaster, []byte("old-master-material-000"))
	keys.AddMaster(newMaster, []byte("new-master-material-111"))
	dk := []byte("0123456789abcdef0123456789abcdef")
	envA, _ := keys.Wrap(oldMaster, "dk-1", dk)
	keys.CorruptEnvelope(envA.ID)

	// Single-envelope block: unreadable.
	single := BlockID("block-single")
	cipherA := []byte("single ciphertext")
	store := NewMemoryStore()
	mig := New(keys, store)
	if err := mig.Begin(Input{
		BlockID: single, Digest: DigestOf(cipherA), DataKeyID: "dk-1",
		OldMaster: oldMaster, OldEnvelopes: []Envelope{envA},
		NewMaster: newMaster, Ciphertext: cipherA,
	}); err != nil {
		t.Fatalf("begin single: %v", err)
	}
	res, err := mig.Advance(single)
	if !errors.Is(err, ErrBlockUnreadable) || res.DataKeyReachable {
		t.Fatalf("single corrupt envelope: want unreadable, got reachable=%v err=%v", res.DataKeyReachable, err)
	}

	// Two-envelope block, same corrupt envelope plus a healthy sibling:
	// readable.
	envB, _ := keys.Wrap(oldMaster, "dk-1", dk)
	multi := BlockID("block-multi2")
	cipherB := []byte("multi ciphertext")
	if err := mig.Begin(Input{
		BlockID: multi, Digest: DigestOf(cipherB), DataKeyID: "dk-1",
		OldMaster: oldMaster, OldEnvelopes: []Envelope{envA, envB},
		NewMaster: newMaster, Ciphertext: cipherB,
	}); err != nil {
		t.Fatalf("begin multi: %v", err)
	}
	res, err = mig.Advance(multi)
	if err != nil || !res.DataKeyReachable {
		t.Fatalf("multi with corrupt sibling: want readable, got reachable=%v err=%v", res.DataKeyReachable, err)
	}
	if len(res.CorruptEnvelopes) != 1 || len(res.WorkingEnvelopes) != 1 {
		t.Fatalf("expected 1 corrupt + 1 working, got %d/%d", len(res.CorruptEnvelopes), len(res.WorkingEnvelopes))
	}
}

// TestDisagreeingEnvelopesBlock: two readable envelopes yielding different
// data keys is a contradictory state and must block.
func TestDisagreeingEnvelopesBlock(t *testing.T) {
	mk := []byte("old-master-material-000")
	dk := []byte("0123456789abcdef0123456789abcdef")
	other := []byte("ffffffffffffffffffffffffffffffff")

	// Hand-build two envelopes under the same master whose wrapped material
	// auth-tags over different plaintext keys, using the synthetic helpers.
	envA := synthEnvelope(t, mk, oldMaster, "dk-1", dk, "envA")
	envB := synthEnvelope(t, mk, oldMaster, "dk-1", other, "envB")

	keys := NewSyntheticKeyModule()
	keys.AddMaster(oldMaster, mk)
	keys.AddMaster(newMaster, []byte("new-master-material-111"))

	block := BlockID("block-disagree")
	cipher := []byte("ciphertext")
	store := NewMemoryStore()
	mig := New(keys, store)
	if err := mig.Begin(Input{
		BlockID: block, Digest: DigestOf(cipher), DataKeyID: "dk-1",
		OldMaster: oldMaster, OldEnvelopes: []Envelope{envA, envB},
		NewMaster: newMaster, Ciphertext: cipher,
	}); err != nil {
		t.Fatalf("begin: %v", err)
	}
	res, err := mig.Advance(block)
	if !errors.Is(err, ErrKeyInconsistent) {
		t.Fatalf("expected ErrKeyInconsistent, got %v", err)
	}
	if res.State != StateBlocked {
		t.Fatalf("expected blocked, got %s", res.State)
	}
	// Both envelopes are readable but inconsistent: the block is blocked
	// while the data key is still reachable through each path.
	if !res.DataKeyReachable {
		t.Fatalf("inconsistent-but-readable block should report reachability")
	}
	if len(res.WorkingEnvelopes) != 2 || len(res.CorruptEnvelopes) != 0 {
		t.Fatalf("expected 2 working / 0 corrupt, got %d/%d", len(res.WorkingEnvelopes), len(res.CorruptEnvelopes))
	}
	rec, _, _ := store.Load(block)
	if rec.State != StateBlocked || rec.New != nil {
		t.Fatalf("disagreeing record should be blocked with no new envelope, got state=%s new=%v", rec.State, rec.New != nil)
	}
}
