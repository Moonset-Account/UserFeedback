package badsector_test

import (
	"bytes"
	"errors"
	"testing"

	"badsector"
)

func TestFaultRemapWithSalvagedDataAndDuplicateReplay(t *testing.T) {
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 3, SparePerTrack: 2, SectorSize: 32}
	d, path := newTestDisk(t, g, nil)

	original := patternFor(1, g.SectorSize)
	mustWrite(t, d, 1, original)

	// Upper layer recovers the sector and applies ECC-style correction.
	recovered := mustRead(t, d, 1)
	corrected := append([]byte(nil), recovered...)
	corrected[5] ^= 0xff

	res := mustInject(t, d, p(0, 1), corrected)
	if res.Duplicate || res.AffectedLBA != 1 || !res.Recovered || res.Unreadable || res.SpareExhausted {
		t.Fatalf("unexpected first fault result: %+v", res)
	}
	assertPhys(t, res.RemappedTo, p(0, 3), "remap target")

	got := mustRead(t, d, 1)
	assertBytes(t, got, corrected, "remapped sector content")
	if backing, ok := d.LocateLBA(1); !ok || backing != p(0, 3) {
		t.Fatalf("LBA1 after remap = (%s,%v), want (0:3,true)", backing, ok)
	}
	if lba, ok := d.LocatePhysical(p(0, 1)); ok || lba != 0 {
		t.Fatalf("failed slot still maps: (%d,%v)", lba, ok)
	}
	if lba, ok := d.LocatePhysical(p(0, 3)); !ok || lba != 1 {
		t.Fatalf("new spare reverse map = (%d,%v), want (1,true)", lba, ok)
	}
	if _, err := d.ReadPhysical(p(0, 1)); !errors.Is(err, badsector.ErrBadPosition) {
		t.Fatalf("ReadPhysical(bad) err = %v, want ErrBadPosition", err)
	}
	raw, err := d.ReadPhysicalRaw(p(0, 3))
	if err != nil {
		t.Fatal(err)
	}
	assertBytes(t, raw, corrected, "raw bytes at remap target")
	free, err := d.FreeSpares(0)
	if err != nil {
		t.Fatal(err)
	}
	assertPhysSlice(t, free, []badsector.Phys{p(0, 4)}, "free spares after one remap")
	assertPhysSlice(t, d.BadPositions(), []badsector.Phys{p(0, 1)}, "bad positions")

	// Duplicate notifications (same event redelivered, with or without data)
	// must be idempotent: no second remap, no spare consumed.
	dup1 := mustInject(t, d, p(0, 1), corrected)
	if !dup1.Duplicate || dup1.RemappedTo != nil || dup1.AffectedLBA != -1 {
		t.Fatalf("duplicate result = %+v", dup1)
	}
	dup2 := mustInject(t, d, p(0, 1), nil)
	if !dup2.Duplicate {
		t.Fatalf("second duplicate result = %+v, want Duplicate=true", dup2)
	}
	if backing, ok := d.LocateLBA(1); !ok || backing != p(0, 3) {
		t.Fatalf("mapping changed after duplicates: (%s,%v)", backing, ok)
	}
	assertPhysSlice(t, mustFree(t, d, 0), []badsector.Phys{p(0, 4)}, "free spares after duplicates")

	// Reopen and replay the known-bad notification: state survives and the
	// replayed duplicate is still a no-op.
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	assertBytes(t, mustRead(t, d2, 1), corrected, "remapped sector after reopen")
	if backing, ok := d2.LocateLBA(1); !ok || backing != p(0, 3) {
		t.Fatalf("LBA1 after reopen = (%s,%v)", backing, ok)
	}
	assertPhysSlice(t, d2.BadPositions(), []badsector.Phys{p(0, 1)}, "bad set after reopen")
	rep := mustInject(t, d2, p(0, 1), nil)
	if !rep.Duplicate {
		t.Fatalf("replayed fault after reopen not duplicate: %+v", rep)
	}
	assertBytes(t, mustRead(t, d2, 1), corrected, "sector after replayed duplicate")
}

func TestFaultWithoutRecoveryMarksUnreadableAndWriteRevives(t *testing.T) {
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 3, SparePerTrack: 2, SectorSize: 32}
	d, path := newTestDisk(t, g, nil)

	original := patternFor(0, g.SectorSize)
	mustWrite(t, d, 0, original)

	res := mustInject(t, d, p(0, 0), nil)
	if !res.Unreadable || res.Recovered || res.SpareExhausted || res.RemappedTo != nil || res.AffectedLBA != 0 {
		t.Fatalf("no-recovery result = %+v", res)
	}
	if _, err := d.Read(0); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("Read after loss err = %v, want ErrUnreadable", err)
	}
	info, err := d.Info(0)
	if err != nil {
		t.Fatal(err)
	}
	if info.Readable || info.Backing != p(0, 0) {
		t.Fatalf("Info(0) = %+v, want Readable=false Backing=(0,0)", info)
	}
	if backing, ok := d.LocateLBA(0); ok || backing != p(0, 0) {
		t.Fatalf("LocateLBA(0) = (%s,%v), want (0:0,false)", backing, ok)
	}

	// Persisted unreadable state survives reopen.
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	if _, err := d2.Read(0); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("Read after reopen err = %v, want ErrUnreadable", err)
	}
	info2, _ := d2.Info(0)
	if info2.Readable {
		t.Fatal("LBA0 should still be unreadable after reopen")
	}

	// A fresh write revives the LBA on the first free spare.
	fresh := patternFor(99, g.SectorSize)
	mustWrite(t, d2, 0, fresh)
	assertBytes(t, mustRead(t, d2, 0), fresh, "revived sector content")
	if backing, ok := d2.LocateLBA(0); !ok || backing != p(0, 3) {
		t.Fatalf("revived LBA0 backing = (%s,%v), want (0:3,true)", backing, ok)
	}
	if err := d2.Close(); err != nil {
		t.Fatal(err)
	}
	d3 := reopenDisk(t, path)
	assertBytes(t, mustRead(t, d3, 0), fresh, "revived sector after second reopen")
	if backing, ok := d3.LocateLBA(0); !ok || backing != p(0, 3) {
		t.Fatalf("revived mapping after reopen = (%s,%v)", backing, ok)
	}
}

func TestConsecutiveBadPositionsCascadeAndTrackExhaustion(t *testing.T) {
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 2, SparePerTrack: 3, SectorSize: 16}
	d, path := newTestDisk(t, g, nil)

	pat0 := patternFor(0, g.SectorSize)
	pat1 := patternFor(1, g.SectorSize)
	mustWrite(t, d, 0, pat0)
	mustWrite(t, d, 1, pat1)

	// Event 1: data slot 0 (LBA0) fails -> spare slot 2.
	r1 := mustInject(t, d, p(0, 0), mustRead(t, d, 0))
	assertPhys(t, r1.RemappedTo, p(0, 2), "event1 target")
	// Event 2: data slot 1 (LBA1) fails -> spare slot 3.
	r2 := mustInject(t, d, p(0, 1), mustRead(t, d, 1))
	assertPhys(t, r2.RemappedTo, p(0, 3), "event2 target")
	// Event 3: the spare now hosting LBA0 (slot 2) fails again -> slot 4.
	r3 := mustInject(t, d, p(0, 2), mustRead(t, d, 0))
	assertPhys(t, r3.RemappedTo, p(0, 4), "event3 cascade target")
	// Event 4: the spare hosting LBA1 (slot 3) fails; slots 2/3 are bad and
	// slot 4 is occupied, so the track pool is exhausted -> LBA1 unreadable.
	r4 := mustInject(t, d, p(0, 3), mustRead(t, d, 1))
	if r4.RemappedTo != nil || !r4.Unreadable || !r4.SpareExhausted || r4.AffectedLBA != 1 {
		t.Fatalf("event4 result = %+v", r4)
	}
	if _, err := d.Read(1); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("LBA1 read err = %v, want ErrUnreadable", err)
	}
	// Event 5: the last good backing (slot 4, LBA0) fails too; no spare left.
	r5 := mustInject(t, d, p(0, 4), mustRead(t, d, 0))
	if r5.RemappedTo != nil || !r5.Unreadable || !r5.SpareExhausted || r5.AffectedLBA != 0 {
		t.Fatalf("event5 result = %+v", r5)
	}
	if _, err := d.Read(0); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("LBA0 read err = %v, want ErrUnreadable", err)
	}

	assertPhysSlice(t, d.BadPositions(),
		[]badsector.Phys{p(0, 0), p(0, 1), p(0, 2), p(0, 3), p(0, 4)},
		"all track slots defective")
	free, err := d.FreeSpares(0)
	if err != nil {
		t.Fatal(err)
	}
	if len(free) != 0 {
		t.Fatalf("FreeSpares = %v, want empty", free)
	}
	// No spare means even a fresh write cannot revive either LBA.
	if err := d.Write(0, pat0); !errors.Is(err, badsector.ErrSpareExhausted) {
		t.Fatalf("Write LBA0 after exhaustion err = %v, want ErrSpareExhausted", err)
	}
	if err := d.Write(1, pat1); !errors.Is(err, badsector.ErrSpareExhausted) {
		t.Fatalf("Write LBA1 after exhaustion err = %v, want ErrSpareExhausted", err)
	}

	// The whole catastrophic sequence is persisted and replayable.
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	for lba := 0; lba < 2; lba++ {
		if _, err := d2.Read(lba); !errors.Is(err, badsector.ErrUnreadable) {
			t.Fatalf("after reopen LBA%d err = %v, want ErrUnreadable", lba, err)
		}
	}
	assertPhysSlice(t, d2.BadPositions(),
		[]badsector.Phys{p(0, 0), p(0, 1), p(0, 2), p(0, 3), p(0, 4)},
		"bad set after reopen")
	if rep := mustInject(t, d2, p(0, 4), nil); !rep.Duplicate {
		t.Fatalf("replayed last fault = %+v, want duplicate", rep)
	}
}

func TestExhaustionWithRecoveredDataAndSingleSpare(t *testing.T) {
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 1, SparePerTrack: 1, SectorSize: 64}
	d, path := newTestDisk(t, g, nil)

	pat := patternFor(0, g.SectorSize)
	mustWrite(t, d, 0, pat)

	r1 := mustInject(t, d, p(0, 0), mustRead(t, d, 0))
	assertPhys(t, r1.RemappedTo, p(0, 1), "only spare target")
	assertBytes(t, mustRead(t, d, 0), pat, "data on only spare")

	// The sole spare itself fails with recovered data in hand, but no spare
	// remains: the sector must be marked unreadable rather than lost silently.
	r2 := mustInject(t, d, p(0, 1), mustRead(t, d, 0))
	if !r2.SpareExhausted || !r2.Unreadable || r2.RemappedTo != nil {
		t.Fatalf("second fault result = %+v", r2)
	}
	if _, err := d.Read(0); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("read err = %v, want ErrUnreadable", err)
	}
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	if _, err := d2.Read(0); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("after reopen read err = %v, want ErrUnreadable", err)
	}
}

func TestZeroSpareTrackBoundary(t *testing.T) {
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 2, SparePerTrack: 0, SectorSize: 16}
	d, _ := newTestDisk(t, g, nil)
	mustWrite(t, d, 0, patternFor(0, g.SectorSize))

	res := mustInject(t, d, p(0, 0), mustRead(t, d, 0))
	if !res.SpareExhausted || !res.Unreadable {
		t.Fatalf("zero-spare fault = %+v, want exhausted+unreadable", res)
	}
	if _, err := d.Read(0); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("read err = %v", err)
	}
	if err := d.Write(0, patternFor(1, g.SectorSize)); !errors.Is(err, badsector.ErrSpareExhausted) {
		t.Fatalf("write revive err = %v, want ErrSpareExhausted", err)
	}

	// Any factory defect is uncompensatable with zero spares.
	dir := t.TempDir()
	_, err := badsector.Create(dir+"/x.img", g, []badsector.Phys{p(0, 0)})
	if !errors.Is(err, badsector.ErrFactoryTooMany) {
		t.Fatalf("Create with factory bad and no spares err = %v", err)
	}
}

func TestFaultOnFreeSpareOnlyRecordsDefect(t *testing.T) {
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 3, SparePerTrack: 2, SectorSize: 32}
	// A factory defect in the spare area (slot 4) reduces the pool but does
	// not shift the identity data mapping; spare slot 3 remains free.
	d, path := newTestDisk(t, g, []badsector.Phys{p(0, 4)})

	for lba := 0; lba < 3; lba++ {
		if b, ok := d.LocateLBA(lba); !ok || b != p(0, lba) {
			t.Fatalf("LBA%d initial = (%s,%v), want (0:%d,true)", lba, b, ok, lba)
		}
	}
	assertPhysSlice(t, mustFree(t, d, 0), []badsector.Phys{p(0, 3)}, "free spares before runtime fault")

	// Failing the genuinely free spare (0,3) affects no logical sector.
	res := mustInject(t, d, p(0, 3), nil)
	if res.Duplicate || res.AffectedLBA != -1 || res.Unreadable || res.RemappedTo != nil {
		t.Fatalf("free spare fault result = %+v", res)
	}
	assertPhysSlice(t, mustFree(t, d, 0), nil, "free spares after free-spare fault")
	if _, ok := d.LocatePhysical(p(0, 3)); ok {
		t.Fatal("failed free spare should not map to any LBA")
	}
	// Factory-bad position notified at runtime is a duplicate.
	fbDup := mustInject(t, d, p(0, 4), nil)
	if !fbDup.Duplicate {
		t.Fatalf("factory bad notification should be duplicate, got %+v", fbDup)
	}
	// Existing logical mappings are untouched and still readable.
	for lba := 0; lba < 3; lba++ {
		if b, ok := d.LocateLBA(lba); !ok || b != p(0, lba) {
			t.Fatalf("LBA%d mapping changed to (%s,%v)", lba, b, ok)
		}
	}

	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	assertPhysSlice(t, d2.BadPositions(), []badsector.Phys{p(0, 3), p(0, 4)}, "bad set after reopen")
	assertPhysSlice(t, mustFree(t, d2, 0), nil, "free spares after reopen")
	for lba := 0; lba < 3; lba++ {
		if b, ok := d2.LocateLBA(lba); !ok || b != p(0, lba) {
			t.Fatalf("LBA%d after reopen = (%s,%v)", lba, b, ok)
		}
	}
}

func TestInterleavedFaultsWritesAndCrossTrackIsolation(t *testing.T) {
	g := badsector.Geometry{Tracks: 3, DataPerTrack: 3, SparePerTrack: 2, SectorSize: 64}
	d, path := newTestDisk(t, g, nil)

	original := make(map[int][]byte)
	for lba := 0; lba < g.LBACount(); lba++ {
		original[lba] = patternFor(lba, g.SectorSize)
		mustWrite(t, d, lba, original[lba])
	}

	// Track 2: LBA6 backs (2,0); fail it with recovery -> first spare (2,3).
	r20 := mustInject(t, d, p(2, 0), mustRead(t, d, 6))
	assertPhys(t, r20.RemappedTo, p(2, 3), "track2 remap")
	// Then the other track-2 spare (2,4) fails while free.
	r24 := mustInject(t, d, p(2, 4), nil)
	if r24.AffectedLBA != -1 {
		t.Fatalf("(2,4) should be free: %+v", r24)
	}
	// Track 0 and track 1 failures consume only their own spares.
	r01 := mustInject(t, d, p(0, 1), mustRead(t, d, 1))
	assertPhys(t, r01.RemappedTo, p(0, 3), "track0 remap")
	r10 := mustInject(t, d, p(1, 0), mustRead(t, d, 3))
	assertPhys(t, r10.RemappedTo, p(1, 3), "track1 remap")

	// Interleaved writes, including writes to remapped sectors.
	updatedLBA1 := patternFor(101, g.SectorSize)
	mustWrite(t, d, 1, updatedLBA1) // now at (0,3)
	updatedLBA6 := patternFor(202, g.SectorSize)
	mustWrite(t, d, 6, updatedLBA6) // now at (2,3)
	updatedLBA7 := bytes.Repeat([]byte{0x77}, g.SectorSize)
	mustWrite(t, d, 7, updatedLBA7) // still at (2,1)

	// Track 2's remap target (2,3) fails again; its only remaining spare
	// candidate (2,4) is already bad -> exhaustion, LBA6 unreadable.
	r23 := mustInject(t, d, p(2, 3), mustRead(t, d, 6))
	if !r23.SpareExhausted || !r23.Unreadable || r23.AffectedLBA != 6 {
		t.Fatalf("track2 cascade result = %+v", r23)
	}

	// Pool accounting is per track: other tracks still have their second spare.
	assertPhysSlice(t, mustFree(t, d, 0), []badsector.Phys{p(0, 4)}, "track0 free")
	assertPhysSlice(t, mustFree(t, d, 1), []badsector.Phys{p(1, 4)}, "track1 free")
	assertPhysSlice(t, mustFree(t, d, 2), nil, "track2 exhausted")

	// Readable sectors carry the latest writes; the lost one errors.
	assertBytes(t, mustRead(t, d, 1), updatedLBA1, "updated LBA1")
	assertBytes(t, mustRead(t, d, 7), updatedLBA7, "updated LBA7")
	assertBytes(t, mustRead(t, d, 8), original[8], "untouched LBA8")
	if _, err := d.Read(6); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("LBA6 err = %v, want ErrUnreadable", err)
	}
	assertBytes(t, mustRead(t, d, 0), original[0], "track0 LBA0 untouched")
	assertBytes(t, mustRead(t, d, 3), original[3], "track1 LBA3 preserved via remap")

	// Reopen and verify the whole interleaved outcome.
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	assertBytes(t, mustRead(t, d2, 1), updatedLBA1, "LBA1 after reopen")
	assertBytes(t, mustRead(t, d2, 7), updatedLBA7, "LBA7 after reopen")
	assertBytes(t, mustRead(t, d2, 8), original[8], "LBA8 after reopen")
	assertBytes(t, mustRead(t, d2, 3), original[3], "LBA3 after reopen")
	if _, err := d2.Read(6); !errors.Is(err, badsector.ErrUnreadable) {
		t.Fatalf("LBA6 after reopen err = %v", err)
	}
	assertPhysSlice(t, mustFree(t, d2, 2), nil, "track2 still exhausted after reopen")
	assertPhysSlice(t, d2.BadPositions(),
		[]badsector.Phys{p(0, 1), p(1, 0), p(2, 0), p(2, 3), p(2, 4)},
		"interleaved bad set")
}

// runReplayScript creates a fresh image, writes canonical patterns and plays
// one fixed fault script. Recovered bytes are the canonical sector patterns
// (equal to the data the upper layer could salvage), so the script is fully
// deterministic and can be replayed on independent images.
func runReplayScript(t *testing.T, path string) *badsector.Disk {
	t.Helper()
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 3, SparePerTrack: 3, SectorSize: 24}
	d, err := badsector.Create(path, g, nil)
	if err != nil {
		t.Fatal(err)
	}
	for lba := 0; lba < g.LBACount(); lba++ {
		mustWrite(t, d, lba, patternFor(lba, g.SectorSize))
	}

	// LBA0: (0,0) -> spare (0,3); then that spare fails again -> (0,4).
	r := mustInject(t, d, p(0, 0), patternFor(0, g.SectorSize))
	assertPhys(t, r.RemappedTo, p(0, 3), "script step1")
	r = mustInject(t, d, p(0, 3), patternFor(0, g.SectorSize))
	assertPhys(t, r.RemappedTo, p(0, 4), "script step2 cascade")

	// LBA1: (0,1) -> last free spare (0,5); then (0,5) fails with no pool.
	r = mustInject(t, d, p(0, 1), patternFor(1, g.SectorSize))
	assertPhys(t, r.RemappedTo, p(0, 5), "script step3")
	r = mustInject(t, d, p(0, 5), patternFor(1, g.SectorSize))
	if !r.SpareExhausted || !r.Unreadable {
		t.Fatalf("script step4 result = %+v", r)
	}

	// LBA2 fails without recovery; track is fully exhausted.
	r = mustInject(t, d, p(0, 2), nil)
	if !r.Unreadable || !r.SpareExhausted {
		t.Fatalf("script step5 result = %+v", r)
	}

	// Redelivery of the very first notification is a no-op duplicate.
	if dup := mustInject(t, d, p(0, 0), nil); !dup.Duplicate {
		t.Fatalf("script step6 not duplicate: %+v", dup)
	}
	return d
}

func TestFaultScriptDeterministicReplay(t *testing.T) {
	dir := t.TempDir()
	dA := runReplayScript(t, dir+"/a.img")
	dB := runReplayScript(t, dir+"/b.img")

	// Two independent replays converge to identical mapping and defect state.
	ma := dA.MapSnapshot()
	mb := dB.MapSnapshot()
	if len(ma) != len(mb) {
		t.Fatalf("map lengths differ %d vs %d", len(ma), len(mb))
	}
	for i := range ma {
		if ma[i] != mb[i] {
			t.Fatalf("entry %d differs: %+v vs %+v", i, ma[i], mb[i])
		}
	}
	assertPhysSlice(t, dA.BadPositions(), dB.BadPositions(), "replayed bad sets")
	assertPhysSlice(t, dA.BadPositions(),
		[]badsector.Phys{p(0, 0), p(0, 1), p(0, 2), p(0, 3), p(0, 5)},
		"script final bad set (0:4 survives as LBA0 backing)")

	// Exact final outcome of the script on disk A.
	if b, ok := dA.LocateLBA(0); !ok || b != p(0, 4) {
		t.Fatalf("script final LBA0 = (%s,%v), want (0:4,true)", b, ok)
	}
	assertBytes(t, mustRead(t, dA, 0), patternFor(0, 24), "script LBA0 data")
	for _, lba := range []int{1, 2} {
		if _, err := dA.Read(lba); !errors.Is(err, badsector.ErrUnreadable) {
			t.Fatalf("script final LBA%d err = %v, want ErrUnreadable", lba, err)
		}
	}
	if free := mustFree(t, dA, 0); len(free) != 0 {
		t.Fatalf("script final free spares = %v, want empty", free)
	}
	if err := dA.Close(); err != nil {
		t.Fatal(err)
	}
	if err := dB.Close(); err != nil {
		t.Fatal(err)
	}

	// The replayed script's final state is also durable in the image.
	dC := reopenDisk(t, dir+"/a.img")
	assertBytes(t, mustRead(t, dC, 0), patternFor(0, 24), "script LBA0 after reopen")
	for _, lba := range []int{1, 2} {
		if _, err := dC.Read(lba); !errors.Is(err, badsector.ErrUnreadable) {
			t.Fatalf("after reopen script LBA%d err = %v", lba, err)
		}
	}
	assertPhysSlice(t, dC.BadPositions(),
		[]badsector.Phys{p(0, 0), p(0, 1), p(0, 2), p(0, 3), p(0, 5)},
		"script bad set after reopen")
}

func mustFree(t *testing.T, d *badsector.Disk, track int) []badsector.Phys {
	t.Helper()
	free, err := d.FreeSpares(track)
	if err != nil {
		t.Fatalf("FreeSpares(%d): %v", track, err)
	}
	return free
}
