package linknegotiate_test

import (
	"fmt"

	"example.com/linknegotiate"
)

// Example_negotiate shows a 4-pair cable whose top tier cannot meet the
// threshold once crosstalk is charged, so the planner negotiates the next tier
// down and reports the wiring and per-pair remaining margins.
func Example_negotiate() {
	in := linknegotiate.Input{
		EndA: []linknegotiate.TierSpec{
			{Name: "2.5G", Mbps: 2500, Pairs: 4, MinMargin: 12},
			{Name: "1G", Mbps: 1000, Pairs: 4, MinMargin: 6},
		},
		EndB: []linknegotiate.TierSpec{
			{Name: "2.5G", Mbps: 2500, Pairs: 4, MinMargin: 12},
			{Name: "1G", Mbps: 1000, Pairs: 4, MinMargin: 6},
		},
		Margins: [][]float64{
			{14, 1, 1, 1},
			{1, 14, 1, 1},
			{1, 1, 13, 1},
			{1, 1, 1, 13},
		},
		// Every enabled pair loses 2 units of margin to each of the other
		// three enabled pairs, i.e. 6 in total.
		Crosstalk: [][]float64{
			{0, 2, 2, 2},
			{2, 0, 2, 2},
			{2, 2, 0, 2},
			{2, 2, 2, 0},
		},
		Policy: linknegotiate.Policy{AllowPairSwap: true},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		fmt.Println("error:", err)
		return
	}
	fmt.Printf("speed=%s pairs=%d threshold=%g minMargin=%g\n", res.Speed, res.Pairs, res.Threshold, res.MinMargin)
	for _, l := range res.Links {
		fmt.Printf("  A%d -> B%d flip=%v margin=%.1f\n", l.APair, l.BPair, l.PolarityFlip, l.Margin)
	}
	// Output:
	// speed=1G pairs=4 threshold=6 minMargin=7
	//   A0 -> B0 flip=false margin=8.0
	//   A1 -> B1 flip=false margin=8.0
	//   A2 -> B2 flip=false margin=7.0
	//   A3 -> B3 flip=false margin=7.0
}
