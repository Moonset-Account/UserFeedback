package readahead

import (
	"errors"
	"testing"
	"time"
)

func TestEmptyTraceReturnsEmptyPlan(t *testing.T) {
	in := Input{Config: Config{FixedLatency: ms(1), PerPageLatency: ms(1), MaxResidentPages: 2}}
	r, err := Solve(in)
	if err != nil {
		t.Fatal(err)
	}
	if r.EventCount != 0 || r.ReadCount != 0 || r.TotalBlocking != 0 {
		t.Fatalf("unexpected empty result: %+v", r)
	}
	assertValidPlan(t, in, r)
}

func TestWarmInitialCacheIsHitAtTimeZero(t *testing.T) {
	in := pageInput(
		map[PageID]PageLocation{"p0": {Layer: "L", Offset: 7}},
		[]TouchEvent{{Page: "p0"}},
		Config{FixedLatency: ms(10), PerPageLatency: ms(1), MaxResidentPages: 2},
	)
	in.InitialCache = []PageID{"p0"}
	r := mustSolve(t, in)
	if r.TotalBlocking != 0 || len(r.Reads) != 0 || len(r.Waits) != 0 {
		t.Fatalf("warm cache should produce zero-cost empty plan: %s", dumpResult(r))
	}
	if r.FinishTime != 0 {
		t.Fatalf("FinishTime=%v want 0", r.FinishTime)
	}
}

func TestInputValidationBoundaries(t *testing.T) {
	validPage := map[PageID]PageLocation{"p0": {Layer: "L", Offset: 0}}
	validCfg := Config{FixedLatency: ms(1), PerPageLatency: ms(1), MaxResidentPages: 2}

	t.Run("too many events", func(t *testing.T) {
		pages := make(map[PageID]PageLocation, 13)
		trace := make([]TouchEvent, 13)
		for i := 0; i < 13; i++ {
			id := PageID("p" + string(rune('0'+i)))
			if i >= 10 {
				id = PageID("p" + itoa(i))
			}
			pages[id] = PageLocation{Layer: "L", Offset: int64(i)}
			trace[i] = TouchEvent{Page: id}
		}
		in := Input{Pages: pages, Trace: trace, Config: validCfg}
		_, err := Solve(in)
		if !errors.Is(err, ErrTooManyEvents) {
			t.Fatalf("err=%v want ErrTooManyEvents", err)
		}
	})

	invalidCases := []struct {
		name   string
		mutate func(*Input)
		want   error
	}{
		{"missing page", func(in *Input) { in.Trace[0].Page = "missing" }, ErrInvalidInput},
		{"zero cache", func(in *Input) { in.Config.MaxResidentPages = 0 }, ErrInvalidInput},
		{"negative fixed latency", func(in *Input) { in.Config.FixedLatency = -time.Nanosecond }, ErrInvalidInput},
		{"negative per page", func(in *Input) { in.Config.PerPageLatency = -time.Nanosecond }, ErrInvalidInput},
		{"negative gap", func(in *Input) { in.Trace[0].ComputationGap = -time.Nanosecond }, ErrInvalidInput},
		{"negative offset", func(in *Input) {
			loc := in.Pages["p0"]
			loc.Offset = -1
			in.Pages["p0"] = loc
		}, ErrInvalidInput},
		{"unknown initial cache", func(in *Input) { in.InitialCache = []PageID{"nope"} }, ErrInvalidInput},
		{"initial cache over capacity", func(in *Input) {
			in.Pages["p1"] = PageLocation{Layer: "L", Offset: 1}
			in.InitialCache = []PageID{"p0", "p1"}
			in.Config.MaxResidentPages = 1
		}, ErrInvalidInput},
	}

	for _, tc := range invalidCases {
		t.Run(tc.name, func(t *testing.T) {
			in := pageInput(validPage, []TouchEvent{{Page: "p0"}}, validCfg)
			tc.mutate(&in)
			_, err := Solve(in)
			if !errors.Is(err, tc.want) {
				t.Fatalf("err=%v want %v", err, tc.want)
			}
		})
	}
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var b []byte
	for n > 0 {
		b = append([]byte{byte('0' + n%10)}, b...)
		n /= 10
	}
	return string(b)
}
