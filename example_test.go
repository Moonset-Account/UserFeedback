package windowintegral

import "fmt"

// ExampleCurve_Window shows exact interpolation for a window lying entirely
// between two samples that are both outside the window.
func ExampleCurve_Window() {
	c := NewCurve([]Sample{
		{Time: 0, Value: RatInt(0)},
		{Time: 10, Value: RatInt(10)},
	}, nil)

	r := c.Window(Window{Start: 3, End: 7})
	fmt.Printf("area=%s covered=%d missing=%d avg=%s\n",
		r.AreaString(), r.CoveredTime, r.MissingTime, r.AverageString())
	// Output: area=20 covered=4 missing=0 avg=5
}

// ExampleMergeFragments shows that grouping three shards arbitrarily gives
// the same canonical curve and window result.
func ExampleMergeFragments() {
	a := Fragment{ID: "A", Samples: []Sample{
		{Time: 0, Value: RatInt(0)}, {Time: 2, Value: RatInt(2)}, {Time: 4, Value: RatInt(4)},
	}}
	b := Fragment{ID: "B", Samples: []Sample{
		{Time: 4, Value: RatInt(4)}, {Time: 6, Value: RatInt(6)}, {Time: 8, Value: RatInt(8)},
	}}
	c := Fragment{ID: "C", Samples: []Sample{
		{Time: 8, Value: RatInt(8)}, {Time: 10, Value: RatInt(10)}, {Time: 12, Value: RatInt(12)},
	}}

	grouped := MergeCurves(MergeFragments(a, b), MergeFragments(c))
	all := MergeFragments(c, b, a)
	w := Window{Start: 1, End: 11}
	fmt.Println(grouped.Window(w).Equal(all.Window(w)))
	fmt.Println(grouped.Window(w).AreaString())
	// Output:
	// true
	// 60
}
