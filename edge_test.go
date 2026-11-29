package filterflow

import (
	"errors"
	"testing"
)

// TestCompleteMigrationAdvancesGeneration checks that a generation advanced at
// completion time preserves durable progress by re-stamping it, so the new
// generation's sessions resume where the old one stopped.
func TestCompleteMigrationAdvancesGeneration(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2", "a3")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 2)
	if b, _ := d.ContiguousBoundary("p0"); b != 2 {
		t.Fatalf("boundary = %d, want 2", b)
	}

	// Migrate to gen 10, then advance once more to gen 11 at completion.
	if err := d.Migrate("p0", 10); err != nil {
		t.Fatalf("Migrate: %v", err)
	}
	if gen, _ := d.Generation("p0"); gen != 10 {
		t.Fatalf("generation after Migrate = %d, want 10", gen)
	}
	if err := d.CompleteMigration("p0", 11); err != nil {
		t.Fatalf("CompleteMigration: %v", err)
	}
	if gen, _ := d.Generation("p0"); gen != 11 {
		t.Fatalf("generation after CompleteMigration = %d, want 11", gen)
	}
	// Progress through 2 survived both hops.
	if b, _ := d.ContiguousBoundary("p0"); b != 2 {
		t.Fatalf("boundary after double hop = %d, want 2", b)
	}
	// Reconnects claiming 10 or 0 are refused; 11 is admitted at boundary.
	if _, err := d.Reconnect("p0", 10); !errors.Is(err, ErrStaleGeneration) {
		t.Fatalf("Reconnect(10) err = %v, want ErrStaleGeneration", err)
	}
	fresh, err := d.Reconnect("p0", 11)
	if err != nil {
		t.Fatalf("Reconnect(11): %v", err)
	}
	defer fresh.Close()
	if got := fresh.Cursor(); got != 3 {
		t.Fatalf("cursor = %d, want 3", got)
	}
}

// TestReleaseBlockedByUna appendedTail: a version that covers positions which
// have not been appended yet cannot be released, because those positions will
// still be evaluated with it once they arrive.
func TestReleaseBlockedByUnappendedTail(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2")

	// Cutover at 10: v0 covers positions 0..9, but only 0..2 exist.
	if err := d.InstallCutover("p0", 10, 1, hasPrefix("b")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}
	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 2)
	if b, _ := d.ContiguousBoundary("p0"); b != 2 {
		t.Fatalf("boundary = %d, want 2", b)
	}

	st, err := d.Releasability(0)
	if err != nil {
		t.Fatalf("Releasability: %v", err)
	}
	if st.Releasable {
		t.Fatalf("v0 releasable while positions 3..9 not yet materialized: %+v", st.Pinned)
	}
	if err := d.Release(0); !errors.Is(err, ErrNotReleasable) {
		t.Fatalf("Release err = %v, want ErrNotReleasable", err)
	}

	// Append through position 9 and drain; now it can be released.
	mustAppend(t, d, "p0", "b3", "b4", "b5", "b6", "b7", "b8", "b9")
	mustDeliver(t, s, 100)
	mustAck(t, s, 9)
	st, _ = d.Releasability(0)
	if !st.Releasable {
		t.Fatalf("v0 should be releasable once 0..9 settle: %+v", st.Pinned)
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release: %v", err)
	}
}

// TestReleaseWithEmptyRangeNoPin: a partition that installed a version but was
// verifiably caught up before the next cutover does not pin it.
func TestReleaseWithEmptyRangeNoPin(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	// Cutover at 0 before anything is appended: v0 covers nothing.
	if err := d.InstallCutover("p0", 0, 1, hasPrefix("b")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}
	st, err := d.Releasability(0)
	if err != nil {
		t.Fatalf("Releasability: %v", err)
	}
	// The v0 range is [0, -1]: empty, so it should not pin.
	if len(st.Pinned) != 1 {
		t.Fatalf("pinned = %v, want one entry", st.Pinned)
	}
	if !st.Releasable {
		t.Fatalf("empty v0 range should be releasable: %+v", st.Pinned)
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release: %v", err)
	}
}

// TestUnknownPartitionAndDuplicate covers the registration errors.
func TestUnknownPartitionAndDuplicate(t *testing.T) {
	d := newTestDispatcher(t)
	if err := d.CreatePartition("p0", nil, 0, hasPrefix("a")); err != nil {
		t.Fatalf("CreatePartition: %v", err)
	}
	if err := d.CreatePartition("p0", nil, 0, hasPrefix("a")); !errors.Is(err, ErrPartitionExists) {
		t.Fatalf("duplicate Create err = %v, want ErrPartitionExists", err)
	}
	if err := d.CreatePartition("p1", nil, 0, nil); !errors.Is(err, ErrNilPredicate) {
		t.Fatalf("nil predicate Create err = %v, want ErrNilPredicate", err)
	}
	if _, err := d.Append("nope", "x"); !errors.Is(err, ErrUnknownPartition) {
		t.Fatalf("Append unknown err = %v, want ErrUnknownPartition", err)
	}
	if _, err := d.Subscribe("nope"); !errors.Is(err, ErrUnknownPartition) {
		t.Fatalf("Subscribe unknown err = %v, want ErrUnknownPartition", err)
	}
	if err := d.Migrate("nope", 1); !errors.Is(err, ErrUnknownPartition) {
		t.Fatalf("Migrate unknown err = %v, want ErrUnknownPartition", err)
	}
	if err := d.CompleteMigration("p0", 1); !errors.Is(err, ErrNotMigrating) {
		t.Fatalf("CompleteMigration without Migrate err = %v, want ErrNotMigrating", err)
	}
}
