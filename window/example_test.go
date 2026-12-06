// Package window_test end-to-end example: corrections, out-of-order revisions,
// watermark eviction and an exact rational quantile query.
package window_test

import (
	"fmt"
	"math/big"

	"quantilewindow/window"
)

func ExampleOperator() {
	op := window.New(10) // keep event times in [watermark-10, watermark)
	const p = "host-a"

	// Four measurements; ids 2 and 3 share a value to show id tie-breaking.
	mustIngest := func(r window.Record) {
		if _, err := op.Ingest(p, r); err != nil {
			panic(err)
		}
	}

	mustIngest(window.Record{ID: 1, Revision: 1, EventTime: 1, Op: window.Upsert, Value: big.NewRat(10, 1)})
	mustIngest(window.Record{ID: 2, Revision: 1, EventTime: 2, Op: window.Upsert, Value: big.NewRat(20, 1)})
	mustIngest(window.Record{ID: 3, Revision: 1, EventTime: 3, Op: window.Upsert, Value: big.NewRat(20, 1)})
	mustIngest(window.Record{ID: 4, Revision: 1, EventTime: 4, Op: window.Upsert, Value: big.NewRat(40, 1)})

	// Revision 3 of id 1 arrives before revision 2; only the highest counts.
	mustIngest(window.Record{ID: 1, Revision: 3, EventTime: 1, Op: window.Upsert, Value: big.NewRat(16, 1)})
	mustIngest(window.Record{ID: 1, Revision: 2, EventTime: 1, Op: window.Upsert, Value: big.NewRat(12, 1)})

	op.AdvanceWatermark(p, 10) // window [0,10): all four retained

	// Sorted by (value,id): id1=16, id2=20, id3=20, id4=40.
	res, err := op.Query(p, big.NewRat(1, 2)) // rank = 1.5
	if err != nil {
		panic(err)
	}
	fmt.Printf("n=%d rank=%s lo=id%d hi=id%d score=%s\n",
		res.N, res.Rank.RatString(), res.Lo.ID, res.Hi.ID, res.Score.RatString())

	// Withdraw id 4 by its original identity; the partition keeps three samples.
	mustIngest(window.Record{ID: 4, Revision: 2, EventTime: 4, Op: window.Withdraw})
	top := mustExampleQuery(op, p, big.NewRat(1, 1))
	fmt.Printf("after withdraw n=%d max=%s\n", top.N, top.Score.RatString())

	// Advance so id 1 (event time 1) leaves window [2,12) and is sealed.
	op.AdvanceWatermark(p, 12)
	// A late high revision cannot resurrect the sealed identity.
	mustIngest(window.Record{ID: 1, Revision: 99, EventTime: 5, Op: window.Upsert, Value: big.NewRat(99, 1)})
	fmt.Printf("retired id1=%v visible=%d\n", op.Retired(p, 1), len(op.Samples(p)))

	// Output:
	// n=4 rank=3/2 lo=id2 hi=id3 score=20
	// after withdraw n=3 max=20
	// retired id1=true visible=2
}

func mustExampleQuery(op *window.Operator, p string, q *big.Rat) *window.QuantileResult {
	res, err := op.Query(p, q)
	if err != nil {
		panic(err)
	}
	return res
}
