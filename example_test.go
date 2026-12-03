package stripejournal_test

import (
	"encoding/hex"
	"fmt"

	"stripejournal"
)

// ExampleEngine_revokeEarlierRequest walks the headline scenario: two
// requests share one data block, the earlier arrival is revoked before
// sealing, and the recomputed plan/parity reflect only the survivor.
func ExampleEngine_revokeEarlierRequest() {
	cfg := stripejournal.Config{
		Layout:   stripejournal.Layout{BlockSize: 8, DataBlocks: 2},
		Stripes:  1,
		LogSlots: 4,
	}
	eng, err := stripejournal.NewEngine(cfg, stripejournal.NewMemoryLog())
	if err != nil {
		panic(err)
	}
	// Synthetic committed base: D0="baseD0!!", D1="baseD1!!"; SeedStripe
	// recomputes the parity when nil is passed.
	if err := eng.SeedStripe(0, [][]byte{[]byte("baseD0!!"), []byte("baseD1!!")}, nil); err != nil {
		panic(err)
	}

	first := stripejournal.Request{ID: "first-A", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 0, Data: []byte("AAAA")},
	}}
	second := stripejournal.Request{ID: "second-B", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 4, Data: []byte("BBBB")},
	}}
	if _, err := eng.Admit(first); err != nil {
		panic(err)
	}
	if _, err := eng.Admit(second); err != nil {
		panic(err)
	}
	// Both requests coalesce onto the same data key plus the stripe parity key.
	fmt.Printf("reserved=%d available=%d\n", eng.ReservedSlots(), eng.AvailableSlots())

	// Revoke the earlier-arriving request before the batch is sealed.
	if err := eng.Revoke("first-A"); err != nil {
		panic(err)
	}
	plan, err := eng.Plan()
	if err != nil {
		panic(err)
	}
	fmt.Printf("plan-slots=%d data=%d parity=%d\n", plan.SlotCount(), plan.DataSlots, plan.ParitySlots)
	for _, s := range plan.Slots {
		fmt.Printf("slot %s stripe=%d block=%d image=%s\n",
			s.Kind, s.Stripe, s.Block, hex.EncodeToString(s.Image))
	}

	res, err := eng.Seal()
	if err != nil {
		panic(err)
	}
	snap := eng.Snapshot()
	fmt.Printf("batch=%d D0=%s P=%s\n",
		res.BatchID,
		hex.EncodeToString(snap.Stripes[0].Data[0]),
		hex.EncodeToString(snap.Stripes[0].Parity))

	// Output:
	// reserved=2 available=2
	// plan-slots=2 data=1 parity=1
	// slot data stripe=0 block=0 image=6261736542424242
	// slot parity stripe=0 block=-1 image=0000000006736363
	// batch=1 D0=6261736542424242 P=0000000006736363
}
