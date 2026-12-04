package predlock_test

import (
	"bytes"
	"reflect"
	"strings"
	"testing"

	"predlock"
)

func TestPredicateEndpointSemantics(t *testing.T) {
	cases := []struct {
		name string
		p    predlock.Predicate
		key  predlock.Key
		want bool
	}{
		{"closed interval low outside", predlock.Range(10, false, 20, false), 9, false},
		{"closed interval low boundary", predlock.Range(10, false, 20, false), 10, true},
		{"closed interval mid", predlock.Range(10, false, 20, false), 15, true},
		{"closed interval high boundary", predlock.Range(10, false, 20, false), 20, true},
		{"closed interval high outside", predlock.Range(10, false, 20, false), 21, false},

		{"open interval low boundary excluded", predlock.Range(10, true, 20, true), 10, false},
		{"open interval low-adjacent included", predlock.Range(10, true, 20, true), 11, true},
		{"open interval mid", predlock.Range(10, true, 20, true), 15, true},
		{"open interval high boundary excluded", predlock.Range(10, true, 20, true), 20, false},
		{"open interval high-adjacent included", predlock.Range(10, true, 20, true), 19, true},

		{"half-open [low,high) low", predlock.Range(10, false, 20, true), 10, true},
		{"half-open [low,high) high", predlock.Range(10, false, 20, true), 20, false},
		{"half-open (low,high] low", predlock.Range(10, true, 20, false), 10, false},
		{"half-open (low,high] high", predlock.Range(10, true, 20, false), 20, true},

		{"equality hit", predlock.Equal(7), 7, true},
		{"equality miss", predlock.Equal(7), 8, false},

		{"low-only inclusive below", predlock.LowRange(10, false), 9, false},
		{"low-only inclusive boundary", predlock.LowRange(10, false), 10, true},
		{"low-only exclusive boundary", predlock.LowRange(10, true), 10, false},
		{"high-only inclusive boundary", predlock.HighRange(20, false), 20, true},
		{"high-only exclusive boundary", predlock.HighRange(20, true), 20, false},
		{"all matches negative", predlock.All(), -100, true},
		{"all matches positive", predlock.All(), 1000000, true},

		{"inverted range matches nothing low side", predlock.Range(30, false, 10, false), 20, false},
		{"degenerate open point empty", predlock.Range(5, true, 5, true), 5, false},
		{"degenerate closed point", predlock.Range(5, false, 5, false), 5, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := tc.p.Matches(tc.key); got != tc.want {
				t.Fatalf("Predicate %s Matches(%d) = %v, want %v", tc.p.String(), int64(tc.key), got, tc.want)
			}
		})
	}
}

func TestPredicateStringNotation(t *testing.T) {
	got := predlock.Range(10, true, 20, false).String()
	if got != "(10, 20]" {
		t.Fatalf("String() = %q, want %q", got, "(10, 20]")
	}
	if got := predlock.Range(1, false, 2, true).String(); got != "[1, 2)" {
		t.Fatalf("String() = %q, want %q", got, "[1, 2)")
	}
	if got := predlock.All().String(); got != "ALL" {
		t.Fatalf("All().String() = %q, want ALL", got)
	}
}

func TestValidationErrorsLeaveStateUntouched(t *testing.T) {
	m := predlock.NewManager()

	if err := applyErr(m, predlock.QueryEvent("ghost", "Q1", predlock.All())); err == nil {
		t.Fatal("query by unknown txn: expected error")
	}
	apply(t, m, predlock.BeginEvent("A"))
	if err := applyErr(m, predlock.BeginEvent("A")); err == nil {
		t.Fatal("duplicate begin: expected error")
	}
	if err := applyErr(m, predlock.RollbackToSavepointEvent("A", "nope")); err == nil {
		t.Fatal("rollback to missing savepoint: expected error")
	}
	apply(t, m, predlock.SavepointEvent("A", "s"))
	apply(t, m, predlock.QueryEvent("A", "Q1", predlock.All()))
	if err := applyErr(m, predlock.QueryEvent("A", "Q1", predlock.All())); err == nil {
		t.Fatal("duplicate query id: expected error")
	}
	if err := applyErr(m, predlock.PhysicalDeleteKeyEvent(42)); err == nil {
		t.Fatal("physical delete of absent key: expected error")
	}
	if err := applyErr(m, predlock.SplitLeafEvent("missing", 5, "n")); err == nil {
		t.Fatal("split missing page: expected error")
	}
	if err := applyErr(m, predlock.MergeLeafEvent("a", "b", "c")); err == nil {
		t.Fatal("merge missing pages: expected error")
	}
	if err := applyErr(m, predlock.CommitEvent("A")); err != nil {
		t.Fatalf("commit A: %v", err)
	}
	if err := applyErr(m, predlock.CommitEvent("A")); err == nil {
		t.Fatal("double commit: expected error")
	}

	if m.StepCount() != 4 { // begin A, savepoint s, Q1, commit A
		t.Fatalf("StepCount = %d, want 4 (failed validations must not append events)", m.StepCount())
	}
	if len(m.Events()) != 4 {
		t.Fatalf("logged events = %d, want 4", len(m.Events()))
	}
}

func TestReplayDeterministicAndJSONRoundTrip(t *testing.T) {
	events := richScript()
	layout := richLayout()

	// Path 1: script replay with the matching initial layout.
	results1, err := predlock.ReplayScriptWithLayout(events, layout)
	if err != nil {
		t.Fatalf("ReplayScriptWithLayout: %v", err)
	}
	results2, err := predlock.ReplayScriptWithLayout(events, layout)
	if err != nil {
		t.Fatalf("second replay: %v", err)
	}
	if !reflect.DeepEqual(results1, results2) {
		t.Fatal("two fresh replays produced different results")
	}

	// Path 2: drive a manager interactively, then replay its own log.
	m := predlock.NewManagerWithLayout(layout)
	var driven []predlock.StepResult
	for _, e := range events {
		r, err := m.Apply(e)
		if err != nil {
			t.Fatalf("driving script at %s: %v", e.Kind, err)
		}
		driven = append(driven, r)
	}
	replayed, err := m.Replay()
	if err != nil {
		t.Fatalf("Manager.Replay: %v", err)
	}
	if !reflect.DeepEqual(driven, replayed) {
		t.Fatal("Manager.Replay results differ from the driven results")
	}
	if !reflect.DeepEqual(driven, results1) {
		t.Fatal("driven manager results differ from ReplayScriptWithLayout results")
	}

	// Path 3: JSON event log round-trip preserves replay behavior.
	data, err := predlock.EncodeEvents(events)
	if err != nil {
		t.Fatalf("EncodeEvents: %v", err)
	}
	decoded, err := predlock.DecodeEvents(data)
	if err != nil {
		t.Fatalf("DecodeEvents: %v", err)
	}
	if !reflect.DeepEqual(decoded, events) {
		t.Fatal("JSON round-trip changed the event script")
	}
	results3, err := predlock.ReplayScriptWithLayout(decoded, layout)
	if err != nil {
		t.Fatalf("replay decoded script: %v", err)
	}
	if !reflect.DeepEqual(results3, results1) {
		t.Fatal("replay of JSON-decoded script differs from original replay")
	}

	// The rich script must actually contain the wakeups the spec cares about:
	// Q2 rollback wakes I70 (T3), Q1 rollback wakes I11 (T2).
	var sawI70Wake, sawI11Wake bool
	for _, r := range results1 {
		for _, g := range r.Granted {
			if g.RequestID == "I70" && g.TxnID == "T3" {
				sawI70Wake = true
			}
			if g.RequestID == "I11" && g.TxnID == "T2" {
				sawI11Wake = true
			}
		}
	}
	if !sawI70Wake || !sawI11Wake {
		t.Fatalf("rich replay missed wakeups: I70=%v I11=%v", sawI70Wake, sawI11Wake)
	}

	report := predlock.FormatReport(results1)
	for _, want := range []string{
		"query=Q1 pred=(10, 30)",
		"query=Q2 pred=[70, 100)",
		"blockedByQueries=[Q1]",
		"blockedByQueries=[Q2]",
		"granted : insert I70(txn=T3,key=70)",
	} {
		if !strings.Contains(report, want) {
			t.Fatalf("report missing %q\n--- report ---\n%s", want, report)
		}
	}
	if !bytes.Contains([]byte(report), []byte("step")) {
		t.Fatal("report looks empty")
	}
	t.Logf("\n%s", report)
}
