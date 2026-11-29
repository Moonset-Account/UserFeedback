package filterflow

import (
	"errors"
	"fmt"
	"sync"
	"testing"
)

// TestReceiptMergeIsOrderIndependent appends acks out of order and confirms the
// merged boundary reflects the highest contiguous coverage.
func TestReceiptMergeIsOrderIndependent(t *testing.T) {
	d := newTestDispatcher(t)
	store := mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "a1", "a2", "a3")

	// Deliver receipts directly, out of order, as a replay would. a0..a2 are
	// matches that must be acked for the boundary to reach 3; a3 is the read
	// frontier only, so the boundary stops at 2.
	receipts := []Receipt{
		{Partition: "p0", Kind: ReceiptRead, Through: 3, Generation: 0, Epoch: 0, Session: 1},
		{Partition: "p0", Kind: ReceiptAck, Through: 2, Generation: 0, Epoch: 0, Session: 1},
		{Partition: "p0", Kind: ReceiptAck, Through: 0, Generation: 0, Epoch: 0, Session: 1},
		{Partition: "p0", Kind: ReceiptAck, Through: 1, Generation: 0, Epoch: 0, Session: 1},
	}
	for _, r := range receipts {
		if err := store.Append(r); err != nil {
			t.Fatalf("Append: %v", err)
		}
	}
	b, err := d.ContiguousBoundary("p0")
	if err != nil {
		t.Fatalf("ContiguousBoundary: %v", err)
	}
	if b != 2 {
		t.Fatalf("boundary = %d, want 2", b)
	}
}

// TestCombinedCutoverAndMigration runs a batch that spans a cutover on a
// partition that is mid-migration, then demonstrates which versions the merged
// receipts allow releasing.
func TestCombinedCutoverAndMigration(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustCreate(t, d, "p1", 0, hasPrefix("a"))
	// p0: 0:a0 1:b1 2:a2 3:a3   p1: 0:a0 1:a1
	mustAppend(t, d, "p0", "a0", "b1", "a2", "a3")
	mustAppend(t, d, "p1", "a0", "a1")

	// Read under v0 everywhere.
	s0, _ := d.Subscribe("p0")
	defer s0.Close()
	s1, _ := d.Subscribe("p1")
	defer s1.Close()
	mustDeliver(t, s0, 10)
	mustDeliver(t, s1, 10)

	// Confirm only position 0 of p0 (never the tail), all of p1.
	mustAck(t, s0, 0)
	mustAck(t, s1, 1)

	// Install v1 on p0 above the settled boundary. p1 is fully settled (both
	// positions acked) so a cutover there would rewrite confirmed positions and
	// is correctly rejected.
	if err := d.InstallCutover("p0", 2, 1, hasPrefix("b")); err != nil {
		t.Fatalf("cutover p0: %v", err)
	}
	if err := d.InstallCutover("p1", 0, 1, hasPrefix("b")); !errors.Is(err, ErrCutoverConflict) {
		t.Fatalf("cutover p1 err = %v, want ErrCutoverConflict", err)
	}

	// p0 goes through a migration; its old session is fenced.
	old := s0
	if err := d.Migrate("p0", 2); err != nil {
		t.Fatalf("Migrate p0: %v", err)
	}
	if err := old.Ack(3); !errors.Is(err, ErrStaleGeneration) {
		t.Fatalf("fenced old Ack err = %v, want ErrStaleGeneration", err)
	}
	if err := d.CompleteMigration("p0", 2); err != nil {
		t.Fatalf("CompleteMigration p0: %v", err)
	}

	// Positions 2 and 3 are at/after the cutover and do not match v1, so they
	// are filtered out and settle the boundary at 3 without ever being handed
	// to the new owner. The new owner therefore resumes past them at 4.
	if b, _ := d.ContiguousBoundary("p0"); b != 3 {
		t.Fatalf("p0 boundary = %d, want 3", b)
	}
	fresh, err := d.Reconnect("p0", 2)
	if err != nil {
		t.Fatalf("Reconnect: %v", err)
	}
	defer fresh.Close()
	if got := fresh.Cursor(); got != 4 {
		t.Fatalf("fresh cursor = %d, want 4", got)
	}
	// A message appended now uses v1 and is the only thing the new owner sees.
	mustAppend(t, d, "p0", "b9")
	b := mustDeliver(t, fresh, 10)
	if got, want := deliveriesPayloads(b), []string{"b9"}; !equalStrings(got, want) {
		t.Fatalf("deliveries = %v, want %v", got, want)
	}
	if b.Deliveries[0].Version != 1 {
		t.Fatalf("delivery version = %d, want 1", b.Deliveries[0].Version)
	}
	mustAck(t, fresh, 4)

	// p1 never adopted v1, and v0 is final there, so v0 cannot be released.
	if st, err := d.Releasability(0); err != nil {
		t.Fatalf("Releasability(0): %v", err)
	} else if st.Releasable {
		t.Fatalf("v0 must not be releasable while it is final on p1: %+v", st.Pinned)
	}

	// v1 is final on p0, so it cannot be released either.
	if st, err := d.Releasability(1); err != nil {
		t.Fatalf("Releasability(1): %v", err)
	} else if st.Releasable {
		t.Fatalf("v1 must not be releasable while final on p0: %+v", st.Pinned)
	}
	if err := d.Release(1); !errors.Is(err, ErrNotReleasable) {
		t.Fatalf("Release(1) err = %v, want ErrNotReleasable", err)
	}
}

// TestReleaseAfterFullDrain demonstrates the release decision after receipts
// from every partition settle the whole v0 range.
func TestReleaseAfterFullDrain(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "a", 0, hasPrefix("keep"))
	mustCreate(t, d, "b", 0, hasPrefix("keep"))
	mustAppend(t, d, "a", "keep1", "drop2", "keep3")
	mustAppend(t, d, "b", "keep1", "keep2")

	sa, _ := d.Subscribe("a")
	defer sa.Close()
	sb, _ := d.Subscribe("b")
	defer sb.Close()
	mustDeliver(t, sa, 10)
	mustDeliver(t, sb, 10)

	if err := d.InstallCutover("a", 3, 1, hasPrefix("drop")); err != nil {
		t.Fatalf("cutover a: %v", err)
	}
	if err := d.InstallCutover("b", 2, 1, hasPrefix("drop")); err != nil {
		t.Fatalf("cutover b: %v", err)
	}

	// Before any ack, v0 is pinned on both because matches are unconfirmed.
	if st, _ := d.Releasability(0); st.Releasable {
		t.Fatalf("v0 releasable before acks: %+v", st.Pinned)
	}
	// The cutover rewound both sessions to the unconfirmed prefix, so they
	// re-read from the start. Under v0:
	//   a: 0 keep1, 2 keep3 (1 drop2 skipped)
	//   b: 0 keep1, 1 keep2
	if got := sa.Cursor(); got != 0 {
		t.Fatalf("a cursor after cutover = %d, want 0", got)
	}
	mustDeliver(t, sa, 10)
	mustDeliver(t, sb, 10)
	mustAck(t, sa, 2)
	mustAck(t, sb, 1)
	st, err := d.Releasability(0)
	if err != nil {
		t.Fatalf("Releasability: %v", err)
	}
	if !st.Releasable {
		t.Fatalf("v0 should be releasable once both ranges settle: %+v", st.Pinned)
	}
	for _, pin := range st.Pinned {
		if !pin.Ready {
			t.Fatalf("pin not ready: %+v", pin)
		}
		if pin.Final {
			t.Fatalf("pin should not be final: %+v", pin)
		}
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release: %v", err)
	}
	if got := fmt.Sprint(d.ReleasedVersions()); got != "[0]" {
		t.Fatalf("ReleasedVersions = %s, want [0]", got)
	}
	// After release, appending and delivering under v1 still works.
	mustAppend(t, d, "a", "drop9")
	s2, err := d.Subscribe("a")
	if err != nil {
		t.Fatalf("Subscribe after release: %v", err)
	}
	defer s2.Close()
	b := mustDeliver(t, s2, 10)
	if got, want := deliveriesPayloads(b), []string{"drop9"}; !equalStrings(got, want) {
		t.Fatalf("post-release deliveries = %v, want %v", got, want)
	}
	if b.Deliveries[0].Version != 1 {
		t.Fatalf("post-release version = %d, want 1", b.Deliveries[0].Version)
	}
}

// TestConcurrentDeliverAck exercises the locks under -race: several sessions
// deliver and ack concurrently while appends and cutovers proceed.
func TestConcurrentDeliverAck(t *testing.T) {
	d := New(Config{DefaultBatchSize: 8})
	mustCreate(t, d, "p0", 0, func(string) bool { return true })
	mustAppend(t, d, "p0", make([]string, 200)...)

	var wg sync.WaitGroup
	for w := 0; w < 8; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			s, err := d.Subscribe("p0")
			if err != nil {
				t.Errorf("Subscribe: %v", err)
				return
			}
			defer s.Close()
			for {
				b, err := s.Deliver(8)
				if err != nil {
					t.Errorf("Deliver: %v", err)
					return
				}
				if len(b.Deliveries) > 0 {
					last := b.Deliveries[len(b.Deliveries)-1].Message.Position
					if err := s.Ack(last); err != nil {
						t.Errorf("Ack: %v", err)
						return
					}
				}
				if b.AtTail {
					return
				}
			}
		}()
	}
	wg.Add(1)
	go func() {
		defer wg.Done()
		for i := 0; i < 50; i++ {
			_, _ = d.ContiguousBoundary("p0")
			_, _ = d.Versions("p0")
			_, _ = d.Releasability(0)
		}
	}()
	wg.Wait()
}

// TestConcurrentCutoverBeforeDelivery shows a cutover installed while no
// delivery has started; then several sessions deliver concurrently across the
// cutover and confirm without races.
func TestConcurrentCutoverBeforeDelivery(t *testing.T) {
	d := New(Config{DefaultBatchSize: 8})
	mustCreate(t, d, "p0", 0, func(p string) bool { return p[0] == 'a' })
	payloads := make([]string, 120)
	for i := range payloads {
		if i%2 == 0 {
			payloads[i] = "a" + itoa(i)
		} else {
			payloads[i] = "b" + itoa(i)
		}
	}
	mustAppend(t, d, "p0", payloads...)
	// v0 keeps even positions (a), v1 keeps the odd ones (b).
	if err := d.InstallCutover("p0", 60, 1, func(p string) bool { return p[0] == 'b' }); err != nil {
		t.Fatalf("InstallCutover: %v", err)
	}

	var wg sync.WaitGroup
	for w := 0; w < 6; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			s, err := d.Subscribe("p0")
			if err != nil {
				t.Errorf("Subscribe: %v", err)
				return
			}
			defer s.Close()
			for {
				b, err := s.Deliver(8)
				if err != nil {
					t.Errorf("Deliver: %v", err)
					return
				}
				if b.ReadThrough >= 0 {
					if err := s.Ack(b.ReadThrough); err != nil {
						t.Errorf("Ack: %v", err)
						return
					}
				}
				if b.AtTail {
					return
				}
			}
		}()
	}
	wg.Wait()
}
