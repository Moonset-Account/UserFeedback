package filterflow

import "testing"

// TestRebuildFromStoreAfterMigration proves the carry-over checkpoints are
// self-contained: a fresh dispatcher that sees only the durable store (simulating
// a process restart) reconstructs the boundary the previous instance reached,
// even across an ownership handoff. Without a matching read frontier the ack
// would be clamped to nothing.
func TestRebuildFromStoreAfterMigration(t *testing.T) {
	store := NewMemoryStore()
	payloads := []string{"a0", "a1", "a2", "a3"}

	d1 := newTestDispatcher(t)
	if err := d1.CreatePartition("p0", store, 0, hasPrefix("a")); err != nil {
		t.Fatalf("CreatePartition: %v", err)
	}
	mustAppend(t, d1, "p0", payloads...)
	s, _ := d1.Subscribe("p0")
	mustDeliver(t, s, 10)
	mustAck(t, s, 2)
	if b, _ := d1.ContiguousBoundary("p0"); b != 2 {
		t.Fatalf("pre-migration boundary = %d, want 2", b)
	}

	// Ownership moves to a new generation; progress is carried over.
	if err := d1.Migrate("p0", 1); err != nil {
		t.Fatalf("Migrate: %v", err)
	}
	if err := d1.CompleteMigration("p0", 1); err != nil {
		t.Fatalf("CompleteMigration: %v", err)
	}
	s.Close()

	// "Restart": a brand-new dispatcher over the same store. The generator tag
	// is no longer current, so only the carry-over checkpoints written under
	// generation 1 are trusted.
	d2 := newTestDispatcher(t)
	if err := d2.CreatePartition("p0", store, 0, hasPrefix("a")); err != nil {
		t.Fatalf("CreatePartition(restart): %v", err)
	}
	mustAppend(t, d2, "p0", payloads...)
	// The restarted instance starts at generation 0/epoch 0, but the carried
	// checkpoints are generation 1. Advance the restarted instance to the same
	// ownership identity so the merge trusts them.
	if err := d2.Migrate("p0", 1); err != nil {
		t.Fatalf("Migrate(restart): %v", err)
	}
	if err := d2.CompleteMigration("p0", 1); err != nil {
		t.Fatalf("CompleteMigration(restart): %v", err)
	}

	b, err := d2.ContiguousBoundary("p0")
	if err != nil {
		t.Fatalf("ContiguousBoundary: %v", err)
	}
	if b != 2 {
		t.Fatalf("rebuilt boundary = %d, want 2 (carry-over read+ack must survive)", b)
	}
}

// TestCarryOverWritesReadAndAck checks the receipt pair directly.
func TestCarryOverWritesReadAndAck(t *testing.T) {
	d := newTestDispatcher(t)
	store := mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2")
	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 1)

	if err := d.Migrate("p0", 1); err != nil {
		t.Fatalf("Migrate: %v", err)
	}
	var haveRead, haveAck bool
	for _, r := range store.Receipts("p0") {
		if r.Generation == 1 && r.Epoch == 1 && r.Through == 1 {
			if r.Kind == ReceiptRead {
				haveRead = true
			}
			if r.Kind == ReceiptAck {
				haveAck = true
			}
		}
	}
	if !haveRead || !haveAck {
		t.Fatalf("carry-over receipts incomplete: read=%v ack=%v", haveRead, haveAck)
	}
}
