package linknegotiate_test

import (
	"fmt"

	"example.com/linknegotiate"
)

// Example_retrain shows the runtime re-negotiation path: pair 1 fails at
// runtime, the installer allows at most two rewires, and the failed pair may
// not simply keep its old connection.
func Example_retrain() {
	in := linknegotiate.Input{
		EndA:    []linknegotiate.TierSpec{{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 5}},
		EndB:    []linknegotiate.TierSpec{{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 5}},
		Margins: [][]float64{{10, 6}, {6, 10}},
	}
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		fmt.Println("error:", err)
		return
	}
	fmt.Printf("before: A%d->B%d, A%d->B%d\n",
		prev.Links[0].APair, prev.Links[0].BPair,
		prev.Links[1].APair, prev.Links[1].BPair)

	// A-side pair 1 has lost training margin in both directions. With pair
	// swapping allowed, the only healthy 2-pair wiring is crossed.
	in.Margins = [][]float64{{10, 6}, {6, 1}}
	in.Policy = linknegotiate.Policy{AllowPairSwap: true}

	res, err := linknegotiate.Retrain(in, prev, linknegotiate.RetrainOptions{
		MaxChanges:    2,
		DegradedAPair: 1,
	})
	if err != nil {
		fmt.Println("error:", err)
		return
	}
	fmt.Printf("after:  A%d->B%d, A%d->B%d (changes=%d, minMargin=%g)\n",
		res.Links[0].APair, res.Links[0].BPair,
		res.Links[1].APair, res.Links[1].BPair,
		res.Changes, res.MinMargin)
	// Output:
	// before: A0->B0, A1->B1
	// after:  A0->B1, A1->B0 (changes=2, minMargin=6)
}
