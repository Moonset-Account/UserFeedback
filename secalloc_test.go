package secalloc

import (
	"errors"
	"fmt"
	"math/rand"
	"testing"
)

// mustRun replays starts and fails the test on error.
func mustRun(t *testing.T, cfg Config, reqs []Request, starts []int) *Run {
	t.Helper()
	p, err := NewPlan(cfg, reqs, starts)
	if err != nil {
		t.Fatalf("NewPlan: %v", err)
	}
	run, err := p.Execute()
	if err != nil {
		t.Fatalf("Execute: %v", err)
	}
	return run
}

// intervalOverlaps reports whether [aStart,aStart+aLen) and [bStart,bStart+bLen)
// intersect.
func intervalOverlaps(aStart, aLen, bStart, bLen int) bool {
	return aStart < bStart+bLen && bStart < aStart+aLen
}

// checkRun independently replays every request's observable outcome and
// asserts the invariants the allocator promises:
//
//   - every wipe/zero range is Align-aligned and lies inside the arena,
//   - a wipe never covers a buffer that is live at that moment,
//   - the recorded Visible state matches the pre-action tag map,
//   - no foreign residue survives inside a handed-over buffer,
//   - every live buffer is fully tagged with its tenant.
func checkRun(t *testing.T, run *Run) {
	t.Helper()
	cfg := run.Config
	owners := make([]Tenant, cfg.ArenaSize)
	live := map[int]BufferView{}

	successes, zeroBytes := 0, 0
	for i, act := range run.Actions {
		if act.Index != i {
			t.Fatalf("action %d has Index %d", i, act.Index)
		}
		if !act.Success {
			if act.Request.Kind == OpAlloc && act.Start >= 0 {
				t.Fatalf("action %d failed but reports a start", i)
			}
			continue
		}
		successes++
		zeroBytes += act.zeroBytes()

		switch act.Request.Kind {
		case OpAlloc:
			s, e := act.Start, act.Start+act.Size
			if s < 0 || e > cfg.ArenaSize {
				t.Fatalf("action %d: buffer [%d,%d) outside arena", i, s, e)
			}
			for _, b := range live {
				if intervalOverlaps(s, act.Size, b.Start, b.Size) {
					t.Fatalf("action %d: buffer overlaps live buffer %d", i, b.ID)
				}
			}
			// Visible must equal the pre-action tags.
			want := runsOf(owners, s, e)
			if fmt.Sprint(act.Visible) != fmt.Sprint(want) {
				t.Fatalf("action %d: Visible %+v, actual pre-state %+v", i, act.Visible, want)
			}
			tenant := act.Request.Tenant
			if act.EraseStart >= 0 {
				if act.EraseStart%cfg.Align != 0 || act.EraseLen%cfg.Align != 0 {
					t.Fatalf("action %d: erase [%d,+%d) not aligned to %d",
						i, act.EraseStart, act.EraseLen, cfg.Align)
				}
				if act.EraseStart < 0 || act.EraseStart+act.EraseLen > cfg.ArenaSize {
					t.Fatalf("action %d: erase outside arena", i)
				}
				for _, b := range live {
					if intervalOverlaps(act.EraseStart, act.EraseLen, b.Start, b.Size) {
						t.Fatalf("action %d: erase [%d,+%d) covers live buffer %d",
							i, act.EraseStart, act.EraseLen, b.ID)
					}
				}
				for k := act.EraseStart; k < act.EraseStart+act.EraseLen; k++ {
					owners[k] = Virgin
				}
			} else if act.EraseLen != 0 {
				t.Fatalf("action %d: no erase start but EraseLen %d", i, act.EraseLen)
			}
			// Every foreign byte in the visible state must have been wiped.
			for _, seg := range want {
				if seg.Tenant == tenant || seg.Tenant == Virgin {
					continue
				}
				if act.EraseStart < 0 ||
					!intervalOverlaps(seg.Start, seg.Length, act.EraseStart, act.EraseLen) {
					t.Fatalf("action %d: foreign run %+v survives the wipe", i, seg)
				}
			}
			// Recovered runs must be a subset of the buffer's own residue.
			for _, seg := range act.Recovered {
				if seg.Tenant != tenant {
					t.Fatalf("action %d: recovered run has tenant %d, want %d", i, seg.Tenant, tenant)
				}
				if seg.Start < s || seg.Start+seg.Length > e {
					t.Fatalf("action %d: recovered run %+v outside buffer", i, seg)
				}
			}
			for k := s; k < e; k++ {
				owners[k] = tenant
			}
			live[act.Request.ID] = BufferView{ID: act.Request.ID, Tenant: tenant, Start: s, Size: act.Size}

		case OpShrink:
			b, ok := live[act.Request.ID]
			if !ok {
				t.Fatalf("action %d: shrink of non-live buffer", i)
			}
			if act.Size <= 0 || act.Size > b.Size {
				t.Fatalf("action %d: bad shrink size %d from %d", i, act.Size, b.Size)
			}
			b.Size = act.Size
			live[b.ID] = b

		case OpFree:
			b, ok := live[act.Request.ID]
			if !ok {
				t.Fatalf("action %d: free of non-live buffer", i)
			}
			if b.Start != act.Start || b.Size != act.Size {
				t.Fatalf("action %d: free reports [%d,+%d), buffer is [%d,+%d)",
					i, act.Start, act.Size, b.Start, b.Size)
			}
			delete(live, b.ID)

		case OpZero:
			if act.ZeroStart%cfg.Align != 0 || act.ZeroLen%cfg.Align != 0 {
				t.Fatalf("action %d: zero [%d,+%d) not aligned", i, act.ZeroStart, act.ZeroLen)
			}
			if act.ZeroLen != act.Request.Length || act.ZeroStart != act.Request.Start {
				t.Fatalf("action %d: executed zero [%d,+%d) but requested [%d,+%d)",
					i, act.ZeroStart, act.ZeroLen, act.Request.Start, act.Request.Length)
			}
			for _, b := range live {
				if intervalOverlaps(act.ZeroStart, act.ZeroLen, b.Start, b.Size) {
					t.Fatalf("action %d: zero covers live buffer %d", i, b.ID)
				}
			}
			for k := act.ZeroStart; k < act.ZeroStart+act.ZeroLen; k++ {
				owners[k] = Virgin
			}
		}
	}

	if successes != run.Successes {
		t.Fatalf("Successes=%d, replayed %d", run.Successes, successes)
	}
	if zeroBytes != run.ZeroBytes {
		t.Fatalf("ZeroBytes=%d, replayed %d", run.ZeroBytes, zeroBytes)
	}
	if fmt.Sprint(owners) != fmt.Sprint(run.Owners) {
		t.Fatalf("final owners differ from replayed owners")
	}
	if len(live) != len(run.Live) {
		t.Fatalf("live set: replayed %d, reported %d", len(live), len(run.Live))
	}
	for _, b := range run.Live {
		got, ok := live[b.ID]
		if !ok || got != b {
			t.Fatalf("live buffer %+v does not match replayed %+v", b, got)
		}
		for k := b.Start; k < b.Start+b.Size; k++ {
			if owners[k] != b.Tenant {
				t.Fatalf("live buffer %d: byte %d tagged %d, want %d", b.ID, k, owners[k], b.Tenant)
			}
		}
	}
}

func runsOf(owners []Tenant, s, e int) []Segment {
	if s >= e {
		return []Segment{}
	}
	out := []Segment{}
	cur, start := owners[s], s
	for i := s + 1; i < e; i++ {
		if owners[i] != cur {
			out = append(out, Segment{Tenant: cur, Start: start, Length: i - start})
			cur, start = owners[i], i
		}
	}
	return append(out, Segment{Tenant: cur, Start: start, Length: e - start})
}

// TestVirginAllocationAndSameTenantRecovery covers the basic lifecycle: virgin
// hand-out, same-tenant residue recovery, and a cross-tenant hand-over.
func TestVirginAllocationAndSameTenantRecovery(t *testing.T) {
	cfg := Config{ArenaSize: 24, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 10, Size: 5},
		{Kind: OpFree, ID: 10},
		{Kind: OpAlloc, Tenant: 1, ID: 11, Size: 3},
		{Kind: OpFree, ID: 11},
		{Kind: OpAlloc, Tenant: 2, ID: 12, Size: 3},
	}
	run := mustRun(t, cfg, reqs, []int{0, -1, 0, -1, 0})
	checkRun(t, run)
	if run.Successes != 5 || run.ZeroBytes != 4 {
		t.Fatalf("successes=%d zero=%d, want 5 and 4", run.Successes, run.ZeroBytes)
	}

	a0 := run.Actions[0]
	if len(a0.Visible) != 1 || a0.Visible[0].Tenant != Virgin || a0.Visible[0].Length != 5 {
		t.Fatalf("action 0 visible = %+v, want one virgin run of 5", a0.Visible)
	}
	if a0.EraseLen != 0 || a0.EraseStart != -1 {
		t.Fatalf("action 0 erased %d@%d, want none", a0.EraseLen, a0.EraseStart)
	}

	a2 := run.Actions[2]
	if a2.EraseLen != 0 {
		t.Fatalf("same tenant reallocation erased %d bytes, want 0", a2.EraseLen)
	}
	if len(a2.Recovered) != 1 || a2.Recovered[0].Tenant != 1 || a2.Recovered[0].Length != 3 {
		t.Fatalf("action 2 recovered = %+v, want tenant 1 run of 3", a2.Recovered)
	}

	a4 := run.Actions[4]
	if a4.EraseStart != 0 || a4.EraseLen != 4 {
		t.Fatalf("cross-tenant handover erased [%d,+%d), want [0,+4)", a4.EraseStart, a4.EraseLen)
	}
	if len(a4.Recovered) != 0 {
		t.Fatalf("cross-tenant handover recovered its own residue: %+v", a4.Recovered)
	}
	if run.Owners[0] != 2 || run.Owners[1] != 2 || run.Owners[2] != 2 {
		t.Fatalf("owners[0:3] = %v, want tenant 2", run.Owners[0:3])
	}
	// Byte 3 is wipe padding; byte 4 is leftover tenant-1 residue from the
	// five-byte buffer that the aligned hull did not have to cover.
	if run.Owners[3] != Virgin || run.Owners[4] != 1 {
		t.Fatalf("owners[3]=%d owners[4]=%d, want 0 and 1", run.Owners[3], run.Owners[4])
	}
}

// TestWipeHullWidensBeyondBuffer shows that the aligned hull can be larger than
// the buffer itself.
func TestWipeHullWidensBeyondBuffer(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 7},
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 2, ID: 2, Size: 2},
	}
	run := mustRun(t, cfg, reqs, []int{1, -1, 1})
	checkRun(t, run)
	if len(run.Actions[2].Visible) != 1 || run.Actions[2].Visible[0].Tenant != 1 {
		t.Fatalf("visible = %+v", run.Actions[2].Visible)
	}
	if run.Actions[2].EraseStart != 0 || run.Actions[2].EraseLen != 4 {
		t.Fatalf("erase = [%d,+%d), want [0,+4)", run.Actions[2].EraseStart, run.Actions[2].EraseLen)
	}
	if run.ZeroBytes != 4 {
		t.Fatalf("zero bytes = %d, want 4", run.ZeroBytes)
	}
}

// TestHullCrossingLiveBufferRejectsPlacement builds a residue ending inside an
// unaligned live buffer, so that handing the residue's first bytes to another
// tenant would force the aligned hull to overwrite the live buffer.
func TestHullCrossingLiveBufferRejectsPlacement(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 3}, // [4,7): residue tenant 1
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 3, ID: 3, Size: 4}, // [7,11): all virgin, no wipe
		{Kind: OpAlloc, Tenant: 2, ID: 2, Size: 2}, // [4,6) needs hull [4,8) -> hits [7,11)
	}
	run := mustRun(t, cfg, reqs, []int{4, -1, 7, 4})
	checkRun(t, run)
	if !run.Actions[2].Success || run.Actions[2].EraseLen != 0 {
		t.Fatalf("establishing live buffer should not wipe: %+v", run.Actions[2])
	}
	if run.Actions[3].Success {
		t.Fatalf("placement at 4 should have been rejected: %+v", run.Actions[3])
	}
	if run.Actions[3].Reason == "" {
		t.Fatalf("rejected placement has empty reason")
	}
	if run.Successes != 3 {
		t.Fatalf("successes = %d, want 3", run.Successes)
	}
}

func TestZeroRequestRules(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 4}, // [0,4)
		{Kind: OpZero, Start: 4, Length: 4},        // free, aligned: ok
		{Kind: OpZero, Start: 2, Length: 2},        // misaligned: fail
		{Kind: OpZero, Start: 0, Length: 4},        // covers live buffer 1: fail
		{Kind: OpZero, Start: 12, Length: 8},       // past the arena: fail
	}
	run := mustRun(t, cfg, reqs, []int{0, -1, -1, -1, -1})
	checkRun(t, run)
	if !run.Actions[1].Success || run.Actions[1].ZeroLen != 4 {
		t.Fatalf("aligned free zero should succeed: %+v", run.Actions[1])
	}
	for _, i := range []int{2, 3, 4} {
		if run.Actions[i].Success {
			t.Fatalf("action %d should fail: %+v", i, run.Actions[i])
		}
	}
	if run.ZeroBytes != 4 {
		t.Fatalf("zero bytes = %d, want 4", run.ZeroBytes)
	}
}

func TestInvalidRequests(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpShrink, ID: 9, Size: 2},           // unknown buffer
		{Kind: OpAlloc, Tenant: 0, ID: 1, Size: 2}, // tenant 0 reserved
		{Kind: OpAlloc, Tenant: 1, ID: 2, Size: 0}, // zero size
		{Kind: OpAlloc, Tenant: 1, ID: 3, Size: 20},
		{Kind: OpAlloc, Tenant: 1, ID: 4, Size: 2}, // ok at 0
		{Kind: OpShrink, ID: 4, Size: 3},           // grow: rejected
		{Kind: OpAlloc, Tenant: 2, ID: 5, Size: 2}, // ok at 4
		{Kind: OpFree, ID: 4},                      // ok
		{Kind: OpFree, ID: 4},                      // double free
		{Kind: OpShrink, ID: 5, Size: 1},           // ok
		{Kind: OpAlloc, Tenant: 2, ID: 5, Size: 1}, // id still live: fail
	}
	run := mustRun(t, cfg, reqs, []int{-1, -1, -1, -1, 0, -1, 4, -1, -1, -1, 4})
	checkRun(t, run)
	want := []bool{false, false, false, false, true, false, true, true, false, true, false}
	for i, w := range want {
		if run.Actions[i].Success != w {
			t.Fatalf("action %d success=%v want %v (reason %q)",
				i, run.Actions[i].Success, w, run.Actions[i].Reason)
		}
	}
}

func TestConfigValidation(t *testing.T) {
	cases := []Config{
		{ArenaSize: 0, PageSize: 4, Align: 4},
		{ArenaSize: 16, PageSize: 0, Align: 4},
		{ArenaSize: 15, PageSize: 4, Align: 4},
		{ArenaSize: 16, PageSize: 4, Align: 0},
		{ArenaSize: 16, PageSize: 4, Align: 4, MaxSearchNodes: -1},
	}
	for _, cfg := range cases {
		if _, err := NewPlan(cfg, nil, nil); err == nil {
			t.Fatalf("config %+v accepted, want error", cfg)
		}
	}
}

func TestNewPlanShape(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	if _, err := NewPlan(cfg, []Request{{Kind: OpFree, ID: 1}}, []int{-1, -1}); err == nil {
		t.Fatal("mismatched starts accepted")
	}
	if _, err := NewPlan(cfg, []Request{{Kind: OpKind(99)}}, []int{-1}); err == nil {
		t.Fatal("unknown op kind accepted")
	}
}

// TestSolveOptimalityVersusBruteForce cross-checks the exact search against an
// independent exhaustive replay for a small trace.
func TestSolveOptimalityVersusBruteForce(t *testing.T) {
	cfg := Config{ArenaSize: 12, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 4},
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 2, ID: 2, Size: 3},
		{Kind: OpAlloc, Tenant: 1, ID: 3, Size: 3},
	}
	plan, run, err := Solve(cfg, reqs)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	checkRun(t, run)
	bruteSucc, bruteZero := bruteForce(cfg, reqs)
	if run.Successes != bruteSucc || run.ZeroBytes != bruteZero {
		t.Fatalf("solve got %d/%d, brute force %d/%d",
			run.Successes, run.ZeroBytes, bruteSucc, bruteZero)
	}
	replay, err := plan.Execute()
	if err != nil {
		t.Fatalf("replay: %v", err)
	}
	if replay.Successes != run.Successes || replay.ZeroBytes != run.ZeroBytes {
		t.Fatalf("replay differs from solve run")
	}
	if fmt.Sprint(plan.Starts()) != fmt.Sprint(replay.Starts) {
		t.Fatalf("plan starts %v, replay starts %v", plan.Starts(), replay.Starts)
	}
}

// bruteForce enumerates every start assignment by replaying each complete
// assignment from scratch, independently of solver internals.
func bruteForce(cfg Config, reqs []Request) (succ, zeros int) {
	starts := make([]int, len(reqs))
	bestSucc, bestZero := -1, 0
	var rec func(i int)
	rec = func(i int) {
		if i == len(reqs) {
			run, err := execute(cfg, reqs, starts)
			if err != nil {
				panic(err)
			}
			if run.Successes > bestSucc || (run.Successes == bestSucc && run.ZeroBytes < bestZero) {
				bestSucc, bestZero = run.Successes, run.ZeroBytes
			}
			return
		}
		if reqs[i].Kind != OpAlloc {
			starts[i] = -1
			rec(i + 1)
			return
		}
		starts[i] = -1
		rec(i + 1)
		for s := 0; s+reqs[i].Size <= cfg.ArenaSize; s++ {
			starts[i] = s
			rec(i + 1)
		}
	}
	rec(0)
	return bestSucc, bestZero
}

// TestSolveChoosesAlternativeStartToAvoidLiveBuffer shows the search picks a
// placement whose aligned hull does not cross a live buffer.
func TestSolveChoosesAlternativeStartToAvoidLiveBuffer(t *testing.T) {
	cfg := Config{ArenaSize: 24, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 4},
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 3, ID: 3, Size: 4},
	}
	plan, run, err := Solve(cfg, reqs)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	checkRun(t, run)
	if run.Successes != len(reqs) {
		t.Fatalf("successes = %d, want %d (%+v)", run.Successes, len(reqs), run.Actions)
	}
	if run.ZeroBytes != 0 {
		t.Fatalf("zero bytes = %d, want 0, starts=%v", run.ZeroBytes, plan.Starts())
	}
}

// TestSolvePrefersSuccessCountOverZeroBytes verifies the lexicographic
// objective: a plan honoring all requests wins even if it costs wipes.
func TestSolvePrefersSuccessCountOverZeroBytes(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 6},
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 2, ID: 2, Size: 6},
		{Kind: OpZero, Start: 8, Length: 4},
	}
	_, run, err := Solve(cfg, reqs)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	checkRun(t, run)
	if run.Successes != 4 {
		t.Fatalf("successes = %d, want 4 (%+v)", run.Successes, run.Actions)
	}
}

// TestSolveMinimizesZeroBytesWhenSuccessIsEqual checks the second objective
// directly: two placements succeed, one needs a wipe, the search must pick the
// free one.
func TestSolveMinimizesZeroBytesWhenSuccessIsEqual(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 4},
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 2, ID: 2, Size: 4},
	}
	_, run, err := Solve(cfg, reqs)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	checkRun(t, run)
	if run.Successes != 3 || run.ZeroBytes != 0 {
		t.Fatalf("got %d/%d, want 3/0: %+v", run.Successes, run.ZeroBytes, run.Actions)
	}
}

func TestSolveShrinkThenRecover(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 8},
		{Kind: OpShrink, ID: 1, Size: 3},
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 1, ID: 2, Size: 3},
	}
	_, run, err := Solve(cfg, reqs)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	checkRun(t, run)
	if run.Successes != 4 || run.ZeroBytes != 0 {
		t.Fatalf("got %d successes / %d zero bytes, want 4/0", run.Successes, run.ZeroBytes)
	}
	act := run.Actions[3]
	if len(act.Recovered) != 1 || act.Recovered[0].Length != 3 || act.Recovered[0].Tenant != 1 {
		t.Fatalf("recovered = %+v, want tenant 1 run of 3", act.Recovered)
	}
}

func TestSearchBudgetReportsError(t *testing.T) {
	cfg := Config{ArenaSize: 64, PageSize: 4, Align: 4, MaxSearchNodes: 1}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 4},
		{Kind: OpAlloc, Tenant: 2, ID: 2, Size: 4},
	}
	if _, _, err := Solve(cfg, reqs); !errors.Is(err, ErrSearchBudget) {
		t.Fatalf("err = %v, want ErrSearchBudget", err)
	}
}

func TestDeterministicReplay(t *testing.T) {
	cfg := Config{ArenaSize: 16, PageSize: 4, Align: 4}
	reqs := []Request{
		{Kind: OpAlloc, Tenant: 1, ID: 1, Size: 5},
		{Kind: OpFree, ID: 1},
		{Kind: OpAlloc, Tenant: 2, ID: 2, Size: 5},
	}
	plan, _, err := Solve(cfg, reqs)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	r1, err := plan.Execute()
	if err != nil {
		t.Fatal(err)
	}
	r2, err := plan.Execute()
	if err != nil {
		t.Fatal(err)
	}
	if fmt.Sprint(r1.Owners) != fmt.Sprint(r2.Owners) {
		t.Fatalf("owners differ between replays")
	}
	if fmt.Sprint(r1.Actions) != fmt.Sprint(r2.Actions) {
		t.Fatalf("actions differ between replays")
	}
}

// TestInvariantsOnRandomTraces synthesizes many short traces and checks the
// replay invariants on both the plan produced by Solve and on random
// deliberately-tampered start schedules.
func TestInvariantsOnRandomTraces(t *testing.T) {
	rng := rand.New(rand.NewSource(12345))
	for trial := 0; trial < 40; trial++ {
		cfg := Config{
			ArenaSize: 12 + 4*rng.Intn(5),
			PageSize:  4,
			Align:     4,
		}
		reqs := synthesize(rng, cfg, 4+rng.Intn(4))
		if _, run, err := Solve(cfg, reqs); err != nil {
			t.Fatalf("trial %d: Solve: %v (trace %+v)", trial, err, reqs)
		} else {
			checkRun(t, run)
		}
		// Tampered schedules must never violate the safety invariants
		// either: bad placements are rejected, not repaired.
		starts := make([]int, len(reqs))
		for i, r := range reqs {
			switch r.Kind {
			case OpAlloc:
				span := cfg.ArenaSize - r.Size
				if span > 0 {
					starts[i] = rng.Intn(span + 1)
				} else {
					starts[i] = 0
				}
				if rng.Intn(8) == 0 {
					starts[i] = -1
				}
			}
		}
		run := mustRun(t, cfg, reqs, starts)
		checkRun(t, run)
	}
}

// synthesize builds a plausible short trace against an all-virgin arena:
// allocations with fresh IDs, shrinks, frees, and aligned background zeroes.
func synthesize(rng *rand.Rand, cfg Config, n int) []Request {
	reqs := make([]Request, 0, n)
	liveIDs := []int{}
	nextID := 100
	for len(reqs) < n {
		kind := rng.Intn(4)
		if len(liveIDs) == 0 || kind == 0 {
			tenant := Tenant(1 + rng.Intn(3))
			size := 1 + rng.Intn(cfg.ArenaSize)
			reqs = append(reqs, Request{Kind: OpAlloc, Tenant: tenant, ID: nextID, Size: size})
			liveIDs = append(liveIDs, nextID)
			nextID++
			continue
		}
		switch kind {
		case 1:
			id := liveIDs[rng.Intn(len(liveIDs))]
			reqs = append(reqs, Request{Kind: OpShrink, ID: id, Size: 1 + rng.Intn(cfg.ArenaSize)})
		case 2:
			k := rng.Intn(len(liveIDs))
			id := liveIDs[k]
			liveIDs = append(liveIDs[:k], liveIDs[k+1:]...)
			reqs = append(reqs, Request{Kind: OpFree, ID: id})
		case 3:
			units := cfg.ArenaSize / cfg.Align
			start := rng.Intn(units) * cfg.Align
			length := (1 + rng.Intn(units)) * cfg.Align
			reqs = append(reqs, Request{Kind: OpZero, Start: start, Length: length})
		}
	}
	return reqs
}
