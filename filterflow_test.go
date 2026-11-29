package filterflow

import (
	"errors"
	"testing"
)

func hasPrefix(pfx string) Predicate {
	return func(payload string) bool {
		return len(payload) >= len(pfx) && payload[:len(pfx)] == pfx
	}
}

func newTestDispatcher(t *testing.T) *Dispatcher {
	t.Helper()
	return New(Config{})
}

func mustCreate(t *testing.T, d *Dispatcher, id PartitionID, v0 Version, pred Predicate) *MemoryStore {
	t.Helper()
	st := NewMemoryStore()
	if err := d.CreatePartition(id, st, v0, pred); err != nil {
		t.Fatalf("CreatePartition(%s): %v", id, err)
	}
	return st
}

func mustAppend(t *testing.T, d *Dispatcher, id PartitionID, payloads ...string) []Position {
	t.Helper()
	pos, err := d.AppendBatch(id, payloads...)
	if err != nil {
		t.Fatalf("AppendBatch(%s): %v", id, err)
	}
	return pos
}

func mustDeliver(t *testing.T, s *Session, max int) Batch {
	t.Helper()
	b, err := s.Deliver(max)
	if err != nil {
		t.Fatalf("Deliver: %v", err)
	}
	return b
}

func mustAck(t *testing.T, s *Session, through Position) {
	t.Helper()
	if err := s.Ack(through); err != nil {
		t.Fatalf("Ack(%d): %v", through, err)
	}
}

func deliveriesPayloads(b Batch) []string {
	out := make([]string, len(b.Deliveries))
	for i, d := range b.Deliveries {
		out[i] = d.Message.Payload
	}
	return out
}

func equalStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func equalPositions(a, b []Position) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func TestAppendAndDeliverInOrder(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))

	mustAppend(t, d, "p0", "a1", "b2", "a3", "c4")

	s, err := d.Subscribe("p0")
	if err != nil {
		t.Fatalf("Subscribe: %v", err)
	}
	defer s.Close()

	b := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b), []string{"a1", "a3"}; !equalStrings(got, want) {
		t.Fatalf("deliveries = %v, want %v", got, want)
	}
	if got, want := b.Skipped, []Position{1, 3}; !equalPositions(got, want) {
		t.Fatalf("skipped = %v, want %v", got, want)
	}
	if b.ReadThrough != 3 {
		t.Fatalf("ReadThrough = %d, want 3", b.ReadThrough)
	}
	if !b.AtTail {
		t.Fatalf("AtTail = false, want true")
	}
	for _, dl := range b.Deliveries {
		if dl.Version != 0 {
			t.Fatalf("delivery version = %d, want 0", dl.Version)
		}
	}
}

func TestSkippedMessagesAdvanceBoundary(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "b1", "b2", "b3", "a4")

	s, err := d.Subscribe("p0")
	if err != nil {
		t.Fatalf("Subscribe: %v", err)
	}
	defer s.Close()

	// Everything before a4 is filtered out. Even with no acknowledgement, the
	// three skipped positions must move the contiguous boundary to 2.
	b := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b), []string{"a4"}; !equalStrings(got, want) {
		t.Fatalf("deliveries = %v, want %v", got, want)
	}
	boundary, err := d.ContiguousBoundary("p0")
	if err != nil {
		t.Fatalf("ContiguousBoundary: %v", err)
	}
	if boundary != 2 {
		t.Fatalf("boundary = %d, want 2 (skips advance it, a4 does not without ack)", boundary)
	}
}

func TestBoundaryStopsAtUnackedMatch(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a1", "b2", "a3")

	s, err := d.Subscribe("p0")
	if err != nil {
		t.Fatalf("Subscribe: %v", err)
	}
	defer s.Close()
	mustDeliver(t, s, 10)

	// a1 at 0 is unacknowledged, so nothing beyond it is contiguous even though
	// 1 was skipped.
	boundary, err := d.ContiguousBoundary("p0")
	if err != nil {
		t.Fatalf("ContiguousBoundary: %v", err)
	}
	if boundary != NoPosition {
		t.Fatalf("boundary = %d, want NoPosition", boundary)
	}

	mustAck(t, s, 0)
	boundary, _ = d.ContiguousBoundary("p0")
	if boundary != 1 {
		t.Fatalf("boundary after ack 0 = %d, want 1", boundary)
	}

	mustAck(t, s, 2)
	boundary, _ = d.ContiguousBoundary("p0")
	if boundary != 2 {
		t.Fatalf("boundary after ack 2 = %d, want 2", boundary)
	}
}

func TestAckNoopAndErrors(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a1", "a2")

	s, _ := d.Subscribe("p0")
	defer s.Close()

	if err := s.Ack(0); !errors.Is(err, ErrAckBeyondDelivered) {
		t.Fatalf("Ack before deliver err = %v, want ErrAckBeyondDelivered", err)
	}
	mustDeliver(t, s, 10)
	if err := s.Ack(-1); !errors.Is(err, ErrInvalidAck) {
		t.Fatalf("Ack(-1) err = %v, want ErrInvalidAck", err)
	}
	if err := s.Ack(5); !errors.Is(err, ErrAckBeyondDelivered) {
		t.Fatalf("Ack(5) err = %v, want ErrAckBeyondDelivered", err)
	}
	mustAck(t, s, 1)
	// Re-acknowledging an older position is a no-op.
	if err := s.Ack(0); err != nil {
		t.Fatalf("re-Ack older: %v", err)
	}
}

func TestFilterAtVersions(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2", "a3", "a4")

	if err := d.InstallCutover("p0", 2, 1, hasPrefix("b")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}

	want := map[Position]Version{0: 0, 1: 0, 2: 1, 3: 1, 4: 1}
	for pos, v := range want {
		got, err := d.FilterAt("p0", pos)
		if err != nil {
			t.Fatalf("FilterAt(%d): %v", pos, err)
		}
		if got != v {
			t.Fatalf("FilterAt(%d) = %d, want %d", pos, got, v)
		}
	}

	versions, err := d.Versions("p0")
	if err != nil {
		t.Fatalf("Versions: %v", err)
	}
	if len(versions) != 2 || versions[0] != 0 || versions[1] != 1 {
		t.Fatalf("Versions = %v, want [0 1]", versions)
	}
}

func TestInstallCutoverValidation(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2", "a3")

	if err := d.InstallCutover("p0", 2, 1, nil); !errors.Is(err, ErrNilPredicate) {
		t.Fatalf("nil pred err = %v, want ErrNilPredicate", err)
	}
	if err := d.InstallCutover("p0", -1, 1, hasPrefix("b")); !errors.Is(err, ErrInvalidCutover) {
		t.Fatalf("negative err = %v, want ErrInvalidCutover", err)
	}
	if err := d.InstallCutover("p0", 2, 0, hasPrefix("b")); !errors.Is(err, ErrVersionExists) {
		t.Fatalf("same version err = %v, want ErrVersionExists", err)
	}
	if err := d.InstallCutover("p0", 2, 1, hasPrefix("b")); err != nil {
		t.Fatalf("first cutover: %v", err)
	}
	// Installing version 0 (= at negative position) is rejected as non-increasing.
	if err := d.InstallCutover("p0", 3, 0, hasPrefix("c")); !errors.Is(err, ErrVersionOrder) {
		t.Fatalf("decreasing version err = %v, want ErrVersionOrder", err)
	}
	if err := d.InstallCutover("p0", 2, 2, hasPrefix("c")); !errors.Is(err, ErrCutoverConflict) {
		t.Fatalf("non-advancing cutover err = %v, want ErrCutoverConflict", err)
	}
	if err := d.InstallCutover("p0", 3, 1, hasPrefix("c")); !errors.Is(err, ErrVersionExists) {
		t.Fatalf("duplicate version err = %v, want ErrVersionExists", err)
	}
}
