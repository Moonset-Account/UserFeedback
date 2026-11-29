package filterflow

import (
	"errors"
	"testing"
)

// TestReplayAfterCutoverThenAckReconciles walks the full "read tail, confirm
// front, cut over, replay, confirm again" sequence and checks the durable
// boundary and release decision at each step.
func TestReplayAfterCutoverThenAckReconciles(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	// 0:a0 1:a1 2:a2 3:x3 4:x4
	mustAppend(t, d, "p0", "a0", "a1", "a2", "x3", "x4")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	// Confirm the front only.
	mustAck(t, s, 1)
	if b, _ := d.ContiguousBoundary("p0"); b != 1 {
		t.Fatalf("boundary = %d, want 1 (a2 unconfirmed)", b)
	}

	// Cutover at 3: 0..2 stay on v0 (matches "a"), 3..4 on v1 (matches "x").
	if err := d.InstallCutover("p0", 3, 1, hasPrefix("x")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}
	// Rewound to boundary+1 = 2.
	if got := s.Cursor(); got != 2 {
		t.Fatalf("cursor = %d, want 2", got)
	}
	b := mustDeliver(t, s, 10)
	// a2 re-delivered under v0, x3/x4 under v1.
	if got, want := deliveriesPayloads(b), []string{"a2", "x3", "x4"}; !equalStrings(got, want) {
		t.Fatalf("replay = %v, want %v", got, want)
	}
	if b.Deliveries[0].Version != 0 {
		t.Fatalf("a2 version = %d, want 0", b.Deliveries[0].Version)
	}
	for _, dl := range b.Deliveries[1:] {
		if dl.Version != 1 {
			t.Fatalf("%q version = %d, want 1", dl.Message.Payload, dl.Version)
		}
	}

	// v0 is not yet releasable: a2 was re-delivered but not acknowledged, so the
	// boundary is still 1 and the v0 range [0,2] is not fully settled.
	if st, _ := d.Releasability(0); st.Releasable {
		t.Fatalf("v0 releasable before a2 confirmed: %+v", st.Pinned)
	}
	// Confirm through 2; the v0 range [0,2] is now settled.
	mustAck(t, s, 2)
	if b, _ := d.ContiguousBoundary("p0"); b != 2 {
		t.Fatalf("boundary = %d, want 2", b)
	}
	if st, _ := d.Releasability(0); !st.Releasable {
		t.Fatalf("v0 should release after a2 confirmed: %+v", st.Pinned)
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release(0): %v", err)
	}
	// The active v1 range remains unreleasable.
	if err := d.Release(1); !errors.Is(err, ErrNotReleasable) {
		t.Fatalf("Release(1) err = %v, want ErrNotReleasable", err)
	}
}

// TestAckHighRewoundOnCutover ensures a session that confirmed part of a range,
// then had its timeline rewritten by a cutover, can re-confirm the replayed
// positions without the earlier ackHigh suppressing the write.
func TestAckHighRewoundOnCutover(t *testing.T) {
	d := newTestDispatcher(t)
	store := mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2")

	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	if err := d.InstallCutover("p0", 2, 1, hasPrefix("x")); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}
	// Nothing was confirmed, so the session rewinds to 0.
	if got := s.Cursor(); got != 0 {
		t.Fatalf("cursor = %d, want 0", got)
	}
	b := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b), []string{"a0", "a1"}; !equalStrings(got, want) {
		t.Fatalf("replay = %v, want %v", got, want)
	}
	mustAck(t, s, 2)

	// The replayed acks are present and valid under the current generation.
	n := 0
	for _, r := range store.Receipts("p0") {
		if r.Kind == ReceiptAck && r.Generation == 0 && r.Epoch == 0 {
			n++
		}
	}
	if n == 0 {
		t.Fatalf("expected at least one valid replayed ack receipt")
	}
	if b, _ := d.ContiguousBoundary("p0"); b != 2 {
		t.Fatalf("boundary = %d, want 2", b)
	}
}
