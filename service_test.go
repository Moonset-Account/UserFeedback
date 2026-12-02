package semset_test

import (
	"context"
	"errors"
	"math"
	"testing"
	"time"

	"semset"
)

// newService builds a Service with t.Cleanup closing it.
func newService(t *testing.T, capacity, initial map[string]int64) *semset.Service {
	t.Helper()
	s, err := semset.New(semset.Config{Capacity: capacity, Initial: initial})
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	t.Cleanup(func() { _ = s.Close() })
	return s
}

func open(t *testing.T, s *semset.Service, name string) *semset.Session {
	t.Helper()
	sess, err := s.OpenSession(name)
	if err != nil {
		t.Fatalf("OpenSession(%q): %v", name, err)
	}
	return sess
}

func submit(t *testing.T, s *semset.Service, sess *semset.Session, req semset.Request) {
	t.Helper()
	if err := s.Submit(sess, req); err != nil {
		t.Fatalf("Submit(%v): %v", req.Ops, err)
	}
}

// asyncSubmit runs Submit in a goroutine and returns a buffered channel
// carrying its result.
func asyncSubmit(s *semset.Service, sess *semset.Session, req semset.Request) <-chan error {
	ch := make(chan error, 1)
	go func() { ch <- s.Submit(sess, req) }()
	return ch
}

// asyncSubmitContext is asyncSubmit with a context.
func asyncSubmitContext(ctx context.Context, s *semset.Service, sess *semset.Session, req semset.Request) <-chan error {
	ch := make(chan error, 1)
	go func() { ch <- s.SubmitContext(ctx, sess, req) }()
	return ch
}

// waitPending polls until want requests are queued, failing on timeout.
func waitPending(t *testing.T, s *semset.Service, want int) {
	t.Helper()
	deadline := time.Now().Add(2 * time.Second)
	for {
		if s.Pending() == want {
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("timed out waiting for %d pending requests (have %d)", want, s.Pending())
		}
		time.Sleep(time.Millisecond)
	}
}

// await reads a submitted result with a timeout.
func await(t *testing.T, ch <-chan error) error {
	t.Helper()
	select {
	case err := <-ch:
		return err
	case <-time.After(2 * time.Second):
		t.Fatalf("timed out waiting for queued request to finish")
		return nil
	}
}

// pendingResult asserts the queued request has not resolved yet.
func pendingResult(t *testing.T, ch <-chan error, what string) {
	t.Helper()
	select {
	case err := <-ch:
		t.Fatalf("%s resolved early with %v", what, err)
	default:
	}
}

func wantValue(t *testing.T, s *semset.Service, name string, want int64) {
	t.Helper()
	got, err := s.Value(name)
	if err != nil {
		t.Fatalf("Value(%q): %v", name, err)
	}
	if got != want {
		t.Fatalf("counter %q = %d, want %d", name, got, want)
	}
}

func wantErrorIs(t *testing.T, err, target error, what string) {
	t.Helper()
	if !errors.Is(err, target) {
		t.Fatalf("%s: got %v, want errors.Is(..., %v)", what, err, target)
	}
}

func TestNewValidation(t *testing.T) {
	cases := []struct {
		name string
		cfg  semset.Config
	}{
		{"nil capacity", semset.Config{}},
		{"empty name", semset.Config{Capacity: map[string]int64{"": 1}}},
		{"negative capacity", semset.Config{Capacity: map[string]int64{"a": -1}}},
		{
			"initial unknown counter",
			semset.Config{Capacity: map[string]int64{"a": 1}, Initial: map[string]int64{"b": 0}},
		},
		{
			"initial below zero",
			semset.Config{Capacity: map[string]int64{"a": 1}, Initial: map[string]int64{"a": -1}},
		},
		{
			"initial above capacity",
			semset.Config{Capacity: map[string]int64{"a": 1}, Initial: map[string]int64{"a": 2}},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := semset.New(tc.cfg); !errors.Is(err, semset.ErrInvalidConfig) {
				t.Fatalf("New(%+v) error = %v, want ErrInvalidConfig", tc.cfg, err)
			}
		})
	}

	s, err := semset.New(semset.Config{Capacity: map[string]int64{"a": 2}, Initial: map[string]int64{"a": 1}})
	if err != nil {
		t.Fatalf("valid New: %v", err)
	}
	if _, err := s.Value("a"); err != nil {
		t.Fatalf("Value(a): %v", err)
	}
	wantValue(t, s, "a", 1)
	if _, err := s.Value("missing"); !errors.Is(err, semset.ErrUnknownCounter) {
		t.Fatalf("Value(missing) = %v, want ErrUnknownCounter", err)
	}
}

func TestBasicAcquireRelease(t *testing.T) {
	s := newService(t, map[string]int64{"cpu": 2, "gpu": 1}, nil)
	sess := open(t, s, "worker")

	submit(t, s, sess, semset.Request{Ops: []semset.Op{semset.Add("cpu", 1), semset.Add("gpu", 1)}})
	wantValue(t, s, "cpu", 1)
	wantValue(t, s, "gpu", 1)
	if got := sess.Ledger(); got["cpu"] != 1 || got["gpu"] != 1 {
		t.Fatalf("ledger = %v, want cpu:1 gpu:1", got)
	}

	submit(t, s, sess, semset.Request{Ops: []semset.Op{semset.Sub("cpu", 1), semset.Sub("gpu", 1)}})
	wantValue(t, s, "cpu", 0)
	wantValue(t, s, "gpu", 0)
	if got := sess.Ledger(); len(got) != 0 {
		t.Fatalf("ledger = %v, want empty after net-zero release", got)
	}
}

func TestSameCounterRepeatedAndOrderedZero(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, map[string]int64{"a": 1})
	sess := open(t, s, "ordered")

	// The temporary copy visits zero between the two changes, then comes
	// back to the starting value; the request must still commit.
	req := semset.Request{Ops: []semset.Op{
		semset.Sub("a", 1), // a: 1 -> 0
		semset.Zero("a"),   // satisfied mid-request
		semset.Add("a", 1), // a: 0 -> 1
		semset.Sub("a", 1), // a: 1 -> 0
		semset.Add("a", 1), // a: 0 -> 1
	}}
	submit(t, s, sess, req)
	wantValue(t, s, "a", 1)
	if got := sess.Ledger(); len(got) != 0 {
		t.Fatalf("ledger = %v, want empty (net delta is zero)", got)
	}
}

func TestZeroConditionFailureIsImmediate(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, map[string]int64{"a": 1})
	sess := open(t, s, "z")

	err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Zero("a")}})
	wantErrorIs(t, err, semset.ErrNotZero, "Zero on a=1")
	if s.Pending() != 0 {
		t.Fatalf("immediate failure queued a request")
	}
	wantValue(t, s, "a", 1)
}

func TestFailedRequestLeavesNothingBehind(t *testing.T) {
	s := newService(t, map[string]int64{"a": 3, "b": 2}, map[string]int64{"a": 1})
	sess := open(t, s, "atomic")
	before := s.Snapshot()

	// a would go to zero and then b would overflow; the whole group must
	// roll back, including the revoke-marked Give.
	err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Sub("a", 1), semset.Add("b", 3)}})
	wantErrorIs(t, err, semset.ErrInsufficient, "overflowing group")
	if after := s.Snapshot(); after["a"] != before["a"] || after["b"] != before["b"] {
		t.Fatalf("snapshot changed after failed request: before=%v after=%v", before, after)
	}
	if got := sess.Ledger(); len(got) != 0 {
		t.Fatalf("failed request recorded ledger entries: %v", got)
	}
	if s.Pending() != 0 {
		t.Fatalf("immediate failure left %d pending", s.Pending())
	}
}

func TestNonRevokeOpsDoNotEnterLedger(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, nil)
	holder := open(t, s, "holder")
	plain := open(t, s, "plain")

	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.Add("a", 2)}})
	submit(t, s, plain, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 2)}})
	wantValue(t, s, "a", 0)
	if got := plain.Ledger(); len(got) != 0 {
		t.Fatalf("plain ops recorded ledger: %v", got)
	}
	submit(t, s, plain, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 2)}})
	wantValue(t, s, "a", 2)
	if got := holder.Ledger(); got["a"] != 2 {
		t.Fatalf("holder ledger = %v, want a:2", got)
	}
}

func TestBoundViolationsAreRejected(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, map[string]int64{"a": 2})
	sess := open(t, s, "bounds")

	err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}})
	wantErrorIs(t, err, semset.ErrInsufficient, "take beyond upper bound")
	wantValue(t, s, "a", 2)

	s2 := newService(t, map[string]int64{"a": 2}, nil)
	sess2 := open(t, s2, "bounds")
	if err := s2.Submit(sess2, semset.Request{Ops: []semset.Op{semset.Sub("a", 1)}}); !errors.Is(err, semset.ErrInsufficient) {
		t.Fatalf("give below zero = %v, want ErrInsufficient", err)
	}
	wantValue(t, s2, "a", 0)
}

func TestOverflowIsReported(t *testing.T) {
	s := newService(t, map[string]int64{"a": math.MaxInt64}, map[string]int64{"a": math.MaxInt64})
	sess := open(t, s, "overflow")
	err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}})
	wantErrorIs(t, err, semset.ErrOverflow, "int64 overflow")
	if s.Pending() != 0 {
		t.Fatalf("overflow request queued")
	}
}

func TestOperationValidation(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, nil)
	sess := open(t, s, "validation")

	cases := []struct {
		name string
		op   semset.Op
		good error
	}{
		{"empty counter", semset.Op{Counter: "", Delta: 1}, semset.ErrBadOperation},
		{"unknown counter", semset.Op{Counter: "b", Delta: 1}, semset.ErrUnknownCounter},
		{"zero delta", semset.Op{Counter: "a"}, semset.ErrBadOperation},
		{"zero with delta", semset.Op{Counter: "a", Delta: 1, Zero: true}, semset.ErrBadOperation},
		{"zero with revoke", semset.Op{Counter: "a", Zero: true, Revoke: true}, semset.ErrBadOperation},
		{"min int64 delta", semset.Op{Counter: "a", Delta: math.MinInt64}, semset.ErrBadOperation},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := s.Submit(sess, semset.Request{Ops: []semset.Op{tc.op}})
			wantErrorIs(t, err, tc.good, tc.name)
			err = s.Submit(sess, semset.Request{Ops: []semset.Op{tc.op}, Wait: true})
			wantErrorIs(t, err, tc.good, tc.name+" (wait)")
			if s.Pending() != 0 {
				t.Fatalf("%s queued a malformed request", tc.name)
			}
		})
	}
}

func TestSessionLifecycleErrors(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, nil)
	other := newService(t, map[string]int64{"a": 2}, nil)
	foreign := open(t, other, "foreign")
	sess := open(t, s, "local")

	if err := s.Submit(nil, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}}); !errors.Is(err, semset.ErrUnknownSession) {
		t.Fatalf("nil session submit = %v", err)
	}
	if err := s.Submit(foreign, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}}); !errors.Is(err, semset.ErrUnknownSession) {
		t.Fatalf("foreign session submit = %v", err)
	}
	if err := s.CloseSession(foreign); !errors.Is(err, semset.ErrUnknownSession) {
		t.Fatalf("foreign CloseSession = %v", err)
	}
	if err := s.CloseSession(nil); !errors.Is(err, semset.ErrUnknownSession) {
		t.Fatalf("nil CloseSession = %v", err)
	}

	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("CloseSession: %v", err)
	}
	err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}})
	if !errors.Is(err, semset.ErrUnknownSession) && !errors.Is(err, semset.ErrSessionClosed) {
		t.Fatalf("submit on closed session = %v, want session-closed error", err)
	}
}
