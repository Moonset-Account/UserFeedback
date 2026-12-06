package envelope

import (
	"bytes"
	"testing"
)

const (
	oldMaster = MasterKeyID("master-old")
	newMaster = MasterKeyID("master-new")
)

// fixture builds a synthetic block with a known plaintext data key wrapped
// under oldMaster. It returns the module, store, migrator, the plaintext key,
// the block's ciphertext digest, and the block's initial Input.
type fixture struct {
	keys      *SyntheticKeyModule
	store     *MemoryStore
	mig       *Migrator
	dataKey   []byte
	block     BlockID
	dataKeyID DataKeyID
	digest    Digest
	cipher    []byte
	oldEnvs   []Envelope
}

func newFixture(t *testing.T) *fixture {
	t.Helper()
	keys := NewSyntheticKeyModule()
	keys.AddMaster(oldMaster, []byte("old-master-material-000"))
	keys.AddMaster(newMaster, []byte("new-master-material-111"))

	dataKey := []byte("0123456789abcdef0123456789abcdef")
	env, err := keys.Wrap(oldMaster, "dk-1", dataKey)
	if err != nil {
		t.Fatalf("wrap setup: %v", err)
	}

	block := BlockID("block-1")
	cipher := []byte("data ciphertext bytes for block-1 -- never rewritten")
	digest := DigestOf(cipher)

	store := NewMemoryStore()
	return &fixture{
		keys:      keys,
		store:     store,
		mig:       New(keys, store),
		dataKey:   dataKey,
		block:     block,
		dataKeyID: "dk-1",
		digest:    digest,
		cipher:    cipher,
		oldEnvs:   []Envelope{env},
	}
}

// useStore replaces the migrator's store and memory state with a fresh store,
// used by restart simulations.
func (f *fixture) useStore() {
	f.store = NewMemoryStore()
	f.mig = New(f.keys, f.store)
}

func (f *fixture) input() Input {
	return Input{
		BlockID:      f.block,
		Digest:       f.digest,
		DataKeyID:    f.dataKeyID,
		OldMaster:    oldMaster,
		OldEnvelopes: f.oldEnvs,
		NewMaster:    newMaster,
		Ciphertext:   f.cipher,
	}
}

func (f *fixture) begin(t *testing.T) {
	t.Helper()
	if err := f.mig.Begin(f.input()); err != nil {
		t.Fatalf("begin: %v", err)
	}
}

// equalKeys asserts two recovered keys are identical byte slices.
func equalKeys(t *testing.T, got, want []byte, ctx string) {
	t.Helper()
	if !bytes.Equal(got, want) {
		t.Fatalf("%s: recovered key %x != expected %x", ctx, got, want)
	}
}

// recNew returns the migrated record's new envelope, failing if absent.
func recNew(t *testing.T, m *Migrator, block BlockID) Envelope {
	t.Helper()
	rec, ok, err := m.store.Load(block)
	if err != nil {
		t.Fatalf("load: %v", err)
	}
	if !ok || rec.New == nil {
		t.Fatalf("block %q has no new envelope", block)
	}
	return *rec.New
}

// synthEnvelope builds a valid envelope wrapping key under master, with an
// explicit ID. It relies on the synthetic module's deterministic crypto.
func synthEnvelope(t *testing.T, mk []byte, master MasterKeyID, dataKey DataKeyID, key []byte, id string) Envelope {
	t.Helper()
	mod := NewSyntheticKeyModule()
	mod.AddMaster(master, mk)
	env, err := mod.Wrap(master, dataKey, key)
	if err != nil {
		t.Fatalf("synth wrap: %v", err)
	}
	env.ID = EnvelopeID(id)
	return env
}
