package filterflow

import (
	"errors"
	"testing"
)

// TestBatchSpanningCutover installs a cutover before delivery and shows a
// single batch crossing it: deliveries before the cutover carry the old
// version, deliveries at/after it the new one, and skips on both sides are
// evaluated under the version that applies to their position.
func TestBatchSpanningCutover(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	// positions 0..5
	mustAppend(t, d, "p0", "a0", "x1", "a2", "x3", "a4", "x5")

	// Cutover at 3: 0..2 use v0 (matches "a"), 3..5 use v1 (matches "x").
	if err := d.InstallCutover("p0", 3, 1, hasPrefix("x")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}

	s, err := d.Subscribe("p0")
	if err != nil {
		t.Fatalf("Subscribe: %v", err)
	}
	defer s.Close()

	b := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b), []string{"a0", "a2", "x3", "x5"}; !equalStrings(got, want) {
		t.Fatalf("deliveries = %v, want %v", got, want)
	}
	wantVersions := []Version{0, 0, 1, 1}
	for i, dl := range b.Deliveries {
		if dl.Version != wantVersions[i] {
			t.Fatalf("delivery %q version = %d, want %d", dl.Message.Payload, dl.Version, wantVersions[i])
		}
	}
	if got, want := b.Skipped, []Position{1, 4}; !equalPositions(got, want) {
		t.Fatalf("skipped = %v, want %v", got, want)
	}
	if b.ReadThrough != 5 {
		t.Fatalf("ReadThrough = %d, want 5", b.ReadThrough)
	}

	mustAck(t, s, 5)
	boundary, err := d.ContiguousBoundary("p0")
	if err != nil {
		t.Fatalf("ContiguousBoundary: %v", err)
	}
	if boundary != 5 {
		t.Fatalf("boundary = %d, want 5", boundary)
	}
}

// TestReadTailAckFrontHalfThenCutover is the central replay scenario: the
// subscriber has read the whole batch but confirmed only its front, and a
// cutover is then declared in the still-unsettled region. The unconfirmed match
// before the cutover must be re-delivered under its original filter, while
// positions at/after the cutover use the new filter.
func TestReadTailAckFrontHalfThenCutover(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	// 0:a0 1:b1 2:a2 3:a3 4:a4 5:a5
	mustAppend(t, d, "p0", "a0", "b1", "a2", "a3", "a4", "a5")

	s, err := d.Subscribe("p0")
	if err != nil {
		t.Fatalf("Subscribe: %v", err)
	}
	defer s.Close()

	// Read to the batch tail under v0.
	b := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b), []string{"a0", "a2", "a3", "a4", "a5"}; !equalStrings(got, want) {
		t.Fatalf("initial deliveries = %v, want %v", got, want)
	}
	if b.ReadThrough != 5 {
		t.Fatalf("ReadThrough = %d, want 5", b.ReadThrough)
	}

	// Confirm only the front (position 0). Position 1 is skipped, position 2 is
	// an unconfirmed match, so the durable boundary stops at 1.
	mustAck(t, s, 0)
	boundary, _ := d.ContiguousBoundary("p0")
	if boundary != 1 {
		t.Fatalf("boundary after partial ack = %d, want 1", boundary)
	}

	// Cutover at 3 lies above the settled boundary, so it is accepted.
	if err := d.InstallCutover("p0", 3, 1, hasPrefix("b")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}
	if got := s.Cursor(); got != 2 {
		t.Fatalf("cursor after cutover = %d, want 2 (resume at boundary+1)", got)
	}

	// Replay the unconfirmed region. Position 2 is below the cutover, so it is
	// re-delivered under the original v0 filter (a2 matches "a"). Positions
	// 3..5 use v1 (matches "b"), so they are skipped.
	b2 := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b2), []string{"a2"}; !equalStrings(got, want) {
		t.Fatalf("replay deliveries = %v, want %v", got, want)
	}
	if b2.Deliveries[0].Version != 0 {
		t.Fatalf("replayed delivery version = %d, want 0 (original filter)", b2.Deliveries[0].Version)
	}
	if got, want := b2.Skipped, []Position{3, 4, 5}; !equalPositions(got, want) {
		t.Fatalf("replay skipped = %v, want %v", got, want)
	}

	mustAck(t, s, 5)
	boundary, _ = d.ContiguousBoundary("p0")
	if boundary != 5 {
		t.Fatalf("final boundary = %d, want 5", boundary)
	}
}

// TestUnackedPrefixKeepsOldFilter covers the case where the subscriber has read
// to the tail but confirmed nothing: after a cutover the whole read range is
// re-delivered under the original filters, and only positions at/after the
// cutover see the new predicate.
func TestUnackedPrefixKeepsOldFilter(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "x2", "x3")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	b := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b), []string{"a0", "a1"}; !equalStrings(got, want) {
		t.Fatalf("initial = %v, want %v", got, want)
	}
	// No ack at all.

	if err := d.InstallCutover("p0", 2, 1, hasPrefix("x")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}
	if got := s.Cursor(); got != 0 {
		t.Fatalf("cursor after cutover = %d, want 0", got)
	}
	b2 := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b2), []string{"a0", "a1", "x2", "x3"}; !equalStrings(got, want) {
		t.Fatalf("redelivery = %v, want %v", got, want)
	}
	// The boundary is still empty: a0 is unconfirmed.
	boundary, _ := d.ContiguousBoundary("p0")
	if boundary != NoPosition {
		t.Fatalf("boundary = %d, want NoPosition", boundary)
	}
}

// TestCutoverBeyondTail: the cutover may be declared for a position that has
// not been appended yet; it takes effect once delivery reaches it.
func TestCutoverBeyondTail(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1")

	if err := d.InstallCutover("p0", 10, 1, hasPrefix("x")); err != nil {
		t.Fatalf("InstallCutover future: %v", err)
	}
	if v, _ := d.FilterAt("p0", 1); v != 0 {
		t.Fatalf("FilterAt(1) = %d, want 0", v)
	}
	if v, _ := d.FilterAt("p0", 10); v != 1 {
		t.Fatalf("FilterAt(10) = %d, want 1", v)
	}
}

// TestOffsetConflict: a cutover cannot be installed at or below the durable
// boundary. Positions there are already settled under their original filters,
// so re-filtering them would silently rewrite a confirmed decision. This
// includes positions settled only because they were skipped.
func TestOffsetConflict(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "b2", "b3")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 1)

	// a0,a1 acked; b2,b3 skipped under v0 => boundary = 3.
	boundary, _ := d.ContiguousBoundary("p0")
	if boundary != 3 {
		t.Fatalf("boundary = %d, want 3", boundary)
	}

	if err := d.InstallCutover("p0", 3, 1, hasPrefix("b")); !errors.Is(err, ErrCutoverConflict) {
		t.Fatalf("cutover at settled boundary err = %v, want ErrCutoverConflict", err)
	}
	if err := d.InstallCutover("p0", 1, 1, hasPrefix("b")); !errors.Is(err, ErrCutoverConflict) {
		t.Fatalf("cutover below boundary err = %v, want ErrCutoverConflict", err)
	}
	if err := d.InstallCutover("p0", 4, 1, hasPrefix("b")); err != nil {
		t.Fatalf("cutover above boundary: %v", err)
	}
}

// TestEpochFenceKeepsOwnerInPlace shows that a migration with an unchanged
// generation still fences the old owner's receipts via the epoch, while durable
// pre-migration acks keep counting.
func TestEpochFenceKeepsOwnerInPlace(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2")

	old, _ := d.Subscribe("p0")
	defer old.Close()
	mustDeliver(t, old, 10)
	mustAck(t, old, 0)

	// Moves ownership without changing the generation.
	if err := d.Migrate("p0", 0); err != nil {
		t.Fatalf("Migrate: %v", err)
	}
	if err := old.Ack(2); !errors.Is(err, ErrStaleEpoch) {
		t.Fatalf("old Ack after epoch bump err = %v, want ErrStaleEpoch", err)
	}
	if _, err := old.Deliver(10); !errors.Is(err, ErrStaleEpoch) {
		t.Fatalf("old Deliver after epoch bump err = %v, want ErrStaleEpoch", err)
	}
	if err := d.CompleteMigration("p0", 0); err != nil {
		t.Fatalf("CompleteMigration: %v", err)
	}

	// The pre-migration ack of position 0 survives; the new owner resumes at 1.
	fresh, err := d.Subscribe("p0")
	if err != nil {
		t.Fatalf("Subscribe after migration: %v", err)
	}
	defer fresh.Close()
	if got := fresh.Cursor(); got != 1 {
		t.Fatalf("new owner cursor = %d, want 1 (pre-migration ack preserved)", got)
	}
	if fresh.Epoch() == old.Epoch() {
		t.Fatalf("new owner epoch should differ from old: %d", fresh.Epoch())
	}
	mustDeliver(t, fresh, 10)
	mustAck(t, fresh, 2)
	if b, _ := d.ContiguousBoundary("p0"); b != 2 {
		t.Fatalf("boundary = %d, want 2", b)
	}
}

// TestGenerationMigrationRefusesReconnect shows a generation bump: the old
// owner is fenced, a reconnect claiming the old generation is refused, and the
// new generation resumes at the durable boundary.
func TestGenerationMigrationRefusesReconnect(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2", "a3")

	old, _ := d.Subscribe("p0")
	defer old.Close()
	mustDeliver(t, old, 10)
	mustAck(t, old, 1)

	if err := d.Migrate("p0", 1); err != nil {
		t.Fatalf("Migrate: %v", err)
	}
	if _, err := d.Subscribe("p0"); !errors.Is(err, ErrMigrating) {
		t.Fatalf("Subscribe while migrating err = %v, want ErrMigrating", err)
	}
	// Generation advanced, so the old session is fenced by generation.
	if _, err := old.Deliver(10); !errors.Is(err, ErrStaleGeneration) {
		t.Fatalf("old Deliver err = %v, want ErrStaleGeneration", err)
	}
	if err := old.Ack(3); !errors.Is(err, ErrStaleGeneration) {
		t.Fatalf("old Ack err = %v, want ErrStaleGeneration", err)
	}
	if err := d.CompleteMigration("p0", 1); err != nil {
		t.Fatalf("CompleteMigration: %v", err)
	}
	if _, err := d.Reconnect("p0", 0); !errors.Is(err, ErrStaleGeneration) {
		t.Fatalf("Reconnect(old gen) err = %v, want ErrStaleGeneration", err)
	}
	fresh, err := d.Reconnect("p0", 1)
	if err != nil {
		t.Fatalf("Reconnect(new gen): %v", err)
	}
	defer fresh.Close()
	if got := fresh.Cursor(); got != 2 {
		t.Fatalf("new session cursor = %d, want 2", got)
	}
	if got, want := deliveriesPayloads(mustDeliver(t, fresh, 10)), []string{"a2", "a3"}; !equalStrings(got, want) {
		t.Fatalf("new session deliveries = %v, want %v", got, want)
	}
}

// TestReceiptGenerationGuards confirms that receipts claiming a generation or
// epoch the partition has not reached are ignored at merge time. A receipt may
// never pull the boundary forward on behalf of an owner that has not been
// admitted.
func TestReceiptGenerationGuards(t *testing.T) {
	d := newTestDispatcher(t)
	store := mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 0)

	// Speculative receipts from a generation the partition never reached.
	for _, r := range []Receipt{
		{Partition: "p0", Kind: ReceiptAck, Through: 2, Generation: 9, Epoch: 0, Session: 99},
		{Partition: "p0", Kind: ReceiptRead, Through: 2, Generation: 9, Epoch: 0, Session: 99},
	} {
		if err := store.Append(r); err != nil {
			t.Fatalf("Append speculative: %v", err)
		}
	}
	boundary, _ := d.ContiguousBoundary("p0")
	if boundary != 0 {
		t.Fatalf("boundary = %d, want 0 (speculative receipts ignored)", boundary)
	}

	// A same-generation receipt from a future epoch is also ignored.
	if err := store.Append(Receipt{Partition: "p0", Kind: ReceiptAck, Through: 2, Generation: 0, Epoch: 7, Session: 98}); err != nil {
		t.Fatalf("Append future-epoch: %v", err)
	}
	boundary, _ = d.ContiguousBoundary("p0")
	if boundary != 0 {
		t.Fatalf("boundary = %d, want 0 (future-epoch receipt ignored)", boundary)
	}
}

// TestMigratingPartitionTemporarilyUnavailable models a partition that goes
// away and comes back: appends continue, a cutover is installed during the
// migration, and after completion the new owner sees the timeline in force.
func TestMigratingPartitionTemporarilyUnavailable(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 0)

	if err := d.Migrate("p0", 5); err != nil {
		t.Fatalf("Migrate: %v", err)
	}
	if migrating, _ := d.Migrating("p0"); !migrating {
		t.Fatalf("partition should report migrating")
	}
	// Appends continue during migration; only ownership moves.
	mustAppend(t, d, "p0", "a1", "x2")

	if err := d.InstallCutover("p0", 2, 1, hasPrefix("x")); err != nil {
		t.Fatalf("InstallCutover during migration: %v", err)
	}
	if err := d.CompleteMigration("p0", 5); err != nil {
		t.Fatalf("CompleteMigration: %v", err)
	}
	if migrating, _ := d.Migrating("p0"); migrating {
		t.Fatalf("partition should no longer be migrating")
	}
	fresh, err := d.Reconnect("p0", 5)
	if err != nil {
		t.Fatalf("Reconnect: %v", err)
	}
	defer fresh.Close()
	b := mustDeliver(t, fresh, 10)
	if got, want := deliveriesPayloads(b), []string{"a1", "x2"}; !equalStrings(got, want) {
		t.Fatalf("deliveries = %v, want %v", got, want)
	}
	wantVersions := []Version{0, 1}
	for i, dl := range b.Deliveries {
		if dl.Version != wantVersions[i] {
			t.Fatalf("delivery %d version = %d, want %d", i, dl.Version, wantVersions[i])
		}
	}
}

// TestAcrossPartitionsRelease: a version is only releasable once every partition
// that installed it has acknowledged past its range. With skips unable to
// settle the v1 range (positions 2,3 match under v1), a partition that only
// acked position 0 pins v0.
func TestAcrossPartitionsRelease(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustCreate(t, d, "p1", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "b2", "b3")
	mustAppend(t, d, "p1", "a0", "a1", "b2", "b3")

	// v0 covers 0..1, v1 covers 2.. under both partitions.
	if err := d.InstallCutover("p0", 2, 1, hasPrefix("b")); err != nil {
		t.Fatalf("cutover p0: %v", err)
	}
	if err := d.InstallCutover("p1", 2, 1, hasPrefix("b")); err != nil {
		t.Fatalf("cutover p1: %v", err)
	}

	s0, _ := d.Subscribe("p0")
	defer s0.Close()
	s1, _ := d.Subscribe("p1")
	defer s1.Close()
	mustDeliver(t, s0, 10)
	mustDeliver(t, s1, 10)

	// p0 settles the whole v0 range; p1 confirms only position 0.
	mustAck(t, s0, 3)
	mustAck(t, s1, 0)

	st, err := d.Releasability(0)
	if err != nil {
		t.Fatalf("Releasability: %v", err)
	}
	if st.Releasable {
		t.Fatalf("v0 should not be releasable while p1 lags: %+v", st.Pinned)
	}
	ready := map[PartitionID]bool{}
	for _, pin := range st.Pinned {
		ready[pin.Partition] = pin.Ready
	}
	if !ready["p0"] {
		t.Fatalf("p0 should be ready for v0 release")
	}
	if ready["p1"] {
		t.Fatalf("p1 should not be ready for v0 release")
	}
	if err := d.Release(0); !errors.Is(err, ErrNotReleasable) {
		t.Fatalf("Release while pinned err = %v, want ErrNotReleasable", err)
	}

	// p1 catches up to the end of the v0 range.
	mustAck(t, s1, 1)
	st, _ = d.Releasability(0)
	if !st.Releasable {
		t.Fatalf("v0 should be releasable after p1 acks its range: %+v", st.Pinned)
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release: %v", err)
	}
	if got := d.ReleasedVersions(); len(got) != 1 || got[0] != 0 {
		t.Fatalf("ReleasedVersions = %v, want [0]", got)
	}
	// Release is idempotent.
	if err := d.Release(0); err != nil {
		t.Fatalf("second Release: %v", err)
	}
	// The active version cannot be released.
	if err := d.Release(1); !errors.Is(err, ErrNotReleasable) {
		t.Fatalf("Release(active) err = %v, want ErrNotReleasable", err)
	}
	// Unknown version is reported distinctly.
	if _, err := d.Releasability(99); !errors.Is(err, ErrReleaseUnknown) {
		t.Fatalf("Releasability(99) err = %v, want ErrReleaseUnknown", err)
	}
}

// TestReleaseRequiresSkippedTail: the v0 range is fully settled when the
// boundary passes it, which skipped positions do automatically. This exercises
// the "merge receipts then decide what to release" path.
func TestReleaseRequiresSkippedTail(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "b1", "b2", "b3")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	// Ack only a0; positions 1..3 were skipped under v0 and settle regardless.
	mustAck(t, s, 0)
	if b, _ := d.ContiguousBoundary("p0"); b != 3 {
		t.Fatalf("boundary = %d, want 3 (skips settle)", b)
	}

	if err := d.InstallCutover("p0", 4, 1, hasPrefix("a")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}
	st, err := d.Releasability(0)
	if err != nil {
		t.Fatalf("Releasability: %v", err)
	}
	if !st.Releasable {
		t.Fatalf("v0 should be releasable: %+v", st.Pinned)
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release: %v", err)
	}
	// After release the old predicate is gone but positions still report the
	// version that originally evaluated them.
	if v, _ := d.FilterAt("p0", 0); v != 0 {
		t.Fatalf("FilterAt(0) = %d, want 0 (historical version retained)", v)
	}
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var buf [20]byte
	i := len(buf)
	for n > 0 {
		i--
		buf[i] = byte('0' + n%10)
		n /= 10
	}
	return string(buf[i:])
}
