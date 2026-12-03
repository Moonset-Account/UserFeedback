package clocksync_test

import (
	"fmt"

	"clocksync"
)

// ExampleCollector shows out-of-order, interleaved ingestion with duplicate
// receipts collapsing to one sample per round.
func ExampleCollector() {
	c := clocksync.NewCollector()

	// Receipts arrive out of order; the residence corrections arrive last.
	stream := []clocksync.Receipt{
		{Round: 7, Field: clocksync.FieldSlaveReceive, Value: 1234},  // T2
		{Round: 7, Field: clocksync.FieldMasterSend, Value: 1000},    // T1
		{Round: 7, Field: clocksync.FieldMasterReceive, Value: 2100}, // T4
		{Round: 7, Field: clocksync.FieldSlaveSend, Value: 2000},     // T3
		{Round: 7, Field: clocksync.FieldForwardResidence, Value: 12},
		{Round: 7, Field: clocksync.FieldBackwardResidence, Value: 34},
		// An identical retransmission of T1.
		{Round: 7, Field: clocksync.FieldMasterSend, Value: 1000},
	}
	if err := c.AddAll(stream); err != nil {
		panic(err)
	}

	samples := c.Samples()
	st := c.Stats()
	fmt.Printf("samples=%d round=%d duplicates=%d\n", len(samples), samples[0].Round, st.Duplicates)
	fmt.Printf("T1=%d T2=%d T3=%d T4=%d Cf=%d Cb=%d\n",
		samples[0].T1, samples[0].T2, samples[0].T3, samples[0].T4,
		samples[0].Cf, samples[0].Cb)

	// Output:
	// samples=1 round=7 duplicates=1
	// T1=1000 T2=1234 T3=2000 T4=2100 Cf=12 Cb=34
}

// ExampleSolve shows a single round leaving a rational frequency segment and
// the exact host-time range for a queried slave reading.
func ExampleSolve() {
	// H=Q=100, L=10, X=0 (see the package documentation for the formulas).
	sample := clocksync.Sample{
		Round: 1,
		T1:    85, T2: 100, T3: 100, T4: 125,
		Cf: 10, Cb: 20,
	}
	freq := clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(3, 2))

	model, err := clocksync.Solve([]clocksync.Sample{sample}, freq)
	if err != nil {
		panic(err)
	}

	fb := model.FrequencyBounds()
	tr := model.HostTimeRangeNS(200)
	fmt.Printf("feasible frequency=[%s, %s]\n", fb.Min.RatString(), fb.Max.RatString())
	fmt.Printf("host time range for slave reading 200=[%s, %s]\n", tr.Min.RatString(), tr.Max.RatString())

	// Output:
	// feasible frequency=[1/2, 3/2]
	// host time range for slave reading 200=[500/3, 300]
}
