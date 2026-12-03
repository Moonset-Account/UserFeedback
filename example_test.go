package cenet_test

import (
	"fmt"

	"cenet"
)

// ExampleCompile shows the full compile-then-replay flow on six wires
// selecting the two smallest records, including adversarial padding and the
// fixed wire-number trace shared by every replay.
func ExampleCompile() {
	n, k := 6, 2
	candidate, err := cenet.OddEvenTransposition(n)
	if err != nil {
		panic(err)
	}
	sched, err := cenet.Compile(n, k, candidate, nil)
	if err != nil {
		panic(err)
	}
	fmt.Printf("mode=%s candidateComparators=%d executedComparators=%d removed=%d\n",
		sched.Mode, sched.CandidateComparators, sched.Layers.ComparatorCount(), sched.RemovedComparators)

	first := []cenet.Record{
		{Key: 9, Index: 0},
		{Key: 1, Index: 1},
		{Key: 5, Index: 2},
		{Key: 1, Index: 3, Padding: true},
		{Key: -9, Index: 4, Padding: true}, // tiny key, but padding: must not win
		{Key: 3, Index: 5},
	}
	second := []cenet.Record{
		{Key: 0, Index: 0, Padding: true},
		{Key: 0, Index: 1},
		{Key: 0, Index: 2, Padding: true},
		{Key: 0, Index: 3},
		{Key: 0, Index: 4, Padding: true},
		{Key: 0, Index: 5},
	}
	out1, trace1, err := sched.RunTrace(first)
	if err != nil {
		panic(err)
	}
	_, trace2, err := sched.RunTrace(second)
	if err != nil {
		panic(err)
	}
	fmt.Printf("prefix=[key:%d idx:%d pad:%t, key:%d idx:%d pad:%t]\n",
		out1[0].Key, out1[0].Index, out1[0].Padding,
		out1[1].Key, out1[1].Index, out1[1].Padding)
	fmt.Printf("staticTrace=%v\n", sched.Trace())
	fmt.Printf("replayTracesIdentical=%v\n", equalInts(trace1, trace2) && equalInts(trace1, sched.Trace()))
	// Output:
	// mode=exhaustive candidateComparators=15 executedComparators=9 removed=6
	// prefix=[key:1 idx:1 pad:false, key:3 idx:5 pad:false]
	// staticTrace=[3 4 2 3 4 5 1 2 3 4 0 1 2 3 1 2 0 1]
	// replayTracesIdentical=true
}

func equalInts(a, b []int) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
