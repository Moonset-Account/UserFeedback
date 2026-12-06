package envelope

import (
	"strings"
	"testing"
)

// TestRetirementReportTransitions walks the report through the migration
// lifecycle: old master is not retirable while envelope is on the path, and
// becomes retirable only after the block retires.
func TestRetirementReportTransitions(t *testing.T) {
	f := newFixture(t)
	f.begin(t)

	rep, err := f.mig.RetirementReport(oldMaster)
	if err != nil {
		t.Fatalf("report: %v", err)
	}
	if rep.Retirable || len(rep.BlockingRefs) != 1 {
		t.Fatalf("at Begin: retirable=%v refs=%d; want not-retirable with 1 ref", rep.Retirable, len(rep.BlockingRefs))
	}

	// Created: still not retirable.
	if _, err := f.mig.Advance(f.block); err != nil {
		t.Fatalf("created: %v", err)
	}
	rep, _ = f.mig.RetirementReport(oldMaster)
	if rep.Retirable {
		t.Fatalf("at Created old master must not be retirable")
	}

	// Verified: still not retirable, old envelopes remain on the path.
	if _, err := f.mig.Advance(f.block); err != nil {
		t.Fatalf("verified: %v", err)
	}
	rep, _ = f.mig.RetirementReport(oldMaster)
	if rep.Retirable || len(rep.BlockingRefs) != 1 {
		t.Fatalf("at Verified: retirable=%v refs=%d", rep.Retirable, len(rep.BlockingRefs))
	}

	// Retired: retirable.
	if _, err := f.mig.Advance(f.block); err != nil {
		t.Fatalf("retire: %v", err)
	}
	rep, _ = f.mig.RetirementReport(oldMaster)
	if !rep.Retirable || len(rep.BlockingRefs) != 0 || len(rep.BlockedBlocks) != 0 {
		t.Fatalf("at Retired: retirable=%v refs=%d blocked=%d", rep.Retirable, len(rep.BlockingRefs), len(rep.BlockedBlocks))
	}
	rec, _, _ := f.store.Load(f.block)
	if rec.State != StateRetired {
		t.Fatalf("state: %s", rec.State)
	}

	// The new master's envelope is the live path, not an "old" envelope, so
	// the report does not count it as a blocking ref.
	rep, _ = f.mig.RetirementReport(newMaster)
	if len(rep.Blocks) != 1 || rep.Blocks[0].StillOnOldMaster != 0 {
		t.Fatalf("new master report block row: %+v", rep.Blocks)
	}
}

// TestRetirementBlockedByUnreadableBlock: a blocked block prevents global
// retirement even though other blocks migrated cleanly.
func TestRetirementBlockedByUnreadableBlock(t *testing.T) {
	f := newFixture(t)
	// Block 1 migrates cleanly.
	f.begin(t)
	if _, err := f.mig.Run(f.block); err != nil {
		t.Fatalf("run block1: %v", err)
	}

	// Block 2 has an unreadable envelope set.
	keys := f.keys
	dk := f.dataKey
	bad, _ := keys.Wrap(oldMaster, "dk-2", dk)
	keys.CorruptEnvelope(bad.ID)
	block2 := BlockID("block-2")
	cipher2 := []byte("block-2 ciphertext")
	if err := f.mig.Begin(Input{
		BlockID: block2, Digest: DigestOf(cipher2), DataKeyID: "dk-2",
		OldMaster: oldMaster, OldEnvelopes: []Envelope{bad},
		NewMaster: newMaster, Ciphertext: cipher2,
	}); err != nil {
		t.Fatalf("begin block2: %v", err)
	}
	if _, err := f.mig.Advance(block2); err != nil {
		// blocked: ErrBlockUnreadable expected
		if !strings.Contains(err.Error(), "unreadable") {
			t.Fatalf("block2 advance: %v", err)
		}
	}

	rep, err := f.mig.RetirementReport(oldMaster)
	if err != nil {
		t.Fatalf("report: %v", err)
	}
	if rep.Retirable {
		t.Fatalf("old master must not be retirable while a block is blocked")
	}
	if len(rep.BlockedBlocks) != 1 || rep.BlockedBlocks[0] != block2 {
		t.Fatalf("blocked blocks: %v", rep.BlockedBlocks)
	}
	if len(rep.Blocks) != 2 {
		t.Fatalf("expected 2 block rows, got %d", len(rep.Blocks))
	}
	// Retired block1 contributes no blocking ref; blocked block2 does.
	if len(rep.BlockingRefs) != 1 || rep.BlockingRefs[0].BlockID != block2 {
		t.Fatalf("blocking refs: %+v", rep.BlockingRefs)
	}
	txt := rep.String()
	if !strings.Contains(txt, "CANNOT retire") || !strings.Contains(txt, string(block2)) {
		t.Fatalf("report text missing verdict/block:\n%s", txt)
	}
}

// TestRetirementReportEmptyStore: no blocks means trivially retirable.
func TestRetirementReportEmptyStore(t *testing.T) {
	m := New(NewSyntheticKeyModule(), NewMemoryStore())
	rep, err := m.RetirementReport(oldMaster)
	if err != nil {
		t.Fatalf("report: %v", err)
	}
	if !rep.Retirable || !rep.Empty() {
		t.Fatalf("empty store should be retirable and empty: %+v", rep)
	}
}

// TestRetirementCoversMultipleOldEnvelopes keeps the ref count honest when a
// block has two old envelopes bound to the retiring master.
func TestRetirementCoversMultipleOldEnvelopes(t *testing.T) {
	keys := NewSyntheticKeyModule()
	keys.AddMaster(oldMaster, []byte("old-master-material-000"))
	keys.AddMaster(newMaster, []byte("new-master-material-111"))
	dk := []byte("0123456789abcdef0123456789abcdef")
	e1, _ := keys.Wrap(oldMaster, "dk-1", dk)
	e2, _ := keys.Wrap(oldMaster, "dk-1", dk)

	block := BlockID("block-two")
	cipher := []byte("two-envelope ciphertext")
	store := NewMemoryStore()
	mig := New(keys, store)
	if err := mig.Begin(Input{
		BlockID: block, Digest: DigestOf(cipher), DataKeyID: "dk-1",
		OldMaster: oldMaster, OldEnvelopes: []Envelope{e1, e2},
		NewMaster: newMaster, Ciphertext: cipher,
	}); err != nil {
		t.Fatalf("begin: %v", err)
	}
	rep, _ := mig.RetirementReport(oldMaster)
	if len(rep.BlockingRefs) != 2 {
		t.Fatalf("expected 2 blocking refs, got %d", len(rep.BlockingRefs))
	}
	if _, err := mig.Run(block); err != nil {
		t.Fatalf("run: %v", err)
	}
	rep, _ = mig.RetirementReport(oldMaster)
	if !rep.Retirable || len(rep.BlockingRefs) != 0 {
		t.Fatalf("after retire: retirable=%v refs=%d", rep.Retirable, len(rep.BlockingRefs))
	}
}
