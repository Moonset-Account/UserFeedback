package envelope

import (
	"errors"
	"sync"
	"testing"
)

// TestConcurrentSnapshotsUseConfirmedPath: many snapshots created while a
// block is mid-migration must all pin the same confirmed path, and that path
// must remain readable after the block retires.
func TestConcurrentSnapshotsUseConfirmedPath(t *testing.T) {
	f := newFixture(t)
	f.begin(t)
	// Advance to Verified so the confirmed path is the new envelope.
	if _, err := f.mig.Advance(f.block); err != nil { // created
		t.Fatalf("created: %v", err)
	}
	if _, err := f.mig.Advance(f.block); err != nil { // verified
		t.Fatalf("verified: %v", err)
	}

	const n = 32
	var wg sync.WaitGroup
	snaps := make([]Snapshot, n)
	errs := make([]error, n)
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			snaps[i], errs[i] = f.mig.CreateSnapshot(snapID(i), f.block)
		}(i)
	}
	wg.Wait()

	for i := 0; i < n; i++ {
		if errs[i] != nil {
			t.Fatalf("snapshot %d: %v", i, errs[i])
		}
		if len(snaps[i].Envelopes) != 1 {
			t.Fatalf("snapshot %d pinned %d envelopes, want 1", i, len(snaps[i].Envelopes))
		}
	}
	// All snapshots must reference the same new envelope on the confirmed
	// path (no snapshot grabbed a stale old envelope about to be retired).
	first := snaps[0].Envelopes[0].EnvelopeID
	for i := 1; i < n; i++ {
		if snaps[i].Envelopes[0].EnvelopeID != first {
			t.Fatalf("snapshot %d pinned %q, snapshot 0 pinned %q", i, snaps[i].Envelopes[0].EnvelopeID, first)
		}
	}

	// Retire the block, then read every snapshot: they must still resolve.
	for i := 0; i < n; i++ {
		if _, err := f.mig.Advance(f.block); err != nil { // retire
			t.Fatalf("retire: %v", err)
		}
		break
	}
	for i := 0; i < n; i++ {
		key, _, err := f.mig.ReadThroughSnapshot(snapID(i))
		if err != nil {
			t.Fatalf("read snapshot %d after retirement: %v", i, err)
		}
		equalKeys(t, key, f.dataKey, "snapshot read")
	}
}

// TestSnapshotRebindOnVerification: snapshots taken before verification pin
// old envelopes, but once the new envelope is independently verified they are
// re-pointed to it, so they survive retirement.
func TestSnapshotRebindOnVerification(t *testing.T) {
	f := newFixture(t)
	f.begin(t)
	if _, err := f.mig.Advance(f.block); err != nil { // created
		t.Fatalf("created: %v", err)
	}
	snap, err := f.mig.CreateSnapshot("snap-early", f.block)
	if err != nil {
		t.Fatalf("create early snapshot: %v", err)
	}
	if len(snap.Envelopes) != 1 || snap.Envelopes[0].MasterKeyID != oldMaster {
		t.Fatalf("early snapshot should pin old master path, got %+v", snap.Envelopes)
	}
	// Pre-retirement read works.
	key, _, err := f.mig.ReadThroughSnapshot("snap-early")
	if err != nil {
		t.Fatalf("pre-retirement snapshot read: %v", err)
	}
	equalKeys(t, key, f.dataKey, "pre-retirement")

	// Complete migration (verify + retire). Verification re-points the
	// snapshot, so the old envelope is no longer the pinned path.
	if _, err := f.mig.Run(f.block); err != nil {
		t.Fatalf("run: %v", err)
	}
	rebound, ok := f.mig.Snapshot("snap-early")
	if !ok {
		t.Fatalf("snapshot vanished")
	}
	rec, _, _ := f.store.Load(f.block)
	if rec.New == nil {
		t.Fatalf("no new envelope")
	}
	if len(rebound.Envelopes) != 1 || rebound.Envelopes[0].EnvelopeID != rec.New.ID {
		t.Fatalf("snapshot not rebound to confirmed envelope: %+v", rebound.Envelopes)
	}
	key, _, err = f.mig.ReadThroughSnapshot("snap-early")
	if err != nil {
		t.Fatalf("rebound snapshot read after retirement: %v", err)
	}
	equalKeys(t, key, f.dataKey, "post-retirement rebound")
}

// TestSnapshotBlockedBlock: creating a snapshot of a blocked block fails.
func TestSnapshotBlockedBlock(t *testing.T) {
	f := newFixture(t)
	f.begin(t)
	rec, _, _ := f.store.Load(f.block)
	f.keys.CorruptEnvelope(rec.Old[0].ID)
	if _, err := f.mig.Advance(f.block); !errors.Is(err, ErrBlockUnreadable) {
		t.Fatalf("expected block, got %v", err)
	}
	if _, err := f.mig.CreateSnapshot("snap-blocked", f.block); !errors.Is(err, ErrBlockUnreadable) {
		t.Fatalf("snapshot of blocked block: want ErrBlockUnreadable, got %v", err)
	}
}

// TestSnapshotUnknownBlock and duplicate ID semantics.
func TestSnapshotUnknownBlock(t *testing.T) {
	f := newFixture(t)
	if _, err := f.mig.CreateSnapshot("s", "no-such-block"); !errors.Is(err, ErrUnknownBlock) {
		t.Fatalf("want ErrUnknownBlock, got %v", err)
	}
	f.begin(t)
	if _, err := f.mig.CreateSnapshot("", f.block); !errors.Is(err, ErrInvalidInput) {
		t.Fatalf("empty snapshot id: want ErrInvalidInput, got %v", err)
	}
	if _, _, err := f.mig.ReadThroughSnapshot("missing"); !errors.Is(err, ErrSnapshotNotFound) {
		t.Fatalf("read missing: want ErrSnapshotNotFound, got %v", err)
	}
}

// TestSnapshotRacingRetirement: snapshots created concurrently with the
// retire step must still read back the correct data key afterwards, because
// creation serializes on the block lock and verification rebinds early pins.
func TestSnapshotRacingRetirement(t *testing.T) {
	f := newFixture(t)
	f.begin(t)
	if _, err := f.mig.Advance(f.block); err != nil { // created
		t.Fatalf("created: %v", err)
	}
	if _, err := f.mig.Advance(f.block); err != nil { // verified
		t.Fatalf("verified: %v", err)
	}

	const creators = 24
	var wg sync.WaitGroup
	created := make([]bool, creators)
	wg.Add(1)
	go func() {
		defer wg.Done()
		if _, err := f.mig.Advance(f.block); err != nil { // retire, racing
			t.Errorf("retire: %v", err)
		}
	}()
	for i := 0; i < creators; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			id := "race-" + itoa(i)
			if _, err := f.mig.CreateSnapshot(id, f.block); err != nil {
				t.Errorf("snapshot %d during retire: %v", i, err)
				return
			}
			created[i] = true
		}(i)
	}
	wg.Wait()

	for i := 0; i < creators; i++ {
		if !created[i] {
			continue
		}
		key, _, err := f.mig.ReadThroughSnapshot("race-" + itoa(i))
		if err != nil {
			t.Fatalf("snapshot %d unreadable after racing retirement: %v", i, err)
		}
		equalKeys(t, key, f.dataKey, "racing snapshot")
	}
}

func snapID(i int) string {
	return string(rune('a'+i%26)) + "-" + itoa(i)
}

func itoa(i int) string {
	if i == 0 {
		return "0"
	}
	var b []byte
	for i > 0 {
		b = append([]byte{byte('0' + i%10)}, b...)
		i /= 10
	}
	return string(b)
}
