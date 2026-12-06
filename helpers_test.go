package framesched_test

import (
	"errors"
	"reflect"
	"testing"

	"framesched"
)

// gridOf extracts the per-station direction grids in Problem order as
// strings such as "UIDI".
func gridOf(sol *framesched.Solution) []string {
	out := make([]string, len(sol.Stations))
	for i, ss := range sol.Stations {
		b := make([]byte, len(ss.Dir))
		for j, d := range ss.Dir {
			b[j] = d.String()[0]
		}
		out[i] = string(b)
	}
	return out
}

// assertValid runs the library's independent verifier and basic invariants.
func assertValid(t *testing.T, p framesched.Problem, sol *framesched.Solution) {
	t.Helper()
	if sol == nil {
		t.Fatal("nil solution")
	}
	if err := framesched.VerifySolution(p, sol); err != nil {
		t.Fatalf("VerifySolution failed: %v\n%s", err, sol.String())
	}
	if len(sol.LengthsTried) == 0 || sol.LengthsTried[len(sol.LengthsTried)-1] != sol.FrameLen {
		t.Fatalf("LengthsTried=%v should end at FrameLen=%d", sol.LengthsTried, sol.FrameLen)
	}
	for _, ss := range sol.Stations {
		if ss.MaxServiceGap < 1 {
			t.Fatalf("station %s MaxServiceGap=%d", ss.ID, ss.MaxServiceGap)
		}
		if ss.MaxIdleRun != ss.MaxServiceGap-1 {
			// Every cyclic idle run sits between two consecutive services;
			// the longest run is exactly one slot shorter than the max gap.
			t.Fatalf("station %s MaxIdleRun=%d inconsistent with MaxServiceGap=%d",
				ss.ID, ss.MaxIdleRun, ss.MaxServiceGap)
		}
	}
}

// assertShortest re-solves with the cap lowered to L-1 and requires failure,
// giving black-box proof that the returned period is the shortest feasible.
func assertShortest(t *testing.T, p framesched.Problem, sol *framesched.Solution) {
	t.Helper()
	small := p
	small.MaxFrameLen = sol.FrameLen - 1
	_, err := framesched.Solve(small)
	if err == nil {
		t.Fatalf("expected no solution with MaxFrameLen=%d (L*=%d), but Solve succeeded",
			small.MaxFrameLen, sol.FrameLen)
	}
	var ns *framesched.NoSolutionError
	if !asNoSolution(err, &ns) {
		t.Fatalf("expected *NoSolutionError for shortened cap, got %T: %v", err, err)
	}
}

func asNoSolution(err error, target **framesched.NoSolutionError) bool {
	return errors.As(err, target)
}

func assertGridExact(t *testing.T, sol *framesched.Solution, want []string) {
	t.Helper()
	got := gridOf(sol)
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("grid mismatch:\n got: %v\nwant: %v\n%s", got, want, sol.String())
	}
}
