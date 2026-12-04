package reconstruct_test

import (
	"fmt"

	"evidence-rebuild"
)

// ExampleReconstruct shows a complete happy-path reconstruction: one exact
// aligned read plus a consistent whole-fragment even parity check.
func ExampleReconstruct() {
	cfg := reconstruct.Config{
		N: 3,
		Reads: []reconstruct.Read{{
			Bits:    "101",
			Weights: reconstruct.UniformWeights(3, 1),
			Offset:  reconstruct.OffsetRef(0),
		}},
		Parity:    []reconstruct.ParityGroup{reconstruct.RangeParity(0, 2, 0)},
		EdgeCosts: [3]float64{0, 0, 0},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		panic(err)
	}
	fmt.Printf("status=%v canonical=%s cost=%.0f unknown=%d optimal=%d\n",
		res.Status, keyOfBits(res.Canonical.Bits), res.OptimalCost,
		len(res.UnknownEvidence), res.OptimalCount)
	// Output: status=[1 0 1] canonical=101 cost=0 unknown=0 optimal=1
}

// ExampleReconstruct_ambiguity shows the parity-only case: even parity on
// three bits admits four equally cheap assignments, so every bit is unknown
// and each carries an opposite-value equal-cost witness.
func ExampleReconstruct_ambiguity() {
	cfg := reconstruct.Config{
		N:      3,
		Parity: []reconstruct.ParityGroup{reconstruct.RangeParity(0, 2, 0)},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		panic(err)
	}
	fmt.Printf("status=%v canonical=%s unknown=%d optimal=%d\n",
		res.Status, keyOfBits(res.Canonical.Bits),
		len(res.UnknownEvidence), res.OptimalCount)
	// Output: status=[-1 -1 -1] canonical=000 unknown=3 optimal=4
}
