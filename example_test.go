package readplan

import (
	"fmt"
)

// ExamplePlan shows a two-disk problem. Block "b" is only on disk 1 and
// becomes readable at tick 3; block "a" is only on disk 0 and is readable
// from tick 0 to tick 4 of every 20-tick revolution. Reading a first would
// make b wait a whole revolution, so the optimal plan deliberately lets
// disk 0 skip one revolution while b uses the bus.
func ExamplePlan() {
	p := Problem{
		Disks: []Disk{
			{TicksPerRev: 20, StartTrack: 0, StartAngle: 0, SeekTicks: []int{0}},
			{TicksPerRev: 20, StartTrack: 0, StartAngle: 0, SeekTicks: []int{0}},
		},
		Blocks: []Block{
			{ID: "a", Replicas: []Replica{{Disk: 0, Track: 0, StartAngle: 0, Length: 4}}},
			{ID: "b", Replicas: []Replica{{Disk: 1, Track: 0, StartAngle: 3, Length: 2}}},
		},
	}
	plan, err := Solve(p)
	if err != nil {
		fmt.Println("error:", err)
		return
	}
	fmt.Println("makespan", plan.Makespan)
	for _, s := range plan.Bus {
		fmt.Printf("%s: seek [%d,%d) wait [%d,%d) bus [%d,%d) skipped=%d\n",
			s.Block, s.SeekStart, s.SeekEnd, s.SeekEnd, s.TransferStart,
			s.TransferStart, s.TransferEnd, s.SkippedTurns)
	}
	// Output:
	// makespan 24
	// b: seek [0,0) wait [0,3) bus [3,5) skipped=0
	// a: seek [0,0) wait [0,20) bus [20,24) skipped=1
}
