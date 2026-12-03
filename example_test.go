package caplru_test

import (
	"fmt"

	"caplru"
)

// ExampleAnalyze_canonical reproduces the capacity-6 -> 7 narrative from the
// problem statement and prints the exact minimal partition over [1, 2^40].
func ExampleAnalyze_canonical() {
	events := []caplru.Event{
		{Key: "A", Size: 3},
		{Key: "B", Size: 7},
		{Key: "A", Size: 3},
	}

	rep, err := caplru.AnalyzeDefault(events)
	if err != nil {
		panic(err)
	}
	for _, iv := range rep.Intervals() {
		fmt.Printf("[%d,%d] hits=%d originBytes=%d order=%v\n",
			iv.Lo, iv.Hi, iv.Sig.Hits, iv.Sig.OriginBytes, iv.Sig.Order)
	}

	for _, c := range []int64{6, 7, 10} {
		sig, err := rep.Query(c)
		if err != nil {
			panic(err)
		}
		fmt.Printf("C=%d hits=%d originBytes=%d order=%v\n",
			c, sig.Hits, sig.OriginBytes, sig.Order)
	}

	// Output:
	// [1,2] hits=0 originBytes=13 order=[]
	// [3,6] hits=1 originBytes=10 order=[A]
	// [7,9] hits=0 originBytes=13 order=[A]
	// [10,1099511627776] hits=1 originBytes=10 order=[B A]
	// C=6 hits=1 originBytes=10 order=[A]
	// C=7 hits=0 originBytes=13 order=[A]
	// C=10 hits=1 originBytes=10 order=[B A]
}

// ExampleLibrary_branch shows batch ingestion, an ID-targeted size
// correction, branching from a saved version, and point queries against the
// untouched old version.
func ExampleLibrary_branch() {
	lib, err := caplru.NewLibraryWithDomain(caplru.Domain{Lo: 1, Hi: 40})
	if err != nil {
		panic(err)
	}

	v1, err := lib.Apply(caplru.Batch{Events: []caplru.Event{
		{ID: "a1", Key: "A", Size: 3},
		{ID: "b1", Key: "B", Size: 7},
		{ID: "a2", Key: "A", Size: 3},
	}})
	if err != nil {
		panic(err)
	}

	// A later batch corrects the first A's size (3 -> 8) on a new version.
	v2, err := lib.Apply(caplru.Batch{
		Corrections: []caplru.Correction{{ID: "a1", Size: 8}},
	})
	if err != nil {
		panic(err)
	}

	// A trial branch from the saved v1 adds a new access; v1 and the head
	// v2 are both preserved.
	branch, err := lib.ApplyFrom(v1, caplru.Batch{
		Events: []caplru.Event{{Key: "C", Size: 4}},
	})
	if err != nil {
		panic(err)
	}

	for _, v := range []*caplru.Version{v1, v2, branch} {
		sig, err := v.Query(7)
		if err != nil {
			panic(err)
		}
		fmt.Printf("v%d C=7 hits=%d bytes=%d order=%v events=%d\n",
			v.ID(), sig.Hits, sig.OriginBytes, sig.Order, len(v.Sequence()))
	}

	// Output:
	// v1 C=7 hits=0 bytes=13 order=[A] events=3
	// v2 C=7 hits=0 bytes=18 order=[A] events=3
	// v3 C=7 hits=0 bytes=17 order=[A C] events=4
}
