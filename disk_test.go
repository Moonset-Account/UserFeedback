package badsector_test

import (
	"errors"
	"os"
	"path/filepath"
	"testing"

	"badsector"
)

func TestInitialMappingIsIdentityAndZeroed(t *testing.T) {
	g := badsector.Geometry{Tracks: 2, DataPerTrack: 4, SparePerTrack: 2, SectorSize: 64}
	d, _ := newTestDisk(t, g, nil)

	if d.LBACount() != 8 {
		t.Fatalf("LBACount = %d, want 8", d.LBACount())
	}
	if d.SectorSize() != 64 {
		t.Fatalf("SectorSize = %d, want 64", d.SectorSize())
	}

	// Without factory defects the initial map is the identity map:
	// track t, data slot i hosts LBA t*DataPerTrack+i.
	for tr := 0; tr < g.Tracks; tr++ {
		for i := 0; i < g.DataPerTrack; i++ {
			lba := tr*g.DataPerTrack + i
			want := p(tr, i)
			got, ok := d.LocateLBA(lba)
			if !ok || got != want {
				t.Fatalf("LocateLBA(%d) = (%s,%v), want (%s,true)", lba, got, ok, want)
			}
			back, ok := d.LocatePhysical(want)
			if !ok || back != lba {
				t.Fatalf("LocatePhysical(%s) = (%d,%v), want (%d,true)", want, back, ok, lba)
			}
			b := mustRead(t, d, lba)
			for j, v := range b {
				if v != 0 {
					t.Fatalf("initial sector lba %d byte %d = %d, want 0", lba, j, v)
				}
			}
		}
		free, err := d.FreeSpares(tr)
		if err != nil {
			t.Fatal(err)
		}
		assertPhysSlice(t, free, []badsector.Phys{p(tr, 4), p(tr, 5)}, "free spares")
	}

	if got := d.BadPositions(); len(got) != 0 {
		t.Fatalf("BadPositions = %v, want empty", got)
	}
}

func TestFactoryBadSkippedInPhysicalOrderFromSameTrackSpare(t *testing.T) {
	g := badsector.Geometry{Tracks: 2, DataPerTrack: 4, SparePerTrack: 3, SectorSize: 32}
	// Track 0: data slot 1 is factory-bad and spare slot D+1=5 is factory-bad.
	// Duplicate and unsorted entries must be de-duplicated and normalized.
	factory := []badsector.Phys{p(0, 5), p(0, 1), p(0, 1), p(0, 5)}
	d, _ := newTestDisk(t, g, factory)

	wantMap := map[int]badsector.Phys{
		0: p(0, 0), // slot 0 good            -> LBA0
		1: p(0, 2), // slot 1 bad, slot 2 good -> LBA1
		2: p(0, 3), // slot 3                  -> LBA2
		3: p(0, 4), // first spare (slot 4)    -> LBA3, compensates bad data slot 1
		4: p(1, 0),
		5: p(1, 1),
		6: p(1, 2),
		7: p(1, 3),
	}
	for lba, want := range wantMap {
		got, ok := d.LocateLBA(lba)
		if !ok || got != want {
			t.Fatalf("LBA %d: got (%s,%v), want (%s,true)", lba, got, ok, want)
		}
		if back, ok := d.LocatePhysical(want); !ok || back != lba {
			t.Fatalf("reverse map %s: got (%d,%v), want (%d,true)", want, back, ok, lba)
		}
	}

	assertPhysSlice(t, d.BadPositions(), []badsector.Phys{p(0, 1), p(0, 5)}, "bad positions")
	assertPhysSlice(t, d.FactoryBad(), []badsector.Phys{p(0, 1), p(0, 5)}, "factory bad")

	free0, err := d.FreeSpares(0)
	if err != nil {
		t.Fatal(err)
	}
	// Spare slots of track 0 are 4 (used by LBA3), 5 (factory bad), 6 (free).
	assertPhysSlice(t, free0, []badsector.Phys{p(0, 6)}, "track0 free spares")
	free1, err := d.FreeSpares(1)
	if err != nil {
		t.Fatal(err)
	}
	assertPhysSlice(t, free1, []badsector.Phys{p(1, 4), p(1, 5), p(1, 6)}, "track1 free spares")

	// Writing LBA1 must land on physical slot (0,2), not on the skipped (0,1).
	data := patternFor(1, g.SectorSize)
	mustWrite(t, d, 1, data)
	raw, err := d.ReadPhysicalRaw(p(0, 2))
	if err != nil {
		t.Fatal(err)
	}
	assertBytes(t, raw, data, "raw bytes at remapped-format slot (0,2)")
	if rawBad, err := d.ReadPhysical(p(0, 1)); !errors.Is(err, badsector.ErrBadPosition) {
		t.Fatalf("ReadPhysical(factory bad) err = %v, want ErrBadPosition", err)
	} else if rawBad != nil {
		t.Fatalf("ReadPhysical on bad position returned bytes")
	}
}

func TestCreateRejectsFactoryDefectsBeyondSpareCapacity(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "overbad.img")
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 4, SparePerTrack: 1, SectorSize: 16}
	// Two defective slots in a track with only one spare: only 3 good slots
	// remain for 4 logical sectors.
	_, err := badsector.Create(path, g, []badsector.Phys{p(0, 1), p(0, 4)})
	if !errors.Is(err, badsector.ErrFactoryTooMany) {
		t.Fatalf("Create error = %v, want ErrFactoryTooMany", err)
	}
	if _, statErr := os.Stat(path); !os.IsNotExist(statErr) {
		t.Fatalf("partial image should be removed, stat err = %v", statErr)
	}

	// Exactly at the limit is accepted: one factory defect, one spare.
	okPath := filepath.Join(dir, "atlimit.img")
	d, err := badsector.Create(okPath, g, []badsector.Phys{p(0, 1)})
	if err != nil {
		t.Fatalf("Create at spare limit: %v", err)
	}
	if lba3, ok := d.LocateLBA(3); !ok || lba3 != p(0, 4) {
		t.Fatalf("LBA3 at limit = (%s,%v), want (0:4,true)", lba3, ok)
	}
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
}

func TestCreateValidatesGeometryAndPhys(t *testing.T) {
	dir := t.TempDir()
	cases := []struct {
		name string
		g    badsector.Geometry
	}{
		{"zero tracks", badsector.Geometry{Tracks: 0, DataPerTrack: 4, SparePerTrack: 1, SectorSize: 512}},
		{"zero data", badsector.Geometry{Tracks: 1, DataPerTrack: 0, SparePerTrack: 1, SectorSize: 512}},
		{"negative sector", badsector.Geometry{Tracks: 1, DataPerTrack: 4, SparePerTrack: 1, SectorSize: -1}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := badsector.Create(filepath.Join(dir, tc.name+".img"), tc.g, nil)
			if !errors.Is(err, badsector.ErrInvalidGeometry) {
				t.Fatalf("Create err = %v, want ErrInvalidGeometry", err)
			}
		})
	}

	g := badsector.Geometry{Tracks: 1, DataPerTrack: 2, SparePerTrack: 1, SectorSize: 16}
	_, err := badsector.Create(filepath.Join(dir, "badphys.img"), g, []badsector.Phys{p(0, 9)})
	if !errors.Is(err, badsector.ErrInvalidPhys) {
		t.Fatalf("Create with out-of-range phys err = %v, want ErrInvalidPhys", err)
	}

	// Create refuses to overwrite an existing image.
	path := filepath.Join(dir, "exists.img")
	d, err := badsector.Create(path, g, nil)
	if err != nil {
		t.Fatal(err)
	}
	_ = d.Close()
	_, err = badsector.Create(path, g, nil)
	if !errors.Is(err, badsector.ErrImageExists) {
		t.Fatalf("second Create err = %v, want ErrImageExists", err)
	}
}

func TestWriteReadAndReopenPersists(t *testing.T) {
	g := badsector.Geometry{Tracks: 2, DataPerTrack: 3, SparePerTrack: 2, SectorSize: 64}
	// Factory-bad data slot (1,2) pushes LBA5 onto spare (1,3).
	dir := t.TempDir()
	path := filepath.Join(dir, "persist.img")
	d, err := badsector.Create(path, g, []badsector.Phys{p(1, 2)})
	if err != nil {
		t.Fatal(err)
	}

	want := make(map[int][]byte)
	for lba := 0; lba < g.LBACount(); lba++ {
		want[lba] = patternFor(lba, g.SectorSize)
		mustWrite(t, d, lba, want[lba])
	}
	if got, ok := d.LocateLBA(5); !ok || got != p(1, 3) {
		t.Fatalf("LBA5 initial backing = (%s,%v), want (1:3,true)", got, ok)
	}
	if err := d.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	// The file starts with the container magic.
	hdr, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(hdr[:8]) != "BADSECT1" {
		t.Fatalf("image magic = %q, want BADSECT1", hdr[:8])
	}

	d2 := reopenDisk(t, path)
	if d2.Geometry() != g {
		t.Fatalf("reopened geometry = %+v, want %+v", d2.Geometry(), g)
	}
	for lba := 0; lba < g.LBACount(); lba++ {
		got := mustRead(t, d2, lba)
		assertBytes(t, got, want[lba], "reopened sector lba")
	}
	if got, ok := d2.LocateLBA(5); !ok || got != p(1, 3) {
		t.Fatalf("LBA5 after reopen = (%s,%v), want (1:3,true)", got, ok)
	}
	assertPhysSlice(t, d2.FactoryBad(), []badsector.Phys{p(1, 2)}, "factory bad after reopen")
}

func TestUntouchedWrittenSectorsSurviveFaultRemapAndReopen(t *testing.T) {
	g := badsector.Geometry{Tracks: 3, DataPerTrack: 4, SparePerTrack: 2, SectorSize: 48}
	factory := []badsector.Phys{p(0, 0)} // shifts track0 mapping
	d, path := newTestDisk(t, g, factory)

	want := make(map[int][]byte)
	for lba := 0; lba < g.LBACount(); lba++ {
		want[lba] = patternFor(lba, g.SectorSize)
		mustWrite(t, d, lba, want[lba])
	}

	// Runtime failure of the sector backed by (1,0) = LBA4, with recovery.
	recovered := mustRead(t, d, 4)
	res := mustInject(t, d, p(1, 0), recovered)
	if res.AffectedLBA != 4 || res.RemappedTo == nil || *res.RemappedTo != p(1, 4) {
		t.Fatalf("unexpected remap result: %+v", res)
	}
	// A free spare in track 2 fails and is recorded without affecting LBA.
	freeRes := mustInject(t, d, p(2, 5), nil)
	if freeRes.AffectedLBA != -1 || freeRes.Unreadable {
		t.Fatalf("free-spare fault result = %+v", freeRes)
	}

	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	for lba := 0; lba < g.LBACount(); lba++ {
		got := mustRead(t, d2, lba)
		assertBytes(t, got, want[lba], "untouched/remapped sector after reopen lba")
	}
	if got, ok := d2.LocateLBA(4); !ok || got != p(1, 4) {
		t.Fatalf("LBA4 after reopen = (%s,%v), want (1:4,true)", got, ok)
	}
	assertPhysSlice(t, d2.BadPositions(),
		[]badsector.Phys{p(0, 0), p(1, 0), p(2, 5)}, "bad set after reopen")
	raw, err := d2.ReadPhysicalRaw(p(1, 4))
	if err != nil {
		t.Fatal(err)
	}
	assertBytes(t, raw, want[4], "remapped bytes at new spare after reopen")
}

func TestOpenErrorsAndUseAfterClose(t *testing.T) {
	dir := t.TempDir()

	if _, err := badsector.Open(filepath.Join(dir, "missing.img")); !os.IsNotExist(err) {
		t.Fatalf("Open missing err = %v, want ENOENT", err)
	}

	bad := filepath.Join(dir, "garbage.img")
	if err := os.WriteFile(bad, []byte("this is not a badsector image"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := badsector.Open(bad); !errors.Is(err, badsector.ErrInvalidImage) {
		t.Fatalf("Open garbage err = %v, want ErrInvalidImage", err)
	}

	g := badsector.Geometry{Tracks: 1, DataPerTrack: 2, SparePerTrack: 1, SectorSize: 16}
	path := filepath.Join(dir, "closed.img")
	d, err := badsector.Create(path, g, nil)
	if err != nil {
		t.Fatal(err)
	}
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	if err := d.Close(); err != nil { // idempotent
		t.Fatalf("second Close: %v", err)
	}
	if _, err := d.Read(0); !errors.Is(err, badsector.ErrClosed) {
		t.Fatalf("Read after Close err = %v, want ErrClosed", err)
	}
	if err := d.Write(0, make([]byte, 16)); !errors.Is(err, badsector.ErrClosed) {
		t.Fatalf("Write after Close err = %v, want ErrClosed", err)
	}
	if _, err := d.InjectFault(p(0, 0), nil); !errors.Is(err, badsector.ErrClosed) {
		t.Fatalf("InjectFault after Close err = %v, want ErrClosed", err)
	}
}

func TestLogicalArgumentValidation(t *testing.T) {
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 2, SparePerTrack: 1, SectorSize: 16}
	d, _ := newTestDisk(t, g, nil)

	if _, err := d.Read(-1); !errors.Is(err, badsector.ErrInvalidLBA) {
		t.Fatalf("Read(-1) err = %v", err)
	}
	if _, err := d.Read(2); !errors.Is(err, badsector.ErrInvalidLBA) {
		t.Fatalf("Read(2) err = %v", err)
	}
	if err := d.Write(0, make([]byte, 15)); !errors.Is(err, badsector.ErrBadDataLength) {
		t.Fatalf("Write short err = %v, want ErrBadDataLength", err)
	}
	if err := d.Write(0, make([]byte, 17)); !errors.Is(err, badsector.ErrBadDataLength) {
		t.Fatalf("Write long err = %v, want ErrBadDataLength", err)
	}
	if _, err := d.Info(9); !errors.Is(err, badsector.ErrInvalidLBA) {
		t.Fatalf("Info(9) err = %v", err)
	}
	if _, err := d.FreeSpares(9); !errors.Is(err, badsector.ErrInvalidPhys) {
		t.Fatalf("FreeSpares(9) err = %v", err)
	}
	if _, err := d.InjectFault(p(5, 0), nil); !errors.Is(err, badsector.ErrInvalidPhys) {
		t.Fatalf("InjectFault out-of-range err = %v", err)
	}
	if _, err := d.ReadPhysical(p(5, 0)); !errors.Is(err, badsector.ErrInvalidPhys) {
		t.Fatalf("ReadPhysical out-of-range err = %v", err)
	}
	if _, err := d.ReadPhysicalRaw(p(5, 0)); !errors.Is(err, badsector.ErrInvalidPhys) {
		t.Fatalf("ReadPhysicalRaw out-of-range err = %v", err)
	}
	if lba, ok := d.LocatePhysical(p(5, 0)); ok || lba != 0 {
		t.Fatalf("LocatePhysical out-of-range = (%d,%v), want (0,false)", lba, ok)
	}
	// Wrong-length recovered data is rejected before any state change.
	before := d.BadPositions()
	if _, err := d.InjectFault(p(0, 0), make([]byte, 15)); !errors.Is(err, badsector.ErrBadDataLength) {
		t.Fatalf("InjectFault bad recovered length err = %v", err)
	}
	assertPhysSlice(t, d.BadPositions(), before, "bad set unchanged after rejected injection")
}

func TestPhysIndexRoundTrip(t *testing.T) {
	g := badsector.Geometry{Tracks: 3, DataPerTrack: 5, SparePerTrack: 2, SectorSize: 64}
	for idx := 0; idx < g.PhysicalSlots(); idx++ {
		pp, err := badsector.ParsePhys(g, idx)
		if err != nil {
			t.Fatalf("ParsePhys(%d): %v", idx, err)
		}
		if got := pp.Index(g); got != idx {
			t.Fatalf("round trip index %d -> %s -> %d", idx, pp, got)
		}
	}
	if _, err := badsector.ParsePhys(g, g.PhysicalSlots()); !errors.Is(err, badsector.ErrInvalidPhys) {
		t.Fatalf("ParsePhys out of range err = %v", err)
	}
}
