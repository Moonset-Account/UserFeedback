package overloadwatch

import (
	"fmt"
	"testing"
)

func tracesEqual(a, b []TickRecord) error {
	if len(a) != len(b) {
		return fmt.Errorf("trace length %d != %d", len(a), len(b))
	}
	for i := range a {
		x, y := a[i], b[i]
		if x.Tick != y.Tick || x.EventActive != y.EventActive ||
			x.Aggregated != y.Aggregated || x.HitCount != y.HitCount ||
			x.Run != y.Run || x.Alarm != y.Alarm {
			return fmt.Errorf("tick %d differs: %+v vs %+v", x.Tick, x, y)
		}
		if len(x.Probes) != len(y.Probes) {
			return fmt.Errorf("tick %d probe count differs", x.Tick)
		}
		for j := range x.Probes {
			if x.Probes[j] != y.Probes[j] {
				return fmt.Errorf("tick %d probe %d differs: %+v vs %+v", x.Tick, j, x.Probes[j], y.Probes[j])
			}
		}
	}
	return nil
}

// repoAggregated filters a trace to its aggregation beats.
func repoAggregated(tr []TickRecord) []TickRecord {
	var out []TickRecord
	for _, r := range tr {
		if r.Aggregated {
			out = append(out, r)
		}
	}
	return out
}

// lastActive returns the last tick where the event was active, or -1.
func lastActive(tr []TickRecord) int64 {
	var last int64 = -1
	for _, r := range tr {
		if r.EventActive {
			last = r.Tick
		}
	}
	return last
}

func TestHelpers(t *testing.T) {
	// A trace where the event is active on ticks 0 and 1 only.
	tr := []TickRecord{
		{Tick: 0, EventActive: true},
		{Tick: 1, EventActive: true},
		{Tick: 2},
		{Tick: 3},
	}
	if got := lastActive(tr); got != 1 {
		t.Fatalf("lastActive = %d, want 1", got)
	}
	if err := tracesEqual(tr, tr); err != nil {
		t.Fatalf("self comparison: %v", err)
	}
}
