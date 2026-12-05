package pagemap_test

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"pagemap"
)

// faultAt returns a hook that injects ErrFaultInjected exactly at point.
func faultAt(point pagemap.FaultPoint) pagemap.FaultHook {
	return func(p pagemap.FaultPoint, _ pagemap.FaultInfo) error {
		if p == point {
			return pagemap.ErrFaultInjected
		}
		return nil
	}
}

func assertFaultInjected(t *testing.T, err error) {
	t.Helper()
	if !errors.Is(err, pagemap.ErrFaultInjected) {
		t.Fatalf("expected ErrFaultInjected, got %v", err)
	}
}

// TestCrashAfterMappingWrite: phase 1 durable candidate exists, root pointer
// still points at V1. Reopen must recover the complete old version and ignore
// the unpublished candidate.
func TestCrashAfterMappingWrite(t *testing.T) {
	e := newEnv(t)
	s1 := e.openStore(t, faultAt(pagemap.FaultAfterMappingWrite))

	_, err := s1.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}})
	assertFaultInjected(t, err)
	if s1.Version() != 1 {
		t.Fatalf("aborted phase-1 commit changed live head to %d", s1.Version())
	}
	if err := s1.Close(); err != nil {
		t.Fatal(err)
	}

	s2 := e.reopenStore(t, nil)
	if s2.Version() != 1 {
		t.Fatalf("recovered head = %d, want complete old version 1", s2.Version())
	}
	if got := s2.Versions(); !reflect.DeepEqual(got, []pagemap.VersionID{1}) {
		t.Fatalf("reachable versions = %v, want [1] (unpublished candidate must be ignored)", got)
	}
	rep := s2.RecoveryReport()
	if rep.TornTail {
		t.Fatal("complete frame should not be reported as torn")
	}
	if rep.RootRecords < 2 {
		t.Fatalf("root records = %d, want baseline + aborted candidate", rep.RootRecords)
	}

	r := mustCurrent(t, s2)
	if got := readFullOrFail(t, r, objD, 0, 16); !bytes.Equal(got, expectedPattern(objD, 0, 16)) {
		t.Fatal("recovered V1 must still serve D original bytes")
	}
	if list := s2.ReclaimList(); len(list) != 0 {
		t.Fatalf("reclaim list after phase-1 abort = %+v, want empty", list)
	}
	if e.alloc.IsFree(pageD) {
		t.Fatal("D page must not be reclaimed after unpublished commit")
	}

	// A later commit after recovery gets a fresh id and works end to end.
	res, err := s2.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}})
	if err != nil {
		t.Fatalf("commit after recovery: %v", err)
	}
	if res.Version != 3 {
		t.Fatalf("post-recovery version = %d, want 3 (orphan candidate used id 2)", res.Version)
	}
}

// TestCrashAfterRootPublish: publication is atomic; reopen lands on the new
// complete version V2 and recovery reconstructs and completes the reclaim.
func TestCrashAfterRootPublish(t *testing.T) {
	e := newEnv(t)
	s1 := e.openStore(t, faultAt(pagemap.FaultAfterRootPublish))

	_, err := s1.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}})
	assertFaultInjected(t, err)
	if err := s1.Close(); err != nil {
		t.Fatal(err)
	}

	s2 := e.reopenStore(t, nil)
	if s2.Version() != 2 {
		t.Fatalf("recovered head = %d, want published V2", s2.Version())
	}
	if got := s2.Versions(); !reflect.DeepEqual(got, []pagemap.VersionID{1, 2}) {
		t.Fatalf("versions = %v want [1 2]", got)
	}
	r := mustCurrent(t, s2)
	if z := readFullOrFail(t, r, objD, 0, 16); !bytes.Equal(z, make([]byte, 16)) {
		t.Fatal("recovered V2 D hole must read zero")
	}
	ent := findEntry(t, s2, pageD)
	if ent.State != pagemap.ReclaimReleased {
		t.Fatalf("recovered P300 state = %s, want released by recovery", ent.State)
	}
	if !e.alloc.IsFree(pageD) {
		t.Fatal("recovery must return the dropped page to the allocator")
	}

	// Old V1 metadata is reachable, but its exclusively-referenced page was
	// reclaimed after the crash killed all in-memory readers.
	old, err := s2.Reader(1)
	if err != nil {
		t.Fatal(err)
	}
	_, err = old.ReadFull(objD, 0, 16)
	if !errors.Is(err, pagemap.ErrPageReclaimed) {
		t.Fatalf("old V1 read after crash reclaim err = %v want ErrPageReclaimed", err)
	}
	_ = old.Close()

	// Recovery is idempotent.
	if err := s2.Recover(ctxBG()); err != nil {
		t.Fatalf("second Recover: %v", err)
	}
	if got := e.alloc.ReleaseAttempts(pageD); got != 1 {
		t.Fatalf("Release attempts after idempotent recovery = %d, want 1", got)
	}
}

// TestCrashDuringReclaim: a batch drops two pages; the fault fires after the
// first page is released and marked. Reopen finishes the second and never
// double-releases the first thanks to the durable freed marker.
func TestCrashDuringReclaim(t *testing.T) {
	e := newEnv(t)
	s1 := e.openStore(t, faultAt(pagemap.FaultAfterPageReleased))

	_, err := s1.PunchHoles(ctxBG(), []pagemap.Hole{
		{Object: objD, Start: 0, End: 16},
		{Object: objE, Start: 0, End: 32},
	})
	assertFaultInjected(t, err)

	// Sorted page order is 300 then 301; the fault fires after P300 completes.
	if !e.alloc.IsFree(pageD) {
		t.Fatal("P300 should have been released before the fault")
	}
	if e.alloc.IsFree(pageE) {
		t.Fatal("P301 must still be pending when the fault interrupts reclaim")
	}
	if got := e.alloc.ReleaseAttempts(pageD); got != 1 {
		t.Fatalf("P300 attempts = %d want 1", got)
	}
	if got := e.alloc.ReleaseAttempts(pageE); got != 0 {
		t.Fatalf("P301 attempts = %d want 0", got)
	}
	if err := s1.Close(); err != nil {
		t.Fatal(err)
	}

	s2 := e.reopenStore(t, nil)
	rep := s2.RecoveryReport()
	if rep.PlanRecords != 1 {
		t.Fatalf("plan records = %d want 1", rep.PlanRecords)
	}
	if rep.FreedRecords < 1 {
		t.Fatalf("freed records = %d want >=1", rep.FreedRecords)
	}
	if s2.Version() != 2 {
		t.Fatalf("head = %d want 2", s2.Version())
	}
	for _, p := range []pagemap.PageID{pageD, pageE} {
		ent := findEntry(t, s2, p)
		if ent.State != pagemap.ReclaimReleased {
			t.Errorf("page %d state = %s want released", p, ent.State)
		}
		if !e.alloc.IsFree(p) {
			t.Errorf("page %d not in allocator free pool after recovery", p)
		}
	}
	if got := e.alloc.ReleaseAttempts(pageD); got != 1 {
		t.Errorf("P300 release attempts = %d want 1 (durable marker skips retry)", got)
	}
	if got := e.alloc.ReleaseAttempts(pageE); got != 1 {
		t.Errorf("P301 release attempts = %d want 1 (recovery completes it)", got)
	}

	r := mustCurrent(t, s2)
	if z := readFullOrFail(t, r, objD, 0, 16); !bytes.Equal(z, make([]byte, 16)) {
		t.Error("recovered V2 D not zero")
	}
	if z := readFullOrFail(t, r, objE, 0, 32); !bytes.Equal(z, make([]byte, 32)) {
		t.Error("recovered V2 E not zero")
	}

	// Re-running recovery must stay idempotent.
	if err := s2.Recover(ctxBG()); err != nil {
		t.Fatal(err)
	}
	if got := e.alloc.ReleaseAttempts(pageD); got != 1 || e.alloc.ReleaseAttempts(pageE) != 1 {
		t.Fatalf("attempts changed after repeated recovery: D=%d E=%d",
			e.alloc.ReleaseAttempts(pageD), e.alloc.ReleaseAttempts(pageE))
	}
}

// TestRecoveryReconcilesPlanFaultWithPin: interruption after the reclaim plan
// is durable but before releases; an old reader pin survives in the live
// process across Recover and keeps the page blocked until it exits.
func TestRecoveryReconcilesPlanFaultWithPin(t *testing.T) {
	e := newEnv(t)
	s := e.openStore(t, faultAt(pagemap.FaultAfterReclaimPlan))

	old := mustCurrent(t, s) // V1 pin, registered for cleanup too

	_, err := s.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}})
	assertFaultInjected(t, err)

	// Explicit recovery/resync of the same (still alive) store.
	if err := s.Recover(ctxBG()); err != nil {
		t.Fatalf("Recover: %v", err)
	}
	ent := findEntry(t, s, pageD)
	if ent.State != pagemap.ReclaimBlocked {
		t.Fatalf("after Recover with live pin state = %s want blocked", ent.State)
	}
	if !reflect.DeepEqual(ent.BlockingVersions, []pagemap.VersionID{1}) {
		t.Fatalf("blocking = %v want [1]", ent.BlockingVersions)
	}
	if e.alloc.IsFree(pageD) {
		t.Fatal("page released despite surviving old reader pin")
	}

	// The pinned reader keeps reading the old complete version.
	if got := readFullOrFail(t, old, objD, 0, 16); !bytes.Equal(got, expectedPattern(objD, 0, 16)) {
		t.Fatal("pinned V1 bytes lost across recovery")
	}

	if err := old.Close(); err != nil {
		t.Fatal(err)
	}
	if !e.alloc.IsFree(pageD) {
		t.Fatal("page not released after pinned reader exited post-recovery")
	}
	if got := findEntry(t, s, pageD).State; got != pagemap.ReclaimReleased {
		t.Fatalf("state = %s want released", got)
	}
}

// TestTornJournalTailIsIgnored: truncating the tail of the aborted candidate
// frame produces a partial frame; replay stops at the last good frame and the
// published old version remains fully usable.
func TestTornJournalTailIsIgnored(t *testing.T) {
	e := newEnv(t)
	s1 := e.openStore(t, faultAt(pagemap.FaultAfterMappingWrite))
	_, err := s1.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}})
	assertFaultInjected(t, err)
	if err := s1.Close(); err != nil {
		t.Fatal(err)
	}

	logPath := filepath.Join(e.dir, "journal.log")
	st, err := os.Stat(logPath)
	if err != nil {
		t.Fatal(err)
	}
	if st.Size() < 16 {
		t.Fatalf("journal unexpectedly small: %d", st.Size())
	}
	if err := os.Truncate(logPath, st.Size()-4); err != nil {
		t.Fatalf("truncate journal: %v", err)
	}

	s2 := e.reopenStore(t, nil)
	rep := s2.RecoveryReport()
	if !rep.TornTail {
		t.Fatal("expected TornTail=true for truncated trailing frame")
	}
	if s2.Version() != 1 {
		t.Fatalf("head = %d want 1 after torn tail", s2.Version())
	}
	r := mustCurrent(t, s2)
	if got := readFullOrFail(t, r, objD, 0, 16); !bytes.Equal(got, expectedPattern(objD, 0, 16)) {
		t.Fatal("V1 data unreadable after torn-tail recovery")
	}
	if err := s2.Recover(ctxBG()); err != nil {
		t.Fatalf("Recover after torn log: %v", err)
	}
}

// TestNormalCommitDurableAcrossReopen: a clean committed+reclaimed version
// survives a full close/reopen cycle with the same synthetic allocator.
func TestNormalCommitDurableAcrossReopen(t *testing.T) {
	e := newEnv(t)
	s1 := e.openStore(t, nil)
	res, err := s1.PunchHoles(ctxBG(), []pagemap.Hole{{Object: objD, Start: 0, End: 16}})
	if err != nil {
		t.Fatal(err)
	}
	if res.Version != 2 {
		t.Fatalf("version = %d want 2", res.Version)
	}
	if err := s1.Close(); err != nil {
		t.Fatal(err)
	}

	s2 := e.reopenStore(t, nil)
	if s2.Version() != 2 {
		t.Fatalf("reopened head = %d want 2", s2.Version())
	}
	r := mustCurrent(t, s2)
	if z := readFullOrFail(t, r, objD, 0, 16); !bytes.Equal(z, make([]byte, 16)) {
		t.Fatal("durable V2 hole read mismatch")
	}
	if !e.alloc.IsFree(pageD) {
		t.Fatal("reclaimed page lost across reopen")
	}
	if got := s2.ReclaimList(); len(got) != 1 || got[0].State != pagemap.ReclaimReleased {
		t.Fatalf("reclaim list after reopen = %+v", got)
	}
}

// TestOpenRejectsMissingInitialOnEmptyDir ensures the bootstrap input contract
// is enforced.
func TestOpenRejectsMissingInitialOnEmptyDir(t *testing.T) {
	dir := t.TempDir()
	_, err := pagemap.Open(ctxBG(), pagemap.Options{Dir: dir, PageSize: 64})
	if !errors.Is(err, pagemap.ErrInitialRequired) {
		t.Fatalf("Open without Initial err = %v want ErrInitialRequired", err)
	}
}

// TestInitialValidationRejectsOverlappingPhysicalIntervals checks the defensive
// input validation for packed pages.
func TestInitialValidationRejectsOverlappingPhysicalIntervals(t *testing.T) {
	dir := t.TempDir()
	space := pagemap.NewMemPageSpace(128)
	bad := &pagemap.InitialState{
		Sizes: map[pagemap.ObjectID]uint64{objA: 10, objB: 10},
		Extents: []pagemap.Extent{
			{Object: objA, LogStart: 0, Length: 10, Page: pageShared, PhysOff: 0},
			{Object: objB, LogStart: 0, Length: 10, Page: pageShared, PhysOff: 5}, // overlap [5,15)
		},
	}
	_, err := pagemap.Open(ctxBG(), pagemap.Options{
		Dir: dir, PageSize: 128, Pages: space, Initial: bad,
	})
	if err == nil {
		t.Fatal("expected validation error for overlapping physical intervals")
	}
}
