package mdinterval

import (
	"testing"
)

// TestSampleExactnessDenseSmallRange exhaustively walks every day of a set of
// short ranges (including boundary months where day-of-month clamps happen) and
// compares the result with the sampled comparison for two random-but-fixed
// interval tables. Any disagreement means the sampling reduction is unsound.
func TestSampleExactnessDenseSmallRange(t *testing.T) {
	type span struct{ a, b string }
	spans := []span{
		{"2023-01-28", "2023-03-02"},
		{"2023-01-30", "2023-02-02"},
		{"2023-02-25", "2023-03-01"},
		{"2023-04-29", "2023-05-02"},
		{"2023-06-29", "2023-07-02"},
		{"2023-08-30", "2023-09-01"},
		{"2023-11-29", "2023-12-01"},
		{"2023-12-30", "2024-01-02"},
		{"2024-02-28", "2024-03-01"},
		{"2023-03-29", "2023-04-02"},
		{"2023-05-30", "2023-06-01"},
		{"2023-09-29", "2023-10-02"},
	}
	intervals := []Interval{
		MustInterval(0, 0), MustInterval(0, 1), MustInterval(0, 28), MustInterval(0, 29),
		MustInterval(0, 30), MustInterval(0, 31), MustInterval(0, -1),
		MustInterval(1, 0), MustInterval(1, -1), MustInterval(1, -2), MustInterval(1, -3),
		MustInterval(1, 1), MustInterval(1, -29), MustInterval(1, -30),
		MustInterval(-1, 0), MustInterval(-1, 1), MustInterval(-1, 30),
		MustInterval(2, -2), MustInterval(2, -60), MustInterval(-2, 60),
	}
	for _, sp := range spans {
		r := mustRange(t, sp.a, sp.b)
		for _, a := range intervals {
			for _, b := range intervals {
				want, _, _, _ := bruteRelation(t, r, a, b)
				got, err := CompareIntervals(r, a, b)
				if err != nil {
					t.Fatal(err)
				}
				if got.Relation != want {
					t.Fatalf("range %s A=%v B=%v: sampled %v, brute %v", r, a, b, got.Relation, want)
				}
				checkWitness(t, r, a, b, got)
			}
		}
	}
}
