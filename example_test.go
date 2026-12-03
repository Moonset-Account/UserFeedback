package wsteal

import "fmt"

// Example replays a grow interleaving: a thief reads the front task, the
// owner's push grows the array while the thief is paused, and the commit
// still returns the task exactly once.  Every line is a logged event, so
// go test verifies the printed trace.
func Example() {
	d := New(WithCapacity(2))
	d.Push(Task{ID: 1, Value: "a"})
	d.Push(Task{ID: 2, Value: "b"})

	tk := d.BeginSteal()
	if c, ok := tk.ReadSlot(); ok {
		fmt.Printf("thief read task %d at pos %d of gen %d (slot %d)\n", c.TaskID(), c.Pos, c.Gen, c.Slot)
	}
	d.Push(Task{ID: 3, Value: "c"}) // grows the array while the ticket is paused

	got, out := tk.Commit()
	fmt.Printf("thief commit: task %d outcome %s\n", got.ID, out)
	g0, _ := d.Gen(0)
	fmt.Printf("gen 0: frozen=%v released=%v leases=%d\n", g0.Frozen, g0.Released, g0.Leases)
	g1, _ := d.Gen(1)
	fmt.Printf("gen 1: capacity=%d size=%d lo=%d hi=%d\n", g1.Capacity, g1.Size, g1.Lo, g1.Hi)
	fmt.Printf("remaining=%d\n", d.Len())
	fmt.Printf("stats: growths=%d steals=%d released=%d\n",
		d.Stats().Growths, d.Stats().Steals, d.Stats().GenerationsReleased)

	for _, e := range d.History() {
		fmt.Println(e)
	}

	// Output:
	// thief read task 1 at pos 0 of gen 0 (slot 0)
	// thief commit: task 1 outcome stolen
	// gen 0: frozen=true released=true leases=0
	// gen 1: capacity=4 size=2 lo=1 hi=3
	// remaining=2
	// stats: growths=1 steals=1 released=1
	// step=1 push         gen=0 pos=0 slot=0 task=1
	// step=2 push         gen=0 pos=1 slot=1 task=2
	// step=3 steal-begin  gen=0 pos=0 slot=0
	// step=4 steal-read   gen=0 pos=0 slot=0 task=1
	// step=5 grow         gen=1 prev=0 pos=2
	// step=5 push         gen=1 pos=2 slot=2 task=3
	// step=6 steal-commit gen=0 pos=0 slot=0 task=1 stolen
	// step=6 release      gen=0
}
