package readplan

import (
	"fmt"
	"math/rand"
	"testing"
)

// -------------------------------------------------------------------------
// Independent reference model used by the tests
// -------------------------------------------------------------------------

// refSeek returns the seek duration for a distance using the documented rule.
func refSeek(d Disk, from, to int) int {
	dist := from - to
	if dist < 0 {
		dist = -dist
	}
	last := len(d.SeekTicks) - 1
	if dist > last {
		dist = last
	}
	return d.SeekTicks[dist]
}

// refAligned returns the first t >= at with the head over angle. The head is
// at absolute angle (StartAngle+t) mod TicksPerRev at time t.
func refAligned(d Disk, at, angle int) int {
	for {
		phase := (d.StartAngle + at - angle) % d.TicksPerRev
		if phase < 0 {
			phase += d.TicksPerRev
		}
		if phase == 0 {
			return at
		}
		at += d.TicksPerRev - phase
	}
}

// checkPlan verifies a plan against the raw problem using the reference
// geometry. It returns an error describing the first violated invariant.
func checkPlan(p Problem, plan *Plan) error {
	if plan == nil {
		return fmt.Errorf("nil plan")
	}
	n := len(p.Blocks)
	if len(plan.Bus) != n {
		return fmt.Errorf("bus has %d transfers, want %d", len(plan.Bus), n)
	}
	if plan.Makespan < 0 {
		return fmt.Errorf("negative makespan")
	}
	byID := make(map[string]Block, n)
	for _, b := range p.Blocks {
		byID[b.ID] = b
	}
	seen := make(map[string]bool, n)
	prevEnd := -1
	maxEnd := 0
	for i, st := range plan.Bus {
		blk, ok := byID[st.Block]
		if !ok {
			return fmt.Errorf("step %d: unknown block %q", i, st.Block)
		}
		if seen[st.Block] {
			return fmt.Errorf("step %d: block %q read twice", i, st.Block)
		}
		seen[st.Block] = true
		// Dependencies must already be complete and must not overlap.
		for _, dep := range blk.Depends {
			done := false
			for j := 0; j < i; j++ {
				if plan.Bus[j].Block == dep && plan.Bus[j].TransferEnd <= st.TransferStart {
					done = true
				}
			}
			if !done {
				return fmt.Errorf("step %d: block %q before dependency %q", i, st.Block, dep)
			}
		}
		// Replica must exist and match the step geometry.
		var rep Replica
		found := false
		for _, r := range blk.Replicas {
			if r.Disk == st.Disk && r.Track == st.Track &&
				(p.Disks[st.Disk].StartAngle+st.TransferStart-r.StartAngle)%p.Disks[st.Disk].TicksPerRev == 0 &&
				st.TransferEnd == st.TransferStart+r.Length {
				rep = r
				found = true
				break
			}
		}
		if !found {
			return fmt.Errorf("step %d: block %q has no replica on disk %d track %d", i, st.Block, st.Disk, st.Track)
		}
		if st.Disk < 0 || st.Disk >= len(p.Disks) {
			return fmt.Errorf("step %d: disk %d out of range", i, st.Disk)
		}
		// Seek geometry.
		if want := st.SeekStart + refSeek(p.Disks[st.Disk], st.FromTrack, st.Track); want != st.SeekEnd {
			return fmt.Errorf("step %d: seek end %d, want %d", i, st.SeekEnd, want)
		}
		if st.TransferStart < st.SeekEnd {
			return fmt.Errorf("step %d: transfer starts before seek ends", i)
		}
		if got := refAligned(p.Disks[st.Disk], st.SeekEnd, rep.StartAngle); got != st.EarliestStart {
			return fmt.Errorf("step %d: earliest start %d, want %d", i, st.EarliestStart, got)
		}
		// The transfer must begin on an aligned tick and last exactly Length.
		if (p.Disks[st.Disk].StartAngle+st.TransferStart-rep.StartAngle)%p.Disks[st.Disk].TicksPerRev != 0 {
			return fmt.Errorf("step %d: transfer start %d not aligned for block %q", i, st.TransferStart, st.Block)
		}
		if st.TransferEnd != st.TransferStart+rep.Length {
			return fmt.Errorf("step %d: transfer end %d, want %d", i, st.TransferEnd, st.TransferStart+rep.Length)
		}
		if st.TransferStart < st.EarliestStart {
			return fmt.Errorf("step %d: transfer before earliest start", i)
		}
		if (st.TransferStart-st.EarliestStart)%p.Disks[st.Disk].TicksPerRev != 0 {
			return fmt.Errorf("step %d: transfer start not a whole number of revolutions after earliest", i)
		}
		if want := (st.TransferStart - st.EarliestStart) / p.Disks[st.Disk].TicksPerRev; want != st.SkippedTurns {
			return fmt.Errorf("step %d: skipped turns %d, want %d", i, st.SkippedTurns, want)
		}
		// Bus serialisation.
		if st.TransferStart < prevEnd && prevEnd >= 0 {
			return fmt.Errorf("step %d: transfer overlaps previous transfer (start %d, prev end %d)", i, st.TransferStart, prevEnd)
		}
		prevEnd = st.TransferEnd
		if st.TransferEnd > maxEnd {
			maxEnd = st.TransferEnd
		}
	}
	if maxEnd != plan.Makespan {
		return fmt.Errorf("makespan %d, but bus ends at %d", plan.Makespan, maxEnd)
	}
	// Every disk timeline must agree with the bus and respect its own order.
	if len(plan.Disks) != len(p.Disks) {
		return fmt.Errorf("plan has %d disk timelines, want %d", len(plan.Disks), len(p.Disks))
	}
	for i := range p.Disks {
		dt := plan.Disks[i]
		if dt.Disk != i {
			return fmt.Errorf("disk timeline %d labelled %d", i, dt.Disk)
		}
		prevFree := -1
		prevTrack := p.Disks[i].StartTrack
		for j, s := range dt.Steps {
			fromBus := false
			for _, b := range plan.Bus {
				if b.Block == s.Block && b.Disk == i && b.TransferStart == s.TransferStart {
					fromBus = true
				}
			}
			if !fromBus {
				return fmt.Errorf("disk %d step %d (%q) missing from bus", i, j, s.Block)
			}
			if s.Disk != i {
				return fmt.Errorf("disk %d step %d: wrong disk", i, j)
			}
			if s.SeekStart < prevFree {
				return fmt.Errorf("disk %d step %d: seek starts before head is free", i, j)
			}
			// The head moves from the previous track (or the start track).
			if s.SeekStart != prevFree && prevFree != -1 {
				return fmt.Errorf("disk %d step %d: head idles before seeking (%d vs %d)", i, j, s.SeekStart, prevFree)
			}
			if want := s.SeekStart + refSeek(p.Disks[i], prevTrack, s.Track); want != s.SeekEnd {
				return fmt.Errorf("disk %d step %d: seek end %d, want %d", i, j, s.SeekEnd, want)
			}
			prevFree = s.TransferEnd
			prevTrack = s.Track
		}
	}
	return nil
}

// refMakespan brute-forces the minimal makespan with an independent solver.
func refMakespan(p Problem) int {
	best := 1 << 60
	for _, path := range refPaths(p) {
		if path.makespan < best {
			best = path.makespan
		}
	}
	return best
}

type refPath struct {
	makespan int
	order    []string
	steps    []refStep
}

type refStep struct {
	block string
	disk  int
	from  int
	track int
	start int
	end   int
}

// refPaths enumerates every order/replica combination in DFS order and
// returns each complete schedule's makespan.
func refPaths(p Problem) []refPath {
	n := len(p.Blocks)
	nd := len(p.Disks)
	deps := make([]uint16, n)
	idx := map[string]int{}
	for i, b := range p.Blocks {
		idx[b.ID] = i
	}
	for i, b := range p.Blocks {
		for _, d := range b.Depends {
			deps[i] |= 1 << uint(idx[d])
		}
	}
	free := make([]int, nd)
	track := make([]int, nd)
	for i, d := range p.Disks {
		track[i] = d.StartTrack
	}
	var out []refPath
	var order []string
	var steps []refStep
	var dfs func(done uint16, busEnd int)
	dfs = func(done uint16, busEnd int) {
		if int(done) == (1<<uint(n))-1 {
			out = append(out, refPath{
				makespan: busEnd,
				order:    append([]string(nil), order...),
				steps:    append([]refStep(nil), steps...),
			})
			return
		}
		for b := 0; b < n; b++ {
			if done&(1<<uint(b)) != 0 || deps[b]&^done != 0 {
				continue
			}
			for _, rep := range p.Blocks[b].Replicas {
				d := p.Disks[rep.Disk]
				ready := free[rep.Disk] + refSeek(d, track[rep.Disk], rep.Track)
				first := refAligned(d, ready, rep.StartAngle)
				start := first
				for start < busEnd {
					start += d.TicksPerRev
				}
				end := start + rep.Length
				of, ot := free[rep.Disk], track[rep.Disk]
				free[rep.Disk], track[rep.Disk] = end, rep.Track
				order = append(order, p.Blocks[b].ID)
				steps = append(steps, refStep{
					block: p.Blocks[b].ID, disk: rep.Disk, from: ot,
					track: rep.Track, start: start, end: end,
				})
				dfs(done|1<<uint(b), end)
				order = order[:len(order)-1]
				steps = steps[:len(steps)-1]
				free[rep.Disk], track[rep.Disk] = of, ot
			}
		}
	}
	dfs(0, 0)
	return out
}

// refMakespanDFS is a pruning variant used to double-check refPaths.
func refMakespanDFS(p Problem) int {
	n := len(p.Blocks)
	nd := len(p.Disks)
	deps := make([]uint16, n)
	idx := map[string]int{}
	for i, b := range p.Blocks {
		idx[b.ID] = i
	}
	for i, b := range p.Blocks {
		for _, d := range b.Depends {
			deps[i] |= 1 << uint(idx[d])
		}
	}
	const inf = 1 << 60
	best := inf
	free := make([]int, nd)
	track := make([]int, nd)
	for i, d := range p.Disks {
		track[i] = d.StartTrack
	}
	var dfs func(done uint16, busEnd int)
	dfs = func(done uint16, busEnd int) {
		if int(done) == (1<<uint(n))-1 {
			if busEnd < best {
				best = busEnd
			}
			return
		}
		if busEnd >= best {
			return
		}
		for b := 0; b < n; b++ {
			if done&(1<<uint(b)) != 0 || deps[b]&^done != 0 {
				continue
			}
			for _, rep := range p.Blocks[b].Replicas {
				d := p.Disks[rep.Disk]
				ready := free[rep.Disk] + refSeek(d, track[rep.Disk], rep.Track)
				first := refAligned(d, ready, rep.StartAngle)
				start := first
				for start < busEnd {
					start += d.TicksPerRev
				}
				end := start + rep.Length
				if end >= best {
					continue
				}
				of, ot := free[rep.Disk], track[rep.Disk]
				free[rep.Disk], track[rep.Disk] = end, rep.Track
				dfs(done|1<<uint(b), end)
				free[rep.Disk], track[rep.Disk] = of, ot
			}
		}
	}
	dfs(0, 0)
	return best
}

// -------------------------------------------------------------------------
// Basic geometry
// -------------------------------------------------------------------------

func TestSingleBlockExactTimeline(t *testing.T) {
	// The head starts on track 0 at angle 0; the block starts at angle 10 and
	// the head must wait 10 ticks (no revolution boundary in the way).
	p := Problem{
		Disks: []Disk{{TicksPerRev: 20, StartTrack: 0, StartAngle: 0, SeekTicks: []int{0, 1}}},
		Blocks: []Block{{
			ID:       "a",
			Replicas: []Replica{{Disk: 0, Track: 0, StartAngle: 10, Length: 4}},
		}},
	}
	plan, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if plan.Makespan != 14 {
		t.Fatalf("makespan = %d, want 14", plan.Makespan)
	}
	s := plan.Bus[0]
	if s.SeekEnd != 0 || s.EarliestStart != 10 || s.TransferStart != 10 || s.TransferEnd != 14 {
		t.Fatalf("step = %+v", s)
	}
	if s.SkippedTurns != 0 || s.WaitTicks() != 10 {
		t.Fatalf("skip=%d wait=%d", s.SkippedTurns, s.WaitTicks())
	}
	if err := checkPlan(p, plan); err != nil {
		t.Fatalf("checkPlan: %v", err)
	}
}

func TestSeekDuringRotation(t *testing.T) {
	// Disk phase 3, period 10. Seek from track 0 to track 3 takes 7 ticks.
	// At time 7 the head is at angle (3+7)=10 -> 0. The block begins at angle
	// 8, so the next pass is at time 7 + (8-0) = 15.
	p := Problem{
		Disks: []Disk{{TicksPerRev: 10, StartTrack: 0, StartAngle: 3, SeekTicks: []int{0, 2, 4, 7}}},
		Blocks: []Block{{
			ID:       "a",
			Replicas: []Replica{{Disk: 0, Track: 3, StartAngle: 8, Length: 2}},
		}},
	}
	plan, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	s := plan.Bus[0]
	if s.SeekEnd != 7 || s.EarliestStart != 15 || s.TransferStart != 15 || s.TransferEnd != 17 {
		t.Fatalf("step = %+v", s)
	}
	if plan.Makespan != 17 {
		t.Fatalf("makespan = %d, want 17", plan.Makespan)
	}
	if err := checkPlan(p, plan); err != nil {
		t.Fatalf("checkPlan: %v", err)
	}
}

// -----------------------------------------------------------------
// Deliberately skipping a revolution so another disk gets the bus
// -----------------------------------------------------------------

func TestSkipTurnToYieldBus(t *testing.T) {
	// Disk 0 has a block that can be read from 0 to 4 every 20 ticks.
	// Disk 1 has a block that can only be read from disk 1, from 3 to 5.
	// Reading disk 0 first would push block b to 23..25 (busy at its 3..5
	// window). Giving the bus to b first costs disk 0 one revolution: it
	// reads at 20..24. Final completion 24 < 25, so the optimum deliberately
	// lets disk 0 skip a turn.
	p := Problem{
		Disks: []Disk{
			{TicksPerRev: 20, SeekTicks: []int{0}},
			{TicksPerRev: 20, SeekTicks: []int{0}},
		},
		Blocks: []Block{
			{ID: "a", Replicas: []Replica{{Disk: 0, Track: 0, StartAngle: 0, Length: 4}}},
			{ID: "b", Replicas: []Replica{{Disk: 1, Track: 0, StartAngle: 3, Length: 2}}},
		},
	}
	if got := refMakespan(p); got != 24 {
		t.Fatalf("reference makespan = %d, want 24", got)
	}
	plan, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if plan.Makespan != 24 {
		t.Fatalf("makespan = %d, want 24", plan.Makespan)
	}
	if plan.Bus[0].Block != "b" || plan.Bus[1].Block != "a" {
		t.Fatalf("bus order = %q,%q, want b,a", plan.Bus[0].Block, plan.Bus[1].Block)
	}
	a := plan.Disks[0].Steps[0]
	if a.SkippedTurns != 1 || a.TransferStart != 20 || a.TransferEnd != 24 {
		t.Fatalf("disk 0 step = %+v, want one skipped turn at 20..24", a)
	}
	if err := checkPlan(p, plan); err != nil {
		t.Fatalf("checkPlan: %v", err)
	}
}

// -----------------------------------------------------------------
// Dependencies, replicas and seeks
// -----------------------------------------------------------------

func TestDependenciesAndReplicaChoice(t *testing.T) {
	// c depends on b, b depends on a. a's fast copy is on disk 1, but disk 1
	// is busy seeking, so it should read the slow copy on disk 0.
	p := Problem{
		Disks: []Disk{
			{TicksPerRev: 12, StartTrack: 2, StartAngle: 0, SeekTicks: []int{0, 1, 2, 4}},
			{TicksPerRev: 12, StartTrack: 0, StartAngle: 5, SeekTicks: []int{0, 1, 2, 4}},
		},
		Blocks: []Block{
			{ID: "a", Replicas: []Replica{
				{Disk: 0, Track: 2, StartAngle: 0, Length: 6},
				{Disk: 1, Track: 5, StartAngle: 0, Length: 6},
			}},
			{ID: "b", Replicas: []Replica{
				{Disk: 0, Track: 0, StartAngle: 6, Length: 3},
				{Disk: 1, Track: 1, StartAngle: 2, Length: 3},
			}, Depends: []string{"a"}},
			{ID: "c", Replicas: []Replica{
				{Disk: 0, Track: 1, StartAngle: 3, Length: 2},
				{Disk: 1, Track: 2, StartAngle: 9, Length: 2},
			}, Depends: []string{"b"}},
		},
	}
	if got := refMakespan(p); got != 20 {
		t.Logf("reference makespan = %d", got)
	}
	plan, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if got := refMakespan(p); plan.Makespan != got {
		t.Fatalf("makespan = %d, reference = %d", plan.Makespan, got)
	}
	if err := checkPlan(p, plan); err != nil {
		t.Fatalf("checkPlan: %v", err)
	}
	// Dependency order must be respected by transfer starts.
	ends := map[string]int{}
	for _, s := range plan.Bus {
		ends[s.Block] = s.TransferEnd
	}
	if ends["b"] < ends["a"] || ends["c"] < ends["b"] {
		t.Fatalf("dependencies out of order: %v", ends)
	}
}

// -----------------------------------------------------------------
// Limits and validation
// -----------------------------------------------------------------

func TestNineBlocks(t *testing.T) {
	// A dependency chain of nine blocks across three disks. The chain fixes
	// the order, so the planner must still pick replicas and interleave the
	// seeks correctly.
	blocks := make([]Block, 9)
	for i := 0; i < 9; i++ {
		id := fmt.Sprintf("b%d", i)
		blocks[i] = Block{
			ID: id,
			Replicas: []Replica{
				{Disk: i % 3, Track: i, StartAngle: (i * 4) % 10, Length: 3},
				{Disk: (i + 1) % 3, Track: i + 1, StartAngle: (i*7 + 2) % 10, Length: 3},
			},
		}
		if i > 0 {
			blocks[i].Depends = []string{fmt.Sprintf("b%d", i-1)}
		}
	}
	p := Problem{
		Disks: []Disk{
			{TicksPerRev: 10, StartTrack: 0, SeekTicks: []int{0, 1, 2, 3, 4}},
			{TicksPerRev: 10, StartTrack: 1, SeekTicks: []int{0, 1, 2, 3, 4}},
			{TicksPerRev: 10, StartTrack: 2, SeekTicks: []int{0, 1, 2, 3, 4}},
		},
		Blocks: blocks,
	}
	plan, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if err := checkPlan(p, plan); err != nil {
		t.Fatalf("checkPlan: %v", err)
	}
	if len(plan.Bus) != 9 {
		t.Fatalf("got %d transfers", len(plan.Bus))
	}
}

func TestTenBlocksRejected(t *testing.T) {
	p := Problem{
		Disks: []Disk{{TicksPerRev: 4, SeekTicks: []int{0}}},
	}
	for i := 0; i < 10; i++ {
		p.Blocks = append(p.Blocks, Block{
			ID:       fmt.Sprintf("b%d", i),
			Replicas: []Replica{{Disk: 0, Track: 0, StartAngle: 0, Length: 1}},
		})
	}
	if err := Validate(p); err == nil {
		t.Fatal("expected an error for ten blocks")
	}
	if _, err := Solve(p); err == nil {
		t.Fatal("Solve must reject ten blocks")
	}
}

func TestValidationErrors(t *testing.T) {
	base := func() Problem {
		return Problem{
			Disks: []Disk{{TicksPerRev: 10, SeekTicks: []int{0, 1}}},
			Blocks: []Block{{ID: "a", Replicas: []Replica{{Disk: 0, Track: 0, StartAngle: 1, Length: 2}}},
				{ID: "b", Replicas: []Replica{{Disk: 0, Track: 1, StartAngle: 2, Length: 2}}}},
		}
	}
	cases := []struct {
		name string
		mut  func(*Problem)
	}{
		{"duplicate block", func(p *Problem) { p.Blocks[1].ID = "a" }},
		{"no replica", func(p *Problem) { p.Blocks[0].Replicas = nil }},
		{"bad disk", func(p *Problem) { p.Blocks[0].Replicas[0].Disk = 2 }},
		{"angle too big", func(p *Problem) { p.Blocks[0].Replicas[0].StartAngle = 10 }},
		{"zero length", func(p *Problem) { p.Blocks[0].Replicas[0].Length = 0 }},
		{"length too long", func(p *Problem) { p.Blocks[0].Replicas[0].Length = 11 }},
		{"unknown dep", func(p *Problem) { p.Blocks[1].Depends = []string{"zzz"} }},
		{"self dep", func(p *Problem) { p.Blocks[0].Depends = []string{"a"} }},
		{"cycle", func(p *Problem) {
			p.Blocks[0].Depends = []string{"b"}
			p.Blocks[1].Depends = []string{"a"}
		}},
		{"negative seek", func(p *Problem) { p.Disks[0].SeekTicks[0] = -1 }},
		{"empty seek table", func(p *Problem) { p.Disks[0].SeekTicks = nil }},
		{"bad disk phase", func(p *Problem) { p.Disks[0].StartAngle = -1 }},
	}
	for _, tc := range cases {
		p := base()
		tc.mut(&p)
		if err := Validate(p); err == nil {
			t.Errorf("%s: Validate accepted bad input", tc.name)
		}
		if _, err := Solve(p); err == nil {
			t.Errorf("%s: Solve accepted bad input", tc.name)
		}
	}
}

// -----------------------------------------------------------------
// Determinism and random comparison against the reference
// -----------------------------------------------------------------

func TestDeterministicPlans(t *testing.T) {
	p := Problem{
		Disks: []Disk{
			{TicksPerRev: 16, StartTrack: 1, SeekTicks: []int{0, 2, 3}},
			{TicksPerRev: 16, StartTrack: 0, SeekTicks: []int{0, 1, 4}},
		},
		Blocks: []Block{
			{ID: "x", Replicas: []Replica{
				{Disk: 0, Track: 1, StartAngle: 0, Length: 5},
				{Disk: 1, Track: 2, StartAngle: 4, Length: 5},
			}},
			{ID: "y", Replicas: []Replica{
				{Disk: 1, Track: 0, StartAngle: 6, Length: 3},
			}, Depends: []string{"x"}},
		},
	}
	p1, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	p2, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if p1.Makespan != p2.Makespan || len(p1.Bus) != len(p2.Bus) {
		t.Fatalf("non-deterministic plans: %+v vs %+v", p1, p2)
	}
	for i := range p1.Bus {
		if p1.Bus[i] != p2.Bus[i] {
			t.Fatalf("non-deterministic step %d: %+v vs %+v", i, p1.Bus[i], p2.Bus[i])
		}
	}
}

func TestRandomAgainstReference(t *testing.T) {
	rng := rand.New(rand.NewSource(20261205))
	for iter := 0; iter < 120; iter++ {
		nd := 1 + rng.Intn(3)
		disks := make([]Disk, nd)
		for i := range disks {
			period := 6 + rng.Intn(10)
			tables := make([]int, 1+rng.Intn(3))
			for k := range tables {
				tables[k] = rng.Intn(4)
			}
			disks[i] = Disk{
				TicksPerRev: period,
				StartTrack:  rng.Intn(3),
				StartAngle:  rng.Intn(period),
				SeekTicks:   tables,
			}
		}
		nb := 1 + rng.Intn(4)
		blocks := make([]Block, nb)
		for b := 0; b < nb; b++ {
			blocks[b].ID = fmt.Sprintf("b%d", b)
			nr := 1 + rng.Intn(2)
			for r := 0; r < nr; r++ {
				rep := Replica{
					Disk:       rng.Intn(nd),
					Track:      rng.Intn(4),
					StartAngle: rng.Intn(disks[0].TicksPerRev),
					Length:     1 + rng.Intn(4),
				}
				d := disks[rep.Disk]
				rep.StartAngle = rng.Intn(d.TicksPerRev)
				rep.Length = 1 + rng.Intn(d.TicksPerRev/2+1)
				blocks[b].Replicas = append(blocks[b].Replicas, rep)
			}
			// Only depend on earlier blocks, so the graph stays acyclic.
			for d := 0; d < b; d++ {
				if rng.Intn(4) == 0 {
					blocks[b].Depends = append(blocks[b].Depends, fmt.Sprintf("b%d", d))
				}
			}
		}
		p := Problem{Disks: disks, Blocks: blocks}
		if err := Validate(p); err != nil {
			t.Fatalf("generated invalid problem: %v", err)
		}
		want := refMakespan(p)
		plan, err := Solve(p)
		if err != nil {
			t.Fatalf("iter %d: Solve: %v", iter, err)
		}
		if plan.Makespan != want {
			t.Fatalf("iter %d: makespan %d, reference %d\nproblem: %+v", iter, plan.Makespan, want, p)
		}
		if err := checkPlan(p, plan); err != nil {
			t.Fatalf("iter %d: checkPlan: %v\nproblem: %+v\nplan: %+v", iter, err, p, plan)
		}
	}
}

func TestNineBlocksRandom(t *testing.T) {
	// Nine independent blocks, each with two replicas on two disks. This
	// exercises the full branching factor of the design limit.
	rng := rand.New(rand.NewSource(7))
	disks := []Disk{
		{TicksPerRev: 12, StartTrack: 0, SeekTicks: []int{0, 2, 3}},
		{TicksPerRev: 12, StartTrack: 1, SeekTicks: []int{0, 1, 4}},
	}
	blocks := make([]Block, 9)
	for i := range blocks {
		blocks[i] = Block{
			ID: fmt.Sprintf("b%d", i),
			Replicas: []Replica{
				{Disk: 0, Track: rng.Intn(3), StartAngle: rng.Intn(12), Length: 2 + rng.Intn(4)},
				{Disk: 1, Track: rng.Intn(3), StartAngle: rng.Intn(12), Length: 2 + rng.Intn(4)},
			},
		}
	}
	p := Problem{Disks: disks, Blocks: blocks}
	plan, err := Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if err := checkPlan(p, plan); err != nil {
		t.Fatalf("checkPlan: %v", err)
	}
}
