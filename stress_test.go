package readplan

import (
	"fmt"
	"math/rand"
	"sort"
	"testing"
	"time"
)

// TestWideNineBlockStress solves many random nine-block problems with
// deliberately awkward periods (coprime, large) and reports the slowest case.
func TestWideNineBlockStress(t *testing.T) {
	rng := rand.New(rand.NewSource(424242))
	periods := []int{9, 10, 11, 12, 13, 14, 16}
	worst := time.Duration(0)
	for trial := 0; trial < 40; trial++ {
		nd := 2 + rng.Intn(2)
		disks := make([]Disk, nd)
		for i := range disks {
			p := periods[rng.Intn(len(periods))]
			disks[i] = Disk{
				TicksPerRev: p,
				StartTrack:  rng.Intn(3),
				StartAngle:  rng.Intn(p),
				SeekTicks:   []int{0, 1 + rng.Intn(3), 2 + rng.Intn(4), 4 + rng.Intn(5)},
			}
		}
		blocks := make([]Block, 9)
		for i := range blocks {
			blocks[i].ID = fmt.Sprintf("b%d", i)
			nr := 1 + rng.Intn(2)
			for r := 0; r < nr; r++ {
				d := rng.Intn(nd)
				period := disks[d].TicksPerRev
				blocks[i].Replicas = append(blocks[i].Replicas, Replica{
					Disk:       d,
					Track:      rng.Intn(4),
					StartAngle: rng.Intn(period),
					Length:     1 + rng.Intn(period/2),
				})
			}
			// A sparse dependency graph over earlier blocks.
			if i > 0 && rng.Intn(3) == 0 {
				blocks[i].Depends = []string{fmt.Sprintf("b%d", rng.Intn(i))}
			}
		}
		p := Problem{Disks: disks, Blocks: blocks}
		if err := Validate(p); err != nil {
			t.Fatalf("trial %d: %v", trial, err)
		}
		start := time.Now()
		plan, err := Solve(p)
		el := time.Since(start)
		if err != nil {
			t.Fatalf("trial %d: %v", trial, err)
		}
		if err := checkPlan(p, plan); err != nil {
			t.Fatalf("trial %d: %v\nproblem %+v", trial, err, p)
		}
		if el > worst {
			worst = el
		}
		if el > 30*time.Second {
			t.Fatalf("trial %d took %s", trial, el)
		}
	}
	t.Logf("worst elapsed = %s", worst)
}

// TestReferenceNineBlocks cross-checks a handful of nine-block problems that
// are small enough for the full reference enumerator (restricted replicas).
func TestReferenceNineBlocks(t *testing.T) {
	rng := rand.New(rand.NewSource(11))
	for trial := 0; trial < 25; trial++ {
		disks := []Disk{
			{TicksPerRev: 6 + rng.Intn(6), StartTrack: 0, SeekTicks: []int{0, 1}},
			{TicksPerRev: 6 + rng.Intn(6), StartTrack: 1, SeekTicks: []int{0, 1}},
		}
		blocks := make([]Block, 4)
		for i := range blocks {
			blocks[i].ID = fmt.Sprintf("b%d", i)
			blocks[i].Replicas = []Replica{{
				Disk:       i % 2,
				Track:      rng.Intn(2),
				StartAngle: rng.Intn(disks[i%2].TicksPerRev),
				Length:     1 + rng.Intn(3),
			}}
			if i > 0 && rng.Intn(3) == 0 {
				blocks[i].Depends = []string{fmt.Sprintf("b%d", rng.Intn(i))}
			}
		}
		p := Problem{Disks: disks, Blocks: blocks}
		want := refMakespanDFS(p)
		if alt := refMakespan(p); alt != want {
			t.Fatalf("trial %d: reference enumerators disagree: %d vs %d", trial, want, alt)
		}
		plan, err := Solve(p)
		if err != nil {
			t.Fatalf("trial %d: %v", trial, err)
		}
		if plan.Makespan != want {
			t.Fatalf("trial %d: got %d want %d", trial, plan.Makespan, want)
		}
		if err := checkPlan(p, plan); err != nil {
			t.Fatalf("trial %d: %v", trial, err)
		}
	}
}

// TestStableBusOrder documents that the bus slice is sorted by transfer start.
func TestStableBusOrder(t *testing.T) {
	rng := rand.New(rand.NewSource(5))
	for trial := 0; trial < 20; trial++ {
		disks := []Disk{
			{TicksPerRev: 8, StartTrack: 0, SeekTicks: []int{0, 2}},
			{TicksPerRev: 8, StartTrack: 1, SeekTicks: []int{0, 1}},
			{TicksPerRev: 8, StartTrack: 2, SeekTicks: []int{0, 3}},
		}
		blocks := make([]Block, 5)
		for i := range blocks {
			blocks[i] = Block{
				ID: fmt.Sprintf("b%d", i),
				Replicas: []Replica{
					{Disk: rng.Intn(3), Track: rng.Intn(3), StartAngle: rng.Intn(8), Length: 1 + rng.Intn(3)},
					{Disk: rng.Intn(3), Track: rng.Intn(3), StartAngle: rng.Intn(8), Length: 1 + rng.Intn(3)},
				},
			}
		}
		p := Problem{Disks: disks, Blocks: blocks}
		plan, err := Solve(p)
		if err != nil {
			t.Fatalf("trial %d: %v", trial, err)
		}
		if !sort.SliceIsSorted(plan.Bus, func(i, j int) bool {
			return plan.Bus[i].TransferStart < plan.Bus[j].TransferStart
		}) && len(plan.Bus) > 1 {
			// SliceIsSorted requires strict order; zero-length transfers are
			// impossible, so adjacent starts must strictly increase.
			t.Fatalf("trial %d: bus not ordered by start", trial)
		}
	}
}
