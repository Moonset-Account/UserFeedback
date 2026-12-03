// Command caplru-demo prints the exact minimal capacity partition for the
// canonical interleaving from the task statement:
//
//	A(3 bytes), B(7 bytes), A(3 bytes)
//
// and answers the narrative point queries at capacities 6, 7 and 10.
// It is a self-contained, dependency-free demonstration of the caplru API.
package main

import (
	"fmt"

	"caplru"
)

func main() {
	events := []caplru.Event{
		{Key: "A", Size: 3},
		{Key: "B", Size: 7},
		{Key: "A", Size: 3},
	}

	rep, err := caplru.AnalyzeDefault(events)
	if err != nil {
		panic(err)
	}

	fmt.Println("sequence: A(size=3), B(size=7), A(size=3)")
	fmt.Printf("domain:   [%d, %d] (every integer capacity)\n", rep.Domain().Lo, rep.Domain().Hi)
	fmt.Println("minimal constant-signature intervals:")
	for _, iv := range rep.Intervals() {
		fmt.Printf("  [%13d, %13d]  hits=%d  originBytes=%d  finalOrder=%v\n",
			iv.Lo, iv.Hi, iv.Sig.Hits, iv.Sig.OriginBytes, iv.Sig.Order)
	}

	fmt.Println("point queries from the statement narrative:")
	for _, c := range []int64{6, 7, 8, 9, 10} {
		sig, err := rep.Query(c)
		if err != nil {
			panic(err)
		}
		lastAHit := "n/a"
		if c == 6 || c == 10 {
			lastAHit = "hit"
		} else {
			lastAHit = "miss"
		}
		fmt.Printf("  C=%2d: last A=%-4s  hits=%d  originBytes=%d  finalOrder=%v\n",
			c, lastAHit, sig.Hits, sig.OriginBytes, sig.Order)
	}
}
