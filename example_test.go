package committer_test

import (
	"fmt"

	"buscommitter"
)

// ExampleEngine_replay shows the core replay loop: submit an ordered stream,
// deliver out-of-order memory completions at chosen interleavings, drain the
// commit process, and read the commit sequence / peripheral records.
func ExampleEngine_replay() {
	e := committer.NewEngine(committer.Config{
		QueueCapacity: 4,
		InitialRegs:   map[string]uint64{"r1": 0x01},
		InitialDevice: map[uint64]uint64{0x30: 0x77},
	})

	_ = e.Submit(committer.Inst{Seq: 1, Op: committer.OpLoad,
		Reads: []committer.ReadReq{{ID: "r1", Addr: 0x10}}})
	_ = e.Submit(committer.Inst{Seq: 2, Op: committer.OpPeriphRead,
		Addr: 0x30, ClearRegs: []string{"r1"}})
	_ = e.Submit(committer.Inst{Seq: 3, Op: committer.OpBranch, BranchTaken: true})

	// The ordinary read completes; the drain commits everything in order.
	_, _ = e.DeliverCompletion(committer.Completion{RequestID: "r1", OK: true, Data: 0x42})
	_ = e.Drain()

	res := e.Result()
	for _, c := range res.CommitSequence {
		fmt.Printf("commit seq=%d op=%s outcome=%s redirect=%t\n", c.Seq, c.Op, c.Outcome, c.Redirect)
	}
	for _, p := range res.Peripherals {
		fmt.Printf("periph seq=%d %s addr=0x%x value=0x%x r1=0x%x\n",
			p.Seq, p.Kind, p.Addr, p.Value, e.Registers()["r1"])
	}
	fmt.Printf("flushed=%d firstException=%v ignored=%d\n",
		len(res.Flushed), res.FirstException, len(res.Ignored))

	// Output:
	// commit seq=1 op=load outcome=committed redirect=false
	// commit seq=2 op=periph_read outcome=committed redirect=false
	// commit seq=3 op=branch outcome=committed redirect=true
	// periph seq=2 read addr=0x30 value=0x77 r1=0x0
	// flushed=0 firstException=<nil> ignored=0
}
