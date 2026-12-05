package pagemap_test

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"reflect"
	"runtime"
	"sync"
	"sync/atomic"
	"testing"

	"pagemap"
)

func TestBaselineMappingReadsSyntheticLayout(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	if got := s.Version(); got != 1 {
		t.Fatalf("initial version = %d, want 1", got)
	}
	if got, want := s.Versions(), []pagemap.VersionID{1}; !reflect.DeepEqual(got, want) {
		t.Fatalf("versions = %v, want %v", got, want)
	}
	if got := e.alloc.FreePages(); !reflect.DeepEqual(got, []pagemap.PageID{pageFree1, pageFree2}) {
		t.Fatalf("initial free pool = %v, want [%d %d]", got, pageFree1, pageFree2)
	}

	r := mustCurrent(t, s)
	if size, ok := r.ObjectSize(objA); !ok || size != 100 {
		t.Fatalf("A size = %d,%v want 100,true", size, ok)
	}

	cases := []struct {
		obj  pagemap.ObjectID
		off  uint64
		n    uint64
		page pagemap.PageID
	}{
		{objA, 0, 100, pageShared}, // spans pageFullA + pageShared tail
		{objB, 0, 48, pageShared},
		{objC, 0, 8, pageShared},
		{objD, 0, 16, pageD},
		{objE, 0, 32, pageE},
	}
	for _, c := range cases {
		got := readFullOrFail(t, r, c.obj, c.off, c.n)
		want := expectedPattern(c.obj, c.off, c.n)
		if !bytes.Equal(got, want) {
			t.Errorf("object %d read [%d,+%d) mismatch", c.obj, c.off, c.n)
		}
	}

	// io.ReaderAt view through ObjectView.
	view, err := r.Object(objB)
	if err != nil {
		t.Fatal(err)
	}
	if view.Size() != 48 {
		t.Fatalf("ObjectView size = %d", view.Size())
	}
	buf := make([]byte, 16)
	n, err := io.ReadFull(io.NewSectionReader(view, 0, int64(view.Size())), buf)
	if err != nil || n != 16 {
		t.Fatalf("io.ReadFull via SectionReader on B: n=%d err=%v", n, err)
	}
	if !bytes.Equal(buf, expectedPattern(objB, 0, 16)) {
		t.Fatal("ObjectView ReadAt bytes mismatch")
	}

	// Baseline extents exactly match the input mapping.
	gotExt := r.Extents(objA)
	wantExt := []pagemap.Extent{
		{Object: objA, LogStart: 0, Length: 64, Page: pageFullA, PhysOff: 0},
		{Object: objA, LogStart: 64, Length: 36, Page: pageShared, PhysOff: 0},
	}
	if !reflect.DeepEqual(gotExt, wantExt) {
		t.Fatalf("A extents = %+v, want %+v", gotExt, wantExt)
	}
	if list := s.ReclaimList(); len(list) != 0 {
		t.Fatalf("baseline reclaim list = %+v, want empty", list)
	}
}

func TestMiddleHoleSplitsExtentAndOldReaderKeepsBytes(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)
	old := mustCurrent(t, s) // pin V1 before the hole

	res, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objA, Start: 20, End: 30}})
	if err != nil {
		t.Fatalf("PunchHoles: %v", err)
	}
	if res.Version != 2 {
		t.Fatalf("new version = %d, want 2", res.Version)
	}
	if len(res.Reclaim) != 0 {
		t.Fatalf("middle hole must not drop any page, got %+v", res.Reclaim)
	}

	// New version V2: the hole reads as zero, neighbours keep their bytes.
	cur := mustCurrent(t, s)
	if z := readFullOrFail(t, cur, objA, 20, 10); !bytes.Equal(z, make([]byte, 10)) {
		t.Fatalf("hole bytes = %v, want all zero", z)
	}
	if got := readFullOrFail(t, cur, objA, 0, 20); !bytes.Equal(got, expectedPattern(objA, 0, 20)) {
		t.Error("A[0,20) changed after middle hole")
	}
	if got := readFullOrFail(t, cur, objA, 30, 34); !bytes.Equal(got, expectedPattern(objA, 30, 34)) {
		t.Error("A[30,64) changed after split")
	}
	if got := readFullOrFail(t, cur, objA, 64, 36); !bytes.Equal(got, expectedPattern(objA, 64, 36)) {
		t.Error("A tail on shared page changed")
	}
	if got := readFullOrFail(t, cur, objB, 0, 48); !bytes.Equal(got, expectedPattern(objB, 0, 48)) {
		t.Error("shared sibling B bytes changed")
	}
	if got := readFullOrFail(t, cur, objC, 0, 8); !bytes.Equal(got, expectedPattern(objC, 0, 8)) {
		t.Error("shared sibling C bytes changed")
	}
	// Logical length is unchanged.
	if size, _ := cur.ObjectSize(objA); size != 100 {
		t.Fatalf("A logical size = %d, want 100", size)
	}

	// Extent split is exact, including the shifted physical offset of the right piece.
	wantExt := []pagemap.Extent{
		{Object: objA, LogStart: 0, Length: 20, Page: pageFullA, PhysOff: 0},
		{Object: objA, LogStart: 30, Length: 34, Page: pageFullA, PhysOff: 30},
		{Object: objA, LogStart: 64, Length: 36, Page: pageShared, PhysOff: 0},
	}
	if got := cur.Extents(objA); !reflect.DeepEqual(got, wantExt) {
		t.Fatalf("A extents after split = %+v\nwant %+v", got, wantExt)
	}

	// Old pinned V1 still serves the original bytes inside the punched range.
	if got := readFullOrFail(t, old, objA, 20, 10); !bytes.Equal(got, expectedPattern(objA, 20, 10)) {
		t.Error("old V1 reader did not preserve pre-hole bytes")
	}
	if old.Version() != 1 {
		t.Fatalf("old reader version = %d, want 1", old.Version())
	}

	// The physical hole interval on PAGE 100 is deliberately left untouched
	// (the mapping synthesizes zeros); prove the library never overwrote it.
	p100, err := e.space.PageBytes(pageFullA)
	if err != nil {
		t.Fatal(err)
	}
	for i := uint64(20); i < 30; i++ {
		if p100[i] != patternByte(objA, i) {
			t.Fatalf("physical P100[%d] = %#x, stale original pattern expected", i, p100[i])
		}
	}
	// Shared page P200 raw intervals of B and C are byte-for-byte intact.
	p200, err := e.space.PageBytes(pageShared)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(p200[64:112], expectedPattern(objB, 0, 48)) {
		t.Error("physical P200 B interval was modified")
	}
	if !bytes.Equal(p200[120:128], expectedPattern(objC, 0, 8)) {
		t.Error("physical P200 C interval was modified")
	}
}

func TestPackedPageReclaimedOnlyAfterLastUserLeaves(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	// V2: remove A's tail fragment from the shared page; B and C still share it.
	res, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objA, Start: 64, End: 100}})
	if err != nil {
		t.Fatal(err)
	}
	if res.Version != 2 || len(res.Reclaim) != 0 {
		t.Fatalf("A-tail punch: version=%d reclaim=%+v", res.Version, res.Reclaim)
	}
	r := mustCurrent(t, s)
	if z := readFullOrFail(t, r, objA, 64, 36); !bytes.Equal(z, make([]byte, 36)) {
		t.Error("A tail hole not zero")
	}
	if got := readFullOrFail(t, r, objA, 0, 64); !bytes.Equal(got, expectedPattern(objA, 0, 64)) {
		t.Error("A first fragment corrupted")
	}
	if got := readFullOrFail(t, r, objB, 0, 48); !bytes.Equal(got, expectedPattern(objB, 0, 48)) {
		t.Error("B bytes corrupted after A-tail punch")
	}
	r.Close()
	if e.alloc.IsFree(pageShared) {
		t.Fatal("shared page must stay allocated while B/C reference it")
	}

	// V3: remove B; C still occupies 8 bytes at the end of P200.
	if _, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objB, Start: 0, End: 48}}); err != nil {
		t.Fatal(err)
	}
	r = mustCurrent(t, s)
	if z := readFullOrFail(t, r, objB, 0, 48); !bytes.Equal(z, make([]byte, 48)) {
		t.Error("B hole not zero")
	}
	if got := readFullOrFail(t, r, objC, 0, 8); !bytes.Equal(got, expectedPattern(objC, 0, 8)) {
		t.Error("C bytes corrupted after B punch")
	}
	r.Close()
	if e.alloc.IsFree(pageShared) {
		t.Fatal("shared page must stay allocated while C references it")
	}

	// V4: remove C -> P200 has zero references in the new root -> reclaim list.
	res, err = s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objC, Start: 0, End: 8}})
	if err != nil {
		t.Fatal(err)
	}
	if res.Version != 4 {
		t.Fatalf("version = %d, want 4", res.Version)
	}
	if len(res.Reclaim) != 1 || res.Reclaim[0].Page != pageShared {
		t.Fatalf("reclaim = %+v, want single P200", res.Reclaim)
	}
	ent := res.Reclaim[0]
	if ent.FromVersion != 3 || ent.DroppedAt != 4 {
		t.Fatalf("entry versions = from %d dropped %d, want 3/4", ent.FromVersion, ent.DroppedAt)
	}
	if got := ent.Users; !reflect.DeepEqual(got, []pagemap.ObjectID{objC}) {
		t.Fatalf("entry users = %v, want [C] (parent V3 only had C on P200)", got)
	}
	if len(ent.OccupiedRanges) != 1 || ent.OccupiedRanges[0] !=
		(pagemap.PhysicalRange{Object: objC, PhysOff: 120, Length: 8}) {
		t.Fatalf("occupied ranges = %+v", ent.OccupiedRanges)
	}
	if ent.State != pagemap.ReclaimReleased {
		t.Fatalf("entry state = %s, want released (no pins)", ent.State)
	}

	if !e.alloc.IsFree(pageShared) {
		t.Fatal("P200 should have been returned to allocator")
	}
	if e.alloc.IsFree(pageD) || e.alloc.IsFree(pageE) || e.alloc.IsFree(pageFullA) {
		t.Fatal("pages still referenced by the current root must not be freed")
	}
	if got := e.alloc.FreePages(); !reflect.DeepEqual(got, []pagemap.PageID{pageShared, pageFree1, pageFree2}) {
		t.Fatalf("free pool = %v", got)
	}

	// New version reads all three removed objects as zero; surviving A prefix intact.
	r = mustCurrent(t, s)
	for _, tc := range []struct {
		obj pagemap.ObjectID
		off uint64
		n   uint64
	}{{objA, 64, 36}, {objB, 0, 48}, {objC, 0, 8}} {
		if z := readFullOrFail(t, r, tc.obj, tc.off, tc.n); !bytes.Equal(z, make([]byte, tc.n)) {
			t.Errorf("object %d range [%d,+%d) not zero after full removal", tc.obj, tc.off, tc.n)
		}
	}
	if got := readFullOrFail(t, r, objA, 0, 64); !bytes.Equal(got, expectedPattern(objA, 0, 64)) {
		t.Error("surviving A prefix corrupted")
	}
}

func TestPinGateBlocksReclaimUntilLastReaderCloses(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	old1, err := s.CurrentReader() // pin V1
	if err != nil {
		t.Fatal(err)
	}
	old2, err := s.Reader(1) // second pin on the same old version
	if err != nil {
		t.Fatal(err)
	}

	// Old readers still see D's original bytes.
	if got := readFullOrFail(t, old1, objD, 0, 16); !bytes.Equal(got, expectedPattern(objD, 0, 16)) {
		t.Fatal("pinned V1 D bytes mismatch before punch")
	}

	res, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}})
	if err != nil {
		t.Fatal(err)
	}
	if res.Version != 2 || len(res.Reclaim) != 1 {
		t.Fatalf("commit result = %+v", res)
	}
	ent := findEntry(t, s, pageD)
	if ent.State != pagemap.ReclaimBlocked {
		t.Fatalf("P300 state = %s, want blocked", ent.State)
	}
	if got := ent.BlockingVersions; !reflect.DeepEqual(got, []pagemap.VersionID{1}) {
		t.Fatalf("blocking versions = %v, want [1]", got)
	}
	if e.alloc.IsFree(pageD) {
		t.Fatal("page D must not be returned while old readers are open")
	}
	if got := e.alloc.ReleaseAttempts(pageD); got != 0 {
		t.Fatalf("Release attempts for P300 = %d, want 0", got)
	}

	// New version sees D as a full zero hole; old reader still serves data.
	cur, err := s.CurrentReader()
	if err != nil {
		t.Fatal(err)
	}
	if z := readFullOrFail(t, cur, objD, 0, 16); !bytes.Equal(z, make([]byte, 16)) {
		t.Error("V2 D should read as zero")
	}
	cur.Close()
	if got := readFullOrFail(t, old2, objD, 0, 16); !bytes.Equal(got, expectedPattern(objD, 0, 16)) {
		t.Error("second pinned V1 reader lost old bytes")
	}

	// One reader exits: pin count drops 2 -> 1, page still blocked.
	if err := old1.Close(); err != nil {
		t.Fatal(err)
	}
	if err := old1.Close(); err != nil { // double close is a no-op
		t.Fatalf("double Close returned error: %v", err)
	}
	ent = findEntry(t, s, pageD)
	if ent.State != pagemap.ReclaimBlocked {
		t.Fatalf("after first close state = %s, want blocked", ent.State)
	}
	if e.alloc.IsFree(pageD) {
		t.Fatal("page D released while one old reader remains")
	}

	// Last old reader exits: the exclusively referenced page is returned.
	if err := old2.Close(); err != nil {
		t.Fatal(err)
	}
	ent = findEntry(t, s, pageD)
	if ent.State != pagemap.ReclaimReleased {
		t.Fatalf("after last close state = %s, want released", ent.State)
	}
	if !e.alloc.IsFree(pageD) {
		t.Fatal("page D not returned after last old reader exit")
	}
	if got := e.alloc.ReleaseAttempts(pageD); got != 1 {
		t.Fatalf("Release attempts = %d, want exactly 1", got)
	}

	// A reader acquired only after reclamation cannot read the returned page.
	late, err := s.Reader(1)
	if err != nil {
		t.Fatal(err)
	}
	_, err = late.ReadFull(objD, 0, 16)
	if !errors.Is(err, pagemap.ErrPageReclaimed) {
		t.Fatalf("late V1 read err = %v, want ErrPageReclaimed", err)
	}
	late.Close()

	// Physical bytes were never zeroed by the library; the allocator hand-off is
	// the reclamation boundary, not a data overwrite.
	p300, err := e.space.PageBytes(pageD)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(p300[:16], expectedPattern(objD, 0, 16)) {
		t.Error("P300 physical bytes unexpectedly modified")
	}
}

func TestSharedPackedPageBatchHoleBlockedByOldReader(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)
	old := mustCurrent(t, s) // V1 pin covering the whole shared page

	// One atomic batch removes every object packed in P200.
	res, err := s.PunchHoles(ctxBG(), []pagemap.Hole{
		{Object: objA, Start: 64, End: 100},
		{Object: objB, Start: 0, End: 48},
		{Object: objC, Start: 0, End: 8},
	})
	if err != nil {
		t.Fatal(err)
	}
	if res.Version != 2 {
		t.Fatalf("batch commit version = %d, want 2", res.Version)
	}
	if len(res.Reclaim) != 1 || res.Reclaim[0].Page != pageShared {
		t.Fatalf("batch reclaim = %+v, want P200 only", res.Reclaim)
	}
	ent := res.Reclaim[0]
	if !reflect.DeepEqual(ent.Users, []pagemap.ObjectID{objA, objB, objC}) {
		t.Fatalf("users = %v, want all three packed objects", ent.Users)
	}
	if len(ent.OccupiedRanges) != 3 {
		t.Fatalf("occupied ranges = %+v, want 3", ent.OccupiedRanges)
	}
	if ent.State != pagemap.ReclaimBlocked {
		t.Fatalf("state = %s, want blocked by V1 pin", ent.State)
	}
	if e.alloc.IsFree(pageShared) {
		t.Fatal("shared page released despite pinned V1 reader")
	}

	// The old reader sees all packed objects byte-for-byte through V1.
	if got := readFullOrFail(t, old, objA, 64, 36); !bytes.Equal(got, expectedPattern(objA, 64, 36)) {
		t.Error("old V1 A-tail bytes changed")
	}
	if got := readFullOrFail(t, old, objB, 0, 48); !bytes.Equal(got, expectedPattern(objB, 0, 48)) {
		t.Error("old V1 B bytes changed")
	}
	if got := readFullOrFail(t, old, objC, 0, 8); !bytes.Equal(got, expectedPattern(objC, 0, 8)) {
		t.Error("old V1 C bytes changed")
	}

	// New version reads holes for all three; A's unrelated first fragment survives.
	cur := mustCurrent(t, s)
	if z := readFullOrFail(t, cur, objA, 64, 36); !bytes.Equal(z, make([]byte, 36)) {
		t.Error("V2 A tail not zero")
	}
	if got := readFullOrFail(t, cur, objA, 0, 64); !bytes.Equal(got, expectedPattern(objA, 0, 64)) {
		t.Error("V2 A prefix corrupted")
	}

	old.Close()
	if !e.alloc.IsFree(pageShared) {
		t.Fatal("P200 not returned after last V1 reader closed")
	}
	if got := findEntry(t, s, pageShared).State; got != pagemap.ReclaimReleased {
		t.Fatalf("P200 state = %s, want released", got)
	}
}

func TestReclaimGateAcrossVersionChain(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	v1 := mustCurrent(t, s) // pins V1: references P300 and P301

	if _, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}}); err != nil {
		t.Fatal(err) // V2 drops P300
	}
	v2 := mustCurrent(t, s) // pins V2: still references P301 (E untouched)

	if _, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objE, Start: 0, End: 32}}); err != nil {
		t.Fatal(err) // V3 drops P301
	}

	if got := findEntry(t, s, pageD).State; got != pagemap.ReclaimBlocked {
		t.Fatalf("P300 = %s want blocked", got)
	}
	e301 := findEntry(t, s, pageE)
	if e301.State != pagemap.ReclaimBlocked ||
		!reflect.DeepEqual(e301.BlockingVersions, []pagemap.VersionID{1, 2}) {
		t.Fatalf("P301 entry = %+v, want blocked by [1 2]", e301)
	}
	if e.alloc.IsFree(pageD) || e.alloc.IsFree(pageE) {
		t.Fatal("pages freed while chain readers open")
	}

	v2.Close() // V2 pin gone; V1 still references both pages
	if e.alloc.IsFree(pageD) || e.alloc.IsFree(pageE) {
		t.Fatal("pages freed while V1 reader remains")
	}
	if got := findEntry(t, s, pageE).BlockingVersions; !reflect.DeepEqual(got, []pagemap.VersionID{1}) {
		t.Fatalf("P301 blocking after V2 close = %v, want [1]", got)
	}

	v1.Close() // last pin on the old lineage -> both pages return
	if !e.alloc.IsFree(pageD) || !e.alloc.IsFree(pageE) {
		t.Fatal("both pages should be released after last old reader exits")
	}
}

func TestInvalidHolesDoNotAdvanceVersion(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	bad := []struct {
		name string
		h    pagemap.Hole
		want error
	}{
		{"unknown object", pagemap.Hole{Object: 999, Start: 0, End: 1}, pagemap.ErrUnknownObject},
		{"reversed", pagemap.Hole{Object: objA, Start: 30, End: 20}, pagemap.ErrInvalidHole},
		{"empty", pagemap.Hole{Object: objA, Start: 20, End: 20}, pagemap.ErrInvalidHole},
		{"beyond end", pagemap.Hole{Object: objA, Start: 90, End: 120}, pagemap.ErrHoleOutOfRange},
		{"start at end", pagemap.Hole{Object: objA, Start: 100, End: 101}, pagemap.ErrHoleOutOfRange},
	}
	for _, tc := range bad {
		t.Run(tc.name, func(t *testing.T) {
			_, err := s.PunchHoles(ctxBG(), []pagemap.Hole{tc.h})
			if !errors.Is(err, tc.want) {
				t.Fatalf("err = %v, want errors.Is %v", err, tc.want)
			}
			if got := s.Version(); got != 1 {
				t.Fatalf("version advanced to %d after invalid hole", got)
			}
			if list := s.ReclaimList(); len(list) != 0 {
				t.Fatalf("reclaim list mutated: %+v", list)
			}
		})
	}

	// Empty batch is rejected too.
	if _, err := s.PunchHoles(ctxBG(), nil); !errors.Is(err, pagemap.ErrInvalidHole) {
		t.Fatalf("empty batch err = %v", err)
	}
	// Store still serves baseline data.
	r := mustCurrent(t, s)
	if got := readFullOrFail(t, r, objD, 0, 16); !bytes.Equal(got, expectedPattern(objD, 0, 16)) {
		t.Fatal("baseline read broken after invalid holes")
	}
}

func TestHoleSpanningMultipleExtents(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	// [10,80) crosses A's P100 fragment and A's P200 tail fragment.
	if _, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objA, Start: 10, End: 80}}); err != nil {
		t.Fatal(err)
	}
	r := mustCurrent(t, s)
	wantExt := []pagemap.Extent{
		{Object: objA, LogStart: 0, Length: 10, Page: pageFullA, PhysOff: 0},
		{Object: objA, LogStart: 80, Length: 20, Page: pageShared, PhysOff: 16},
	}
	if got := r.Extents(objA); !reflect.DeepEqual(got, wantExt) {
		t.Fatalf("cross-extent split = %+v\nwant %+v", got, wantExt)
	}
	if got := readFullOrFail(t, r, objA, 0, 10); !bytes.Equal(got, expectedPattern(objA, 0, 10)) {
		t.Error("left piece bytes mismatch")
	}
	if z := readFullOrFail(t, r, objA, 10, 70); !bytes.Equal(z, make([]byte, 70)) {
		t.Error("cross-extent hole not all zero")
	}
	if got := readFullOrFail(t, r, objA, 80, 20); !bytes.Equal(got, expectedPattern(objA, 80, 20)) {
		t.Error("right piece physical shift wrong")
	}
	// Both pages still carry A bytes -> no reclaim.
	if list := s.ReclaimList(); len(list) != 0 {
		t.Fatalf("cross-extent hole dropped pages unexpectedly: %+v", list)
	}
}

func TestHoleAtExactBoundariesBatch(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	// One batch: punch the first and last logical byte of A.
	res, err := s.PunchHoles(ctxBG(), []pagemap.Hole{
		{Object: objA, Start: 0, End: 1},
		{Object: objA, Start: 99, End: 100},
	})
	if err != nil {
		t.Fatal(err)
	}
	if res.Version != 2 {
		t.Fatalf("batch version = %d want 2", res.Version)
	}
	r := mustCurrent(t, s)
	if b := readFullOrFail(t, r, objA, 0, 1); b[0] != 0 {
		t.Errorf("first byte = %#x want 0", b[0])
	}
	if got := readFullOrFail(t, r, objA, 1, 1); !bytes.Equal(got, expectedPattern(objA, 1, 1)) {
		t.Error("A[1] changed")
	}
	if b := readFullOrFail(t, r, objA, 99, 1); b[0] != 0 {
		t.Errorf("last byte = %#x want 0", b[0])
	}
	if got := readFullOrFail(t, r, objA, 98, 1); !bytes.Equal(got, expectedPattern(objA, 98, 1)) {
		t.Error("A[98] changed")
	}
	if size, _ := r.ObjectSize(objA); size != 100 {
		t.Fatalf("size changed to %d", size)
	}
}

func TestReadEOFSemanticsAndUnknownObject(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)
	r := mustCurrent(t, s)

	view, err := r.Object(objA)
	if err != nil {
		t.Fatal(err)
	}
	buf := make([]byte, 200)
	n, err := view.ReadAt(buf, 0)
	if n != 100 || !errors.Is(err, io.EOF) {
		t.Fatalf("ReadAt oversized: n=%d err=%v want n=100 EOF", n, err)
	}
	if !bytes.Equal(buf[:100], expectedPattern(objA, 0, 100)) {
		t.Error("capped ReadAt bytes mismatch")
	}
	if n, err := view.ReadAt(buf, 100); n != 0 || !errors.Is(err, io.EOF) {
		t.Fatalf("ReadAt at EOF: n=%d err=%v", n, err)
	}
	if _, err := view.ReadAt(buf, -1); err == nil {
		t.Fatal("negative offset expected error")
	}

	if _, err := r.ReadFull(objA, 90, 20); !errors.Is(err, io.ErrUnexpectedEOF) {
		t.Fatalf("ReadFull past EOF err = %v want ErrUnexpectedEOF", err)
	}
	if _, err := r.Read(objB, 0, nil); err != nil {
		t.Fatalf("nil buffer Read: %v", err)
	}
	if _, err := r.ReadFull(999, 0, 1); !errors.Is(err, pagemap.ErrUnknownObject) {
		t.Fatalf("unknown object err = %v", err)
	}

	// Using a closed reader returns ErrReaderClosed.
	rr, err := s.CurrentReader()
	if err != nil {
		t.Fatal(err)
	}
	if err := rr.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := rr.ReadFull(objD, 0, 1); !errors.Is(err, pagemap.ErrReaderClosed) {
		t.Fatalf("closed reader err = %v want ErrReaderClosed", err)
	}
}

func TestConcurrentReadersWritersAndLongPinInterleaving(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, nil)

	longR, err := s.CurrentReader() // pins V1 for the whole run
	if err != nil {
		t.Fatal(err)
	}

	var (
		wg    sync.WaitGroup
		stop  atomic.Bool
		errCh = make(chan error, 64)
	)
	reportErr := func(err error) {
		select {
		case errCh <- err:
		default:
		}
	}

	// Eight short-lived current readers repeatedly read the stable A[0,20) prefix.
	for g := 0; g < 8; g++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			want := expectedPattern(objA, 0, 20)
			for !stop.Load() {
				r, err := s.CurrentReader()
				if err != nil {
					reportErr(err)
					return
				}
				b, err := r.ReadFull(objA, 0, 20)
				if err != nil {
					reportErr(err)
					_ = r.Close()
					return
				}
				if !bytes.Equal(b, want) {
					reportErr(fmt.Errorf("concurrent reader saw A[0,20)=%v", b))
					_ = r.Close()
					return
				}
				if err := r.Close(); err != nil {
					reportErr(err)
					return
				}
				runtime.Gosched()
			}
		}()
	}

	// One goroutine keeps reading the pinned V1 snapshot: it must always show
	// the original full A pattern regardless of concurrent commits.
	wg.Add(1)
	go func() {
		defer wg.Done()
		want := expectedPattern(objA, 0, 100)
		for !stop.Load() {
			b, err := longR.ReadFull(objA, 0, 100)
			if err != nil {
				reportErr(err)
				return
			}
			if !bytes.Equal(b, want) {
				reportErr(fmt.Errorf("long-pinned V1 A snapshot changed"))
				return
			}
			runtime.Gosched()
		}
	}()

	// Writer commits a sequence of holes that eventually drops P200/P300/P301.
	holes := [][]pagemap.Hole{
		{{Object: objD, Start: 0, End: 8}},
		{{Object: objD, Start: 8, End: 16}},
		{{Object: objE, Start: 0, End: 32}},
		{{Object: objA, Start: 20, End: 25}},
		{{Object: objC, Start: 0, End: 8}},
		{{Object: objB, Start: 0, End: 48}},
		{{Object: objA, Start: 64, End: 100}},
	}
	for _, batch := range holes {
		if _, err := s.PunchHoles(ctxBG(), batch); err != nil {
			t.Fatalf("concurrent writer PunchHoles: %v", err)
		}
	}

	stop.Store(true)
	wg.Wait()
	close(errCh)
	for err := range errCh {
		if err != nil {
			t.Fatalf("concurrent interleaving error: %v", err)
		}
	}

	// The long V1 pin blocked every drop; closing it releases all three pages.
	if err := longR.Close(); err != nil {
		t.Fatal(err)
	}
	for _, p := range []pagemap.PageID{pageShared, pageD, pageE} {
		if !e.alloc.IsFree(p) {
			t.Errorf("page %d not released after long pin closed", p)
		}
		if got := findEntry(t, s, p).State; got != pagemap.ReclaimReleased {
			t.Errorf("page %d state = %s want released", p, got)
		}
	}
}
