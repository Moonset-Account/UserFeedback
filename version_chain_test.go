package filterflow

import (
	"errors"
	"testing"
)

// TestVersionChainRelease drives three generations of a filter on one partition
// and shows the release decision walking forward as durable confirmations
// accumulate. This is the "which versions can actually be released after merging
// receipts" demonstration in its most general form.
func TestVersionChainRelease(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("v0"))

	// v0 covers [0,2): positions 0,1.  v1 covers [2,4): 2,3.  v2 covers 4+.
	mustAppend(t, d, "p0", "v0a", "v0b", "v1a", "v1b", "v2a")
	if err := d.InstallCutover("p0", 2, 1, hasPrefix("v1")); err != nil {
		t.Fatalf("cutover v1: %v", err)
	}
	if err := d.InstallCutover("p0", 4, 2, hasPrefix("v2")); err != nil {
		t.Fatalf("cutover v2: %v", err)
	}

	s, _ := d.Subscribe("p0")
	defer s.Close()
	b := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b), []string{"v0a", "v0b", "v1a", "v1b", "v2a"}; !equalStrings(got, want) {
		t.Fatalf("deliveries = %v, want %v", got, want)
	}
	wantV := []Version{0, 0, 1, 1, 2}
	for i, dl := range b.Deliveries {
		if dl.Version != wantV[i] {
			t.Fatalf("delivery %q version = %d, want %d", dl.Message.Payload, dl.Version, wantV[i])
		}
	}

	// Nothing confirmed: no version releasable, v2 is active everywhere.
	for v := Version(0); v <= 2; v++ {
		st, err := d.Releasability(v)
		if err != nil {
			t.Fatalf("Releasability(%d): %v", v, err)
		}
		if st.Releasable {
			t.Fatalf("v%d releasable before any ack: %+v", v, st.Pinned)
		}
	}

	// Confirm through position 1: only the v0 range settles, so v0 releases.
	mustAck(t, s, 1)
	if st, _ := d.Releasability(0); !st.Releasable {
		t.Fatalf("v0 should release after ack 1: %+v", st.Pinned)
	}
	if st, _ := d.Releasability(1); st.Releasable {
		t.Fatalf("v1 should still be pinned: %+v", st.Pinned)
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release(0): %v", err)
	}

	// Confirm through position 3: the v1 range settles and releases.
	mustAck(t, s, 3)
	if st, _ := d.Releasability(1); !st.Releasable {
		t.Fatalf("v1 should release after ack 3: %+v", st.Pinned)
	}
	if err := d.Release(1); err != nil {
		t.Fatalf("Release(1): %v", err)
	}
	// v2 is active and must not release even after full confirmation.
	mustAck(t, s, 4)
	if err := d.Release(2); !errors.Is(err, ErrNotReleasable) {
		t.Fatalf("Release(2) err = %v, want ErrNotReleasable", err)
	}
	if got := d.ReleasedVersions(); len(got) != 2 || got[0] != 0 || got[1] != 1 {
		t.Fatalf("ReleasedVersions = %v, want [0 1]", got)
	}

	// Historical mapping is preserved after release.
	for pos, want := range map[Position]Version{0: 0, 1: 0, 2: 1, 3: 1, 4: 2} {
		if got, _ := d.FilterAt("p0", pos); got != want {
			t.Fatalf("FilterAt(%d) = %d, want %d", pos, got, want)
		}
	}

	// New appends still use the active filter and deliver correctly.
	mustAppend(t, d, "p0", "v2b")
	b2 := mustDeliver(t, s, 10)
	if got, want := deliveriesPayloads(b2), []string{"v2b"}; !equalStrings(got, want) {
		t.Fatalf("post-release deliveries = %v, want %v", got, want)
	}
	if b2.Deliveries[0].Version != 2 {
		t.Fatalf("post-release version = %d, want 2", b2.Deliveries[0].Version)
	}
}

// TestReleasedVersionCannotBeReinstalled confirms a retired version number is
// rejected on a later cutover.
func TestReleasedVersionCannotBeReinstalled(t *testing.T) {
	d := newTestDispatcher(t)
	mustCreate(t, d, "p0", 0, hasPrefix("a"))
	mustAppend(t, d, "p0", "a0", "b1", "b2")
	s, _ := d.Subscribe("p0")
	defer s.Close()
	mustDeliver(t, s, 10)
	mustAck(t, s, 2)

	if err := d.InstallCutover("p0", 3, 1, hasPrefix("b")); err != nil {
		t.Fatalf("cutover: %v", err)
	}
	if err := d.Release(0); err != nil {
		t.Fatalf("Release(0): %v", err)
	}
	// Reinstalling version 0 is refused; so is any version below the current
	// newest (1).
	if err := d.InstallCutover("p0", 5, 0, hasPrefix("a")); !errors.Is(err, ErrVersionOrder) {
		t.Fatalf("reinstall v0 err = %v, want ErrVersionOrder", err)
	}
}
