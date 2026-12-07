package disccompare_test

import (
	"fmt"

	disccompare "disccompare"
)

func ExampleCompare() {
	a := disccompare.Reading{
		ID:          "drive-A",
		OffsetRange: disccompare.OffsetRange{Min: 0, Max: 0},
		Tracks: []disccompare.Track{{
			ID: "track-1",
			Samples: []disccompare.Sample{
				{Left: 1, Right: 10},
				{Left: 2, Right: 20},
				{Left: 0, Right: 0}, // 真实静音同样参与比较
			},
		}},
	}
	b := a

	report, err := disccompare.Compare(a, b)
	if err != nil {
		panic(err)
	}

	for _, delta := range disccompare.CompatibleDeltas(report) {
		ev := report.Compatible[0]
		fmt.Printf("delta=%d matched=%d\n", delta, ev.MatchedSamples)
		for _, match := range ev.MatchIntervals {
			fmt.Printf("disc=%v A=%v B=%v\n", match.Disc, match.A.Flat, match.B.Flat)
		}
	}

	// Output:
	// delta=0 matched=3
	// disc={0 3} A={0 3} B={0 3}
}
