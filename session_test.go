package filterflow

import (
	"errors"
	"testing"
)

// TestStaleGenerationAckRejected is the "reconnect only accepts the current
// generation's confirmation" rule spelled out: an old session that reconnects
// without refreshing its generation cannot ack, and even a fresh handler that
// still tags receipts with the old generation has them ignored at merge time.
func TestStaleGenerationAckRejected(t *testing.T) {
	d := newTestDispatcher(t)
	store := mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 0)

	if err := d.Migrate("p0", 3); err != nil {
		t.Fatalf("Migrate: %v", err)
	}
	if err := d.CompleteMigration("p0", 3); err != nil {
		t.Fatalf("CompleteMigration: %v", err)
	}

	// The old session cannot confirm anything now.
	if err := s.Ack(2); !errors.Is(err, ErrStaleGeneration) {
		t.Fatalf("stale Ack err = %v, want ErrStaleGeneration", err)
	}

	// A stale receipt that slipped into durable storage is ignored too.
	if err := store.Append(Receipt{Partition: "p0", Kind: ReceiptAck, Through: 2, Generation: 0, Epoch: 0, Session: s.ID()}); err != nil {
		t.Fatalf("Append stale: %v", err)
	}
	boundary, _ := d.ContiguousBoundary("p0")
	if boundary != 0 {
		t.Fatalf("boundary = %d, want 0 (only current-generation ack counts)", boundary)
	}

	// The current generation confirms normally.
	fresh, err := d.Reconnect("p0", 3)
	if err != nil {
		t.Fatalf("Reconnect: %v", err)
	}
	defer fresh.Close()
	mustDeliver(t, fresh, 10)
	mustAck(t, fresh, 2)
	boundary, _ = d.ContiguousBoundary("p0")
	if boundary != 2 {
		t.Fatalf("boundary = %d, want 2", boundary)
	}
}

// TestSubscribeFromBehindBoundaryClamps shows that a session opened at an old
// offset cannot replay already-settled positions or lower the boundary.
func TestSubscribeFromBehindBoundaryClamps(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2", "a3")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 3)
	if b, _ := d.ContiguousBoundary("p0"); b != 3 {
		t.Fatalf("boundary = %d, want 3", b)
	}

	// Open a new session claiming position 0; it must be clamped past the
	// settled boundary and see nothing to deliver.
	lag, err := d.SubscribeFrom("p0", 0)
	if err != nil {
		t.Fatalf("SubscribeFrom: %v", err)
	}
	defer lag.Close()
	b := mustDeliver(t, lag, 10)
	if len(b.Deliveries) != 0 || len(b.Skipped) != 0 {
		t.Fatalf("lagging session saw %v / %v, want nothing", b.Deliveries, b.Skipped)
	}
	if b.ReadThrough != NoPosition {
		t.Fatalf("ReadThrough = %d, want NoPosition", b.ReadThrough)
	}
	// The boundary is unchanged.
	if got, _ := d.ContiguousBoundary("p0"); got != 3 {
		t.Fatalf("boundary after lagging deliver = %d, want 3", got)
	}
}

// TestAckBeyondBoundarySkipped verifies that acking a position that a session
// never read is refused, so the boundary cannot be pushed by guesswork.
func TestAckBeyondBoundarySkipped(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	// Read only the first position.
	b := mustDeliver(t, s, 1)
	if b.ReadThrough != 0 {
		t.Fatalf("ReadThrough = %d, want 0", b.ReadThrough)
	}
	if err := s.Ack(2); !errors.Is(err, ErrAckBeyondDelivered) {
		t.Fatalf("Ack past read err = %v, want ErrAckBeyondDelivered", err)
	}
}
