package mailbox

import (
	"errors"
	"testing"
)

func TestWaiterRegistrationOrderIsServedInOnePass(t *testing.T) {
	m := New()
	w1 := m.NewWaiter(Contains("any", ""))
	w2 := m.NewWaiter(Contains("any", ""))
	w3 := m.NewWaiter(Contains("any", ""))
	if w1.ID() != 1 || w2.ID() != 2 || w3.ID() != 3 {
		t.Fatalf("ids = %d %d %d", w1.ID(), w2.ID(), w3.ID())
	}

	m.AppendAll("m1", "m2", "m3")
	ds := m.Deliver()
	if len(ds) != 3 {
		t.Fatalf("deliveries = %d, want 3", len(ds))
	}
	if ds[0].WaiterID != 1 || ds[1].WaiterID != 2 || ds[2].WaiterID != 3 {
		t.Fatalf("delivery order = %d %d %d", ds[0].WaiterID, ds[1].WaiterID, ds[2].WaiterID)
	}
	if ds[0].Message.Body != "m1" || ds[1].Message.Body != "m2" || ds[2].Message.Body != "m3" {
		t.Fatalf("bodies = %q %q %q", ds[0].Message.Body, ds[1].Message.Body, ds[2].Message.Body)
	}
	// A later waiter must observe the mailbox after earlier removals.
	assertBodies(t, ds[0].RemainingAfter, "m2", "m3")
	assertBodies(t, ds[1].RemainingAfter, "m3")
	assertBodies(t, ds[2].RemainingAfter)
	if m.Len() != 0 {
		t.Fatalf("len = %d", m.Len())
	}
	if len(m.Waiters()) != 0 {
		t.Fatalf("pending waiters = %d", len(m.Waiters()))
	}
}

func TestWaiterLaterDoesNotSeeMessageTakenByEarlier(t *testing.T) {
	m := New()
	w1 := m.NewWaiter(Exact("only", "shared"))
	w2 := m.NewWaiter(Exact("only", "shared"))
	if _, _, ok := w1.Result(); ok {
		t.Fatal("unexpected result before delivery")
	}

	m.Append("shared")
	ds := m.Deliver()
	if len(ds) != 1 {
		t.Fatalf("deliveries = %d, want 1", len(ds))
	}
	if ds[0].WaiterID != 1 || ds[0].Message.Body != "shared" {
		t.Fatalf("delivery = %+v", ds[0])
	}
	if w2.Status() != WaiterPending {
		t.Fatalf("w2 status = %v, want pending", w2.Status())
	}
	if _, _, ok := w2.Result(); ok {
		t.Fatal("w2 must not see removed message")
	}
	if m.Len() != 0 {
		t.Fatalf("len = %d", m.Len())
	}
	if got := m.Waiters(); len(got) != 1 || got[0] != w2 {
		t.Fatalf("pending = %v", got)
	}
}

func TestWaiterOrderUsesRegistrationNotSatisfiability(t *testing.T) {
	m := New()
	// The earlier waiter wants a message appended last; the later waiter wants
	// the message appended first. Registration order still wins.
	early := m.NewWaiter(Exact("last", "late"))
	late := m.NewWaiter(Exact("first", "early"))
	m.AppendAll("early", "late")
	ds := m.Deliver()
	if len(ds) != 2 {
		t.Fatalf("deliveries = %+v", ds)
	}
	if ds[0].WaiterID != early.ID() || ds[0].Message.Body != "late" {
		t.Fatalf("first delivery = %+v", ds[0])
	}
	if ds[1].WaiterID != late.ID() || ds[1].Message.Body != "early" {
		t.Fatalf("second delivery = %+v", ds[1])
	}
	assertBodies(t, ds[0].RemainingAfter, "early")
	assertBodies(t, ds[1].RemainingAfter)
}

func TestWaiterStaysPendingAndKeepsPosition(t *testing.T) {
	m := New()
	w1 := m.NewWaiter(Exact("a", "a"))
	w2 := m.NewWaiter(Exact("b", "b"))
	m.Append("b")

	ds := m.Deliver()
	if len(ds) != 1 || ds[0].WaiterID != w2.ID() || ds[0].Message.Body != "b" {
		t.Fatalf("deliveries = %+v", ds)
	}
	if w1.Status() != WaiterPending {
		t.Fatalf("w1 status = %v", w1.Status())
	}
	if got := m.Waiters(); len(got) != 1 || got[0] != w1 {
		t.Fatalf("pending = %v", got)
	}

	m.Append("a")
	ds = m.Deliver()
	if len(ds) != 1 || ds[0].WaiterID != 1 || ds[0].Message.Body != "a" {
		t.Fatalf("deliveries = %+v", ds)
	}
	if msg, pat, ok := w1.Result(); !ok || msg.Body != "a" || pat != "a" {
		t.Fatalf("result = %v %q %v", msg, pat, ok)
	}
}

func TestWaiterPatternPriorityAndEnqueueOrder(t *testing.T) {
	m := New()
	w := m.NewWaiter(
		Prefix("declared-first", "needle-"),
		Contains("declared-second", "needle"),
	)
	m.AppendAll("no", "needle-x")
	ds := m.Deliver()
	if len(ds) != 1 {
		t.Fatalf("deliveries = %+v", ds)
	}
	if ds[0].WaiterID != w.ID() {
		t.Fatalf("waiter = %d", ds[0].WaiterID)
	}
	if ds[0].Pattern != "declared-first" {
		t.Fatalf("pattern = %q", ds[0].Pattern)
	}
	assertBodies(t, ds[0].RemainingAfter, "no")
}

func TestWaiterSetPatternsWhilePending(t *testing.T) {
	m := New()
	w := m.NewWaiter(Exact("never", "never"))
	m.AppendAll("keep", "switch")

	if ds := m.Deliver(); len(ds) != 0 {
		t.Fatalf("deliveries = %+v", ds)
	}
	if w.Status() != WaiterPending {
		t.Fatalf("status = %v", w.Status())
	}
	// "keep" was skipped under the old patterns; after the replacement the
	// waiter rescans from the head of the mailbox and takes it.
	if err := w.SetPatterns(Exact("keep", "keep")); err != nil {
		t.Fatal(err)
	}
	ds := m.Deliver()
	if len(ds) != 1 || ds[0].WaiterID != w.ID() || ds[0].Message.Body != "keep" {
		t.Fatalf("deliveries = %+v", ds)
	}
	if ds[0].Examined != 1 {
		t.Fatalf("examined = %d, want 1", ds[0].Examined)
	}
	assertBodies(t, ds[0].RemainingAfter, "switch")
}

func TestWaiterCancelRemovesFromRegistrationOrder(t *testing.T) {
	m := New()
	w1 := m.NewWaiter(Exact("a", "x"))
	w2 := m.NewWaiter(Exact("b", "x"))
	if err := w1.Cancel(); err != nil {
		t.Fatal(err)
	}
	if w1.Status() != WaiterCanceled {
		t.Fatalf("status = %v", w1.Status())
	}
	if got := m.Waiters(); len(got) != 1 || got[0] != w2 {
		t.Fatalf("pending = %v", got)
	}
	m.Append("x")
	ds := m.Deliver()
	if len(ds) != 1 || ds[0].WaiterID != w2.ID() {
		t.Fatalf("deliveries = %+v", ds)
	}
	if err := w1.Cancel(); !errors.Is(err, ErrWaiterClosed) {
		t.Fatalf("cancel err = %v", err)
	}
	if err := w1.SetPatterns(Exact("a", "x")); !errors.Is(err, ErrWaiterClosed) {
		t.Fatalf("set err = %v", err)
	}
	if msg, _, ok := w1.Result(); ok || msg.Body != "" {
		t.Fatalf("canceled waiter reported %v", msg)
	}
	if err := w2.Cancel(); !errors.Is(err, ErrWaiterClosed) {
		t.Fatalf("served waiter cancel err = %v", err)
	}
}

func TestAppendAndDeliverHasNoLostWakeup(t *testing.T) {
	m := New()
	w := m.NewWaiter(Exact("go", "go"))
	_, ds := m.AppendAndDeliver("go")
	if len(ds) != 1 || ds[0].WaiterID != w.ID() || ds[0].Message.Body != "go" {
		t.Fatalf("deliveries = %+v", ds)
	}
	if msg, _, ok := w.Result(); !ok || msg.Body != "go" {
		t.Fatalf("result = %v %v", msg, ok)
	}
}

func TestDeliverWithoutWaitersTouchesNothing(t *testing.T) {
	m := New()
	m.AppendAll("x", "y")
	if ds := m.Deliver(); len(ds) != 0 {
		t.Fatalf("deliveries = %+v", ds)
	}
	assertBodies(t, m.Snapshot(), "x", "y")
}

func TestDeliverReportIncludesRemainingAfterEachRemoval(t *testing.T) {
	m := New()
	m.AppendAll("a", "b", "c")
	w1 := m.NewWaiter(Exact("b", "b"))
	w2 := m.NewWaiter(Exact("a", "a"))
	ds := m.Deliver()
	if len(ds) != 2 {
		t.Fatalf("deliveries = %+v", ds)
	}
	if ds[0].WaiterID != w1.ID() {
		t.Fatalf("first = %+v", ds[0])
	}
	// w1 scans past "a" (examined 2) and removes "b".
	if ds[0].Examined != 2 {
		t.Fatalf("examined = %d", ds[0].Examined)
	}
	if ds[1].WaiterID != w2.ID() {
		t.Fatalf("second = %+v", ds[1])
	}
	assertBodies(t, ds[0].RemainingAfter, "a", "c")
	assertBodies(t, ds[1].RemainingAfter, "c")
	if ds[1].Examined != 1 {
		t.Fatalf("examined = %d", ds[1].Examined)
	}
}
