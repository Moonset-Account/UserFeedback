package blockshrink

import (
	"errors"
	"fmt"
	"reflect"
	"testing"
)

const testBlockSize = 32

// narrativeRequest builds the headline scenario: N=32 volume, P=20 retained
// prefix, no transit pool. The prefix holds scattered allocated extents with
// small holes; the tail [20,32) holds three extents. Total live data 18
// blocks + 1 fixed block fits the 20-block prefix.
//
// Physical layout (blocks):
//
//	0        fixed metadata
//	[1,4)    F1 len3   [4,5) hole1
//	[5,7)    F2 len2   [7,9) hole2
//	[9,11)   F3 len2   [11,12) hole3
//	[12,15)  F4 len3   [15,18) hole4
//	[18,20)  F5 len2
//	[20,24)  T1 len4   [24,26) T2 len2   [26,32) free tail hole
func narrativeRequest() Request {
	return Request{
		TotalBlocks:   32,
		PrefixLength:  20,
		TransitBlocks: 0,
		BlockSize:     testBlockSize,
		Fixed:         []BlockID{0},
		Segments: []Segment{
			{View: "vol", Logical: 0, Length: 3, Phys: 1},   // F1
			{View: "vol", Logical: 3, Length: 2, Phys: 5},   // F2
			{View: "vol", Logical: 5, Length: 2, Phys: 9},   // F3
			{View: "vol", Logical: 7, Length: 3, Phys: 12},  // F4
			{View: "vol", Logical: 10, Length: 2, Phys: 18}, // F5
			{View: "vol", Logical: 12, Length: 4, Phys: 20}, // T1
			{View: "vol", Logical: 16, Length: 2, Phys: 24}, // T2
		},
		ViewSizes: map[string]int64{"vol": 18},
		Seed:      42,
	}
}

func assertPlanError(t *testing.T, err error, code ReasonCode) *PlanError {
	t.Helper()
	if err == nil {
		t.Fatalf("expected *PlanError code %s, got nil", code)
	}
	var pe *PlanError
	if !errors.As(err, &pe) {
		t.Fatalf("expected *PlanError, got %T: %v", err, err)
	}
	if pe.Code != code {
		t.Fatalf("expected reason code %s, got %s (message=%s)", code, pe.Code, pe.Message)
	}
	if pe.Message == "" {
		t.Fatalf("PlanError %s has empty message", code)
	}
	return pe
}

func assertPlanErrorReq(t *testing.T, req Request, code ReasonCode) *PlanError {
	t.Helper()
	_, err := NewPlan(req)
	return assertPlanError(t, err, code)
}

// TestNarrativePlanSequence locks the deterministic constructive schedule for
// the headline fragmented-tail scenario and checks reclaim accounting.
func TestNarrativePlanSequence(t *testing.T) {
	req := narrativeRequest()
	plan, err := NewPlan(req)
	if err != nil {
		t.Fatalf("NewPlan failed: %v", err)
	}
	if plan.PlannerPath != "constructive" {
		t.Fatalf("expected constructive path, got %q", plan.PlannerPath)
	}
	if len(plan.Runs) != 7 {
		t.Fatalf("expected 7 runs, got %d", len(plan.Runs))
	}

	want := []Step{
		{RunID: "run-3", Src: BlockRange{Start: 12, Length: 3}, Dst: BlockRange{Start: 26, Length: 3}, Kind: "park"},
		{RunID: "run-4", Src: BlockRange{Start: 18, Length: 2}, Dst: BlockRange{Start: 11, Length: 2}, Kind: "final"},
		{RunID: "run-5", Src: BlockRange{Start: 20, Length: 4}, Dst: BlockRange{Start: 13, Length: 4}, Kind: "final"},
		{RunID: "run-6", Src: BlockRange{Start: 24, Length: 2}, Dst: BlockRange{Start: 17, Length: 2}, Kind: "final"},
		{RunID: "run-1", Src: BlockRange{Start: 5, Length: 2}, Dst: BlockRange{Start: 29, Length: 2}, Kind: "park"},
		{RunID: "run-1", Src: BlockRange{Start: 29, Length: 2}, Dst: BlockRange{Start: 4, Length: 2}, Kind: "final"},
		{RunID: "run-2", Src: BlockRange{Start: 9, Length: 2}, Dst: BlockRange{Start: 6, Length: 2}, Kind: "final"},
		{RunID: "run-3", Src: BlockRange{Start: 26, Length: 3}, Dst: BlockRange{Start: 8, Length: 3}, Kind: "final"},
	}
	if len(plan.Steps) != len(want) {
		t.Fatalf("expected %d steps, got %d:\n%v", len(want), len(plan.Steps), formatSteps(plan.Steps))
	}
	for i, w := range want {
		got := plan.Steps[i]
		if got.Index != i {
			t.Errorf("step %d Index=%d", i, got.Index)
		}
		if got.RunID != w.RunID || got.Src != w.Src || got.Dst != w.Dst || got.Kind != w.Kind {
			t.Errorf("step %d mismatch:\n want %s %s->%s kind=%s\n got  %s %s->%s kind=%s",
				i, w.RunID, w.Src, w.Dst, w.Kind, got.RunID, got.Src, got.Dst, got.Kind)
		}
		if len(got.Reclaim) != 1 || got.Reclaim[0] != w.Src {
			t.Errorf("step %d reclaim = %v, want [%s]", i, got.Reclaim, w.Src)
		}
		if len(got.Switch) == 0 {
			t.Errorf("step %d has no switch refs", i)
		}
	}

	// Every step's reclaim range is exactly its source and all switch refs
	// belong to the step's run.
	for _, st := range plan.Steps {
		for _, ref := range st.Switch {
			if ref.Length != st.Length {
				t.Errorf("step %d ref length mismatch", st.Index)
			}
		}
		ids := st.ReclaimBlockIDs()
		if len(ids) != int(st.Length) {
			t.Errorf("step %d reclaim ids count %d want %d", st.Index, len(ids), st.Length)
		}
	}

	// Full replay must verify every logical read and finish with all live
	// runs inside the prefix and the whole tail free of references.
	rp, err := NewReplayer(req, plan)
	if err != nil {
		t.Fatalf("NewReplayer failed: %v", err)
	}
	rep, err := rp.RunAll()
	if err != nil {
		t.Fatalf("RunAll failed: %v", err)
	}
	if !rep.OK {
		t.Fatalf("final verification failed: %v", rep.Failures)
	}
	if rep.BlockChecks != 18*testBlockSize/testBlockSize { // 18 mapped blocks
		t.Errorf("BlockChecks=%d want 18", rep.BlockChecks)
	}
	for _, ri := range plan.Runs {
		loc, ok := rp.CurrentLocation(ri.ID)
		if !ok {
			t.Fatalf("run %s missing location", ri.ID)
		}
		if loc.End() > BlockID(req.PrefixLength) {
			t.Errorf("run %s ends at %s outside prefix", ri.ID, loc)
		}
	}
	rc := rp.ReferenceCount()
	for b := BlockID(req.PrefixLength); b < BlockID(req.TotalBlocks); b++ {
		if rc[b] != 0 {
			t.Errorf("tail block %d still referenced %d time(s) after plan", b, rc[b])
		}
	}
	for b := BlockID(req.TotalBlocks); b < BlockID(req.TotalBlocks+req.TransitBlocks); b++ {
		if rc[b] != 0 {
			t.Errorf("transit block %d still referenced after plan", b)
		}
	}
	// Exactly one copy per step (8), no extra copies.
	if rp.CopyCount() != len(plan.Steps) {
		t.Errorf("copy count=%d want %d", rp.CopyCount(), len(plan.Steps))
	}
}

func formatSteps(steps []Step) string {
	out := ""
	for _, s := range steps {
		out += fmt.Sprintf("  #%d %s %s->%s %s reclaim=%v\n", s.Index, s.RunID, s.Src, s.Dst, s.Kind, s.Reclaim)
	}
	return out
}

// TestReclaimBecomesUnreferencedAfterCommit drives the narrative plan one
// phase at a time and checks the per-step reclaim blocks drop to refcount 0
// only after the switch (they stay referenced during the copy phase).
func TestReclaimBecomesUnreferencedAfterCommit(t *testing.T) {
	req := narrativeRequest()
	plan, err := NewPlan(req)
	if err != nil {
		t.Fatal(err)
	}
	rp, err := NewReplayer(req, plan)
	if err != nil {
		t.Fatal(err)
	}
	for i := range plan.Steps {
		st := &plan.Steps[i]
		if err := rp.Copy(st); err != nil {
			t.Fatalf("step %d Copy: %v", i, err)
		}
		// Before commit: source still referenced by all its mappings.
		rcBefore := rp.ReferenceCount()
		for _, b := range st.Src.Blocks() {
			if rcBefore[b] == 0 {
				t.Fatalf("step %d: source block %d unreferenced during copy phase", i, b)
			}
		}
		rep, err := rp.Verify()
		if err != nil || !rep.OK {
			t.Fatalf("step %d copy-phase verify failed: %v %v", i, err, rep)
		}
		if err := rp.Commit(st); err != nil {
			t.Fatalf("step %d Commit: %v", i, err)
		}
		// After commit: reported reclaim range has zero references.
		rcAfter := rp.ReferenceCount()
		for _, b := range st.Reclaim[0].Blocks() {
			if rcAfter[b] != 0 {
				t.Fatalf("step %d: reclaimed block %d refcount=%d want 0", i, b, rcAfter[b])
			}
		}
		// Destination carries exactly the run's references (shared count).
		for _, b := range st.Dst.Blocks() {
			if rcAfter[b] != len(st.Switch) {
				t.Fatalf("step %d: dst block %d refcount=%d want %d (shared group)", i, b, rcAfter[b], len(st.Switch))
			}
		}
		rep, err = rp.Verify()
		if err != nil || !rep.OK {
			t.Fatalf("step %d commit-phase verify failed: %v %v", i, err, rep)
		}
	}
}

// sharedRequest: one 4-block run in the tail jointly referenced by the main
// volume and two snapshots; a free 12-block hole covers the prefix.
func sharedRequest() Request {
	return Request{
		TotalBlocks:   16,
		PrefixLength:  10,
		TransitBlocks: 0,
		BlockSize:     16,
		Segments: []Segment{
			{View: "vol", Logical: 0, Length: 4, Phys: 12},
			{View: "snap-a", Logical: 0, Length: 4, Phys: 12},
			{View: "snap-b", Logical: 4, Length: 4, Phys: 12},
		},
		ViewSizes: map[string]int64{"vol": 4, "snap-a": 4, "snap-b": 8},
		Seed:      7,
	}
}

// TestSharedSnapshotsRemainShared verifies the sharing requirement: the
// shared run is copied exactly once, the single atomic switch repoints all
// three views to the same new range, refcount is 3 there and 0 at the old
// tail range, and every view reads identical canonical values.
func TestSharedSnapshotsRemainShared(t *testing.T) {
	req := sharedRequest()
	plan, err := NewPlan(req)
	if err != nil {
		t.Fatal(err)
	}
	if len(plan.Runs) != 1 || !plan.Runs[0].Shared {
		t.Fatalf("expected one shared run, got %+v", plan.Runs)
	}
	if len(plan.Steps) != 1 {
		t.Fatalf("expected exactly 1 step (one copy for the shared run), got %d: %v", len(plan.Steps), formatSteps(plan.Steps))
	}
	st := plan.Steps[0]
	if st.RunID != plan.Runs[0].ID || st.Src != (BlockRange{Start: 12, Length: 4}) || st.Dst != (BlockRange{Start: 0, Length: 4}) {
		t.Fatalf("unexpected step: %s %s->%s", st.RunID, st.Src, st.Dst)
	}
	if len(st.Switch) != 3 {
		t.Fatalf("atomic switch must cover all 3 referencing segments, got %d", len(st.Switch))
	}
	views := map[string]bool{}
	for _, ref := range st.Switch {
		views[ref.View] = true
	}
	if !reflect.DeepEqual(views, map[string]bool{"vol": true, "snap-a": true, "snap-b": true}) {
		t.Fatalf("switch views = %v", views)
	}

	rp, err := NewReplayer(req, plan)
	if err != nil {
		t.Fatal(err)
	}

	// Interrupt immediately after the copy, before the switch: all views
	// must still read the original tail blocks correctly.
	rep, err := rp.RunUntil(0, PhaseAfterCopy)
	if err != nil {
		t.Fatalf("RunUntil AfterCopy: %v", err)
	}
	if !rep.OK {
		t.Fatalf("after-copy verification failures: %v", rep.Failures)
	}
	if rp.Phase() != ReplayCopied || rp.NextStep() != 0 {
		t.Fatalf("unexpected phase state %s next=%d", rp.Phase(), rp.NextStep())
	}
	rc := rp.ReferenceCount()
	for _, b := range st.Src.Blocks() {
		if rc[b] != 3 {
			t.Fatalf("old shared block %d refcount=%d want 3 before switch", b, rc[b])
		}
	}
	for _, b := range st.Dst.Blocks() {
		if rc[b] != 0 {
			t.Fatalf("copied-but-unswitched dst block %d refcount=%d want 0", b, rc[b])
		}
	}
	// The copied bytes are already identical to the source image.
	for j := int64(0); j < st.Length; j++ {
		sb := st.Src.Start + BlockID(j)
		db := st.Dst.Start + BlockID(j)
		if !reflect.DeepEqual(rp.blocks[sb], rp.blocks[db]) {
			t.Fatalf("copied block %d differs from source %d", db, sb)
		}
	}

	// Now commit and verify sharing at the new location.
	if err := rp.Commit(&plan.Steps[0]); err != nil {
		t.Fatalf("commit: %v", err)
	}
	rep, err = rp.Verify()
	if err != nil || !rep.OK {
		t.Fatalf("after-commit verify failed: %v %v", err, rep)
	}
	if rp.CopyCount() != 1 {
		t.Fatalf("shared run must be copied once, copyCount=%d", rp.CopyCount())
	}
	rc = rp.ReferenceCount()
	for _, b := range st.Dst.Blocks() {
		if rc[b] != 3 {
			t.Fatalf("new shared block %d refcount=%d want 3 (sharing preserved)", b, rc[b])
		}
	}
	for _, b := range st.Src.Blocks() {
		if rc[b] != 0 {
			t.Fatalf("old tail block %d refcount=%d want 0", b, rc[b])
		}
	}
	loc, _ := rp.CurrentLocation(plan.Runs[0].ID)
	if loc != st.Dst {
		t.Fatalf("run location=%s want %s", loc, st.Dst)
	}
}

// fragmentedRequest is the boundary case: four length-2 runs separated by
// length-1 holes, with the last run ending exactly at TotalBlocks so no
// in-volume trailing hole adjoins the transit pool. Inside N=11/P=10 every
// in-volume free gap is too small for a run; only the transit pool can
// provide a fitting contiguous destination.
//
//	layout: [0,2)R0 [2,3)hole [3,5)R1 [5,6)hole [6,8)R2 [8,9)hole [9,11)R3
func fragmentedRequest(k int64) Request {
	return Request{
		TotalBlocks:   11,
		PrefixLength:  10,
		TransitBlocks: k,
		BlockSize:     16,
		Segments: []Segment{
			{View: "vol", Logical: 0, Length: 2, Phys: 0},
			{View: "vol", Logical: 2, Length: 2, Phys: 3},
			{View: "vol", Logical: 4, Length: 2, Phys: 6},
			{View: "vol", Logical: 6, Length: 2, Phys: 9},
		},
		ViewSizes: map[string]int64{"vol": 8},
		Seed:      11,
	}
}

func TestFragmentedPrefixTransitBoundary(t *testing.T) {
	// K=0: no contiguous destination for any run -> clear no-move reason.
	_, err := NewPlan(fragmentedRequest(0))
	pe := assertPlanError(t, err, ReasonNoMoveSpace)
	if pe.Details["largest_free_gap"] != "1" {
		t.Errorf("largest_free_gap detail=%q want 1", pe.Details["largest_free_gap"])
	}
	if pe.Details["smallest_run"] != "2" {
		t.Errorf("smallest_run detail=%q want 2", pe.Details["smallest_run"])
	}
	if pe.Details["transit_blocks"] != "0" {
		t.Errorf("transit_blocks detail=%q want 0", pe.Details["transit_blocks"])
	}

	// K=1 gives a single transit block, still shorter than a 2-block run.
	_, err = NewPlan(fragmentedRequest(1))
	pe1 := assertPlanError(t, err, ReasonNoMoveSpace)
	if pe1.Details["largest_free_gap"] != "1" {
		t.Errorf("K=1 largest_free_gap detail=%q want 1", pe1.Details["largest_free_gap"])
	}

	// K=2 gives exactly one fitting transit run and bootstraps compaction.
	plan, err := NewPlan(fragmentedRequest(2))
	if err != nil {
		t.Fatalf("K=2 should be feasible: %v", err)
	}
	if len(plan.Steps) != 4 {
		t.Fatalf("expected 4 steps (one park + three placements), got %d:\n%v", len(plan.Steps), formatSteps(plan.Steps))
	}
	if plan.Steps[0].Kind != "park" || plan.Steps[0].Dst != (BlockRange{Start: 11, Length: 2}) {
		t.Fatalf("first step should park run-1 in transit [11,13), got %+v", plan.Steps[0])
	}
	if plan.Steps[0].Src != (BlockRange{Start: 3, Length: 2}) {
		t.Fatalf("park source should be run-1 [3,5), got %s", plan.Steps[0].Src)
	}
	rp, err := NewReplayer(fragmentedRequest(2), plan)
	if err != nil {
		t.Fatal(err)
	}
	rep, err := rp.RunAll()
	if err != nil {
		t.Fatalf("replay: %v", err)
	}
	if !rep.OK {
		t.Fatalf("fragmented replay verification failed: %v", rep.Failures)
	}
	rc := rp.ReferenceCount()
	for b := BlockID(10); b < BlockID(13); b++ { // tail block 10 + transit [11,13)
		if rc[b] != 0 {
			t.Errorf("block %d should be free at end, refcount=%d", b, rc[b])
		}
	}
}

// TestFixedBlockInTailReason checks the explicitly required diagnostic:
// sufficient aggregate space is irrelevant when pinned metadata sits in the
// tail.
func TestFixedBlockInTailReason(t *testing.T) {
	req := Request{
		TotalBlocks:   20,
		PrefixLength:  10,
		TransitBlocks: 4,
		BlockSize:     16,
		Fixed:         []BlockID{2, 15}, // block 2 is in prefix, 15 in tail
		Segments: []Segment{
			{View: "vol", Logical: 0, Length: 2, Phys: 12},
			{View: "vol", Logical: 2, Length: 2, Phys: 16},
		},
		Seed: 3,
	}
	pe := assertPlanErrorReq(t, req, ReasonFixedInTail)
	want := []BlockID{15}
	if !reflect.DeepEqual(pe.FixedTail, want) {
		t.Errorf("FixedTail=%v want %v", pe.FixedTail, want)
	}
	if !containsSubstr(pe.Message, "fixed metadata") {
		t.Errorf("message should explain fixed tail blocker: %s", pe.Message)
	}

	// Fixed range crossing the boundary is reported block-by-block.
	req2 := req
	req2.Fixed = nil
	req2.FixedRanges = []BlockRange{{Start: 9, Length: 3}} // [9,12): blocks 9 prefix, 10,11 tail
	pe = assertPlanErrorReq(t, req2, ReasonFixedInTail)
	if !reflect.DeepEqual(pe.FixedTail, []BlockID{10, 11}) {
		t.Errorf("range FixedTail=%v want [10 11]", pe.FixedTail)
	}
}

func TestInsufficientSpaceReason(t *testing.T) {
	req := Request{
		TotalBlocks:   16,
		PrefixLength:  4,
		TransitBlocks: 0,
		BlockSize:     16,
		Segments: []Segment{
			{View: "vol", Logical: 0, Length: 3, Phys: 8},
			{View: "vol", Logical: 3, Length: 3, Phys: 12},
		},
	}
	pe := assertPlanErrorReq(t, req, ReasonInsufficientSpace)
	if pe.NeedBlocks != 6 || pe.HaveBlocks != 4 {
		t.Errorf("capacity numbers need=%d have=%d want 6/4", pe.NeedBlocks, pe.HaveBlocks)
	}
}

func TestFixedBarrierPlacementReasons(t *testing.T) {
	// P=10 with fixed block 5 splits the prefix into segments of cap 5 and 4;
	// three length-3 runs (9 blocks total, exactly the available capacity)
	// cannot be packed without crossing the fixed block.
	req := Request{
		TotalBlocks: 16, PrefixLength: 10, BlockSize: 16,
		Fixed: []BlockID{5},
		Segments: []Segment{
			{View: "vol", Logical: 0, Length: 3, Phys: 0},
			{View: "vol", Logical: 3, Length: 3, Phys: 10},
			{View: "vol", Logical: 6, Length: 3, Phys: 13},
		},
	}
	assertPlanErrorReq(t, req, ReasonNoContiguousPlacement)

	// A single run longer than every fixed-free segment gets the dedicated
	// reason.
	req2 := Request{
		TotalBlocks: 16, PrefixLength: 10, BlockSize: 16,
		Fixed: []BlockID{5},
		Segments: []Segment{
			{View: "vol", Logical: 0, Length: 6, Phys: 10},
		},
	}
	pe := assertPlanErrorReq(t, req2, ReasonRunTooLargeForPrefixSegment)
	if pe.Details["largest_segment"] != "5" {
		t.Errorf("largest_segment detail=%q want 5", pe.Details["largest_segment"])
	}
}

// TestInterruptAtEveryStepAndPhase runs a fresh replayer for every step and
// both switch phases and asserts all logical reads verify.
func TestInterruptAtEveryStepAndPhase(t *testing.T) {
	req := narrativeRequest()
	plan, err := NewPlan(req)
	if err != nil {
		t.Fatal(err)
	}
	for i := range plan.Steps {
		for _, phase := range []Phase{PhaseAfterCopy, PhaseAfterCommit} {
			rp, err := NewReplayer(req, plan)
			if err != nil {
				t.Fatal(err)
			}
			rep, err := rp.RunUntil(i, phase)
			if err != nil {
				t.Fatalf("step %d phase %s RunUntil: %v", i, phase, err)
			}
			if rep == nil || !rep.OK {
				t.Fatalf("step %d phase %s verification not OK: %+v", i, phase, rep)
			}
			if rep.BlockChecks == 0 {
				t.Fatalf("step %d phase %s: no block checks performed", i, phase)
			}
			switch phase {
			case PhaseAfterCopy:
				if rp.Phase() != ReplayCopied || rp.NextStep() != i {
					t.Fatalf("step %d AfterCopy state phase=%s next=%d", i, rp.Phase(), rp.NextStep())
				}
				if rp.CommittedCount() != i {
					t.Fatalf("step %d AfterCopy committed=%d want %d", i, rp.CommittedCount(), i)
				}
			case PhaseAfterCommit:
				if rp.Phase() != ReplayIdle || rp.NextStep() != i+1 {
					t.Fatalf("step %d AfterCommit state phase=%s next=%d", i, rp.Phase(), rp.NextStep())
				}
				if rp.CommittedCount() != i+1 {
					t.Fatalf("step %d AfterCommit committed=%d want %d", i, rp.CommittedCount(), i+1)
				}
			}
		}
	}
}

// TestHookInterruptAndReport exercises the Hooks/Run interruption API.
func TestHookInterruptAndReport(t *testing.T) {
	req := sharedRequest()
	plan, err := NewPlan(req)
	if err != nil {
		t.Fatal(err)
	}

	rp, _ := NewReplayer(req, plan)
	var seen int
	rep, err := rp.Run(Hooks{AfterCopy: func(r *Replayer, st *Step) error {
		seen++
		return ErrInterrupt
	}})
	if err == nil {
		t.Fatal("expected InterruptError, got nil")
	}
	var ie *InterruptError
	if !errors.As(err, &ie) {
		t.Fatalf("expected *InterruptError, got %T: %v", err, err)
	}
	if ie.Phase != PhaseAfterCopy || ie.StepIndex != 0 || ie.Report == nil || !ie.Report.OK {
		t.Fatalf("unexpected interrupt: %+v report=%+v", ie, ie.Report)
	}
	if rep != ie.Report {
		t.Fatal("Run should return the same report carried by InterruptError")
	}
	if seen != 1 {
		t.Fatalf("AfterCopy hook calls=%d want 1", seen)
	}

	rp2, _ := NewReplayer(req, plan)
	_, err = rp2.Run(Hooks{AfterCommit: func(r *Replayer, st *Step) error { return ErrInterrupt }})
	if !errors.As(err, &ie) || ie.Phase != PhaseAfterCommit {
		t.Fatalf("expected AfterCommit interrupt, got %v", err)
	}
	if ie.Report == nil || !ie.Report.OK {
		t.Fatalf("commit interrupt report not OK: %+v", ie.Report)
	}
}

// TestReplayerPhaseGuardsAndUnsafeDestination checks the defensive execution
// guards: phase ordering, step ordering, and rejection of a destination that
// still overlaps a referenced block.
func TestReplayerPhaseGuardsAndUnsafeDestination(t *testing.T) {
	req := narrativeRequest()
	plan, err := NewPlan(req)
	if err != nil {
		t.Fatal(err)
	}

	// Commit before Copy is rejected.
	rp, _ := NewReplayer(req, plan)
	if err := rp.Commit(&plan.Steps[0]); err == nil {
		t.Fatal("Commit before Copy must fail")
	}

	// Wrong step index is rejected.
	if err := rp.Copy(&plan.Steps[1]); err == nil {
		t.Fatal("Copy of step 1 before step 0 must fail")
	}

	// Copy step 0, then a second Copy without Commit is rejected.
	if err := rp.Copy(&plan.Steps[0]); err != nil {
		t.Fatalf("Copy step0: %v", err)
	}
	if err := rp.Copy(&plan.Steps[0]); err == nil {
		t.Fatal("double Copy must fail")
	}
	if err := rp.Commit(&plan.Steps[0]); err != nil {
		t.Fatalf("Commit step0: %v", err)
	}

	// Tamper step 0's destination (run-3, length 3, source [12,15)) to a
	// range occupied by run-0 at [1,4); the safety guard must refuse to
	// overwrite a still-referenced block.
	rp2, _ := NewReplayer(req, plan)
	tampered := plan.Steps[0]
	tampered.Dst = BlockRange{Start: 1, Length: 3} // overlaps run-0 at [1,4)
	err = rp2.Copy(&tampered)
	if err == nil {
		t.Fatal("copy into a still-referenced destination must be rejected")
	}
	if !containsSubstr(err.Error(), "still referenced") {
		t.Fatalf("error should mention still-referenced block: %v", err)
	}
	// The rejected copy must not have advanced the phase.
	if rp2.Phase() != ReplayIdle || rp2.NextStep() != 0 {
		t.Fatalf("rejected copy mutated phase: %s next=%d", rp2.Phase(), rp2.NextStep())
	}

	// Overlapping source/destination is rejected too.
	badOverlap := plan.Steps[0]
	badOverlap.Dst = plan.Steps[0].Src
	rp3, _ := NewReplayer(req, plan)
	if err := rp3.Copy(&badOverlap); err == nil {
		t.Fatal("overlapping src/dst copy must fail")
	}
}

// TestExplicitPayloadMovesVerbatim supplies crafted bytes and checks they
// survive relocation exactly.
func TestExplicitPayloadMovesVerbatim(t *testing.T) {
	req := Request{
		TotalBlocks: 8, PrefixLength: 6, BlockSize: 8,
		Segments: []Segment{
			{
				View: "vol", Logical: 0, Length: 2, Phys: 6,
				Data: []byte{0xAA, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
					0xBB, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77},
			},
		},
	}
	plan, err := NewPlan(req)
	if err != nil {
		t.Fatal(err)
	}
	rp, err := NewReplayer(req, plan)
	if err != nil {
		t.Fatal(err)
	}
	rep, err := rp.RunAll()
	if err != nil || !rep.OK {
		t.Fatalf("replay failed: %v %v", err, rep)
	}
	loc, _ := rp.CurrentLocation(plan.Runs[0].ID)
	for j := int64(0); j < 2; j++ {
		got := rp.blocks[loc.Start+BlockID(j)]
		want := req.Segments[0].Data[j*8 : (j+1)*8]
		if !reflect.DeepEqual(got, want) {
			t.Fatalf("block %d payload=%x want %x", j, got, want)
		}
	}
}

func containsSubstr(s, sub string) bool {
	return len(s) >= len(sub) && (func() bool {
		for i := 0; i+len(sub) <= len(s); i++ {
			if s[i:i+len(sub)] == sub {
				return true
			}
		}
		return false
	})()
}

// TestPlanAndReplayConvenience covers the one-shot entry point.
func TestPlanAndReplayConvenience(t *testing.T) {
	p, rep, err := PlanAndReplay(sharedRequest())
	if err != nil {
		t.Fatalf("PlanAndReplay: %v", err)
	}
	if p == nil || rep == nil || !rep.OK {
		t.Fatalf("bad result plan=%v report=%+v", p != nil, rep)
	}
}
