package mailbox

import (
	"errors"
	"testing"
)

func TestStepIsLazy(t *testing.T) {
	m := New()
	m.AppendAll("a", "b")
	s := m.BeginScan(Exact("a", "a"))
	if s.Status() != ScanActive {
		t.Fatalf("status = %v", s.Status())
	}
	if s.Cursor() != 1 {
		t.Fatalf("cursor = %d, want 1", s.Cursor())
	}
	assertBodies(t, m.Snapshot(), "a", "b")
}

func TestStepZeroExaminesNothing(t *testing.T) {
	m := New()
	m.AppendAll("a", "b")
	s := m.BeginScan(Exact("a", "a"))
	info, err := s.Step(0)
	if err != nil {
		t.Fatal(err)
	}
	if info.Examined != 0 {
		t.Fatalf("examined = %d, want 0", info.Examined)
	}
	if info.Reason != StepBudgetExhausted {
		t.Fatalf("reason = %q, want budget-exhausted", info.Reason)
	}
	if s.Cursor() != 1 {
		t.Fatalf("cursor moved: %d", s.Cursor())
	}
	assertBodies(t, info.Remaining, "a", "b")
}

func TestStepBudgetPausesMidQueue(t *testing.T) {
	m := New()
	m.AppendAll("skip-1", "skip-2", "take", "tail")
	s := m.BeginScan(Exact("take", "take"))

	info, err := s.Step(2)
	if err != nil {
		t.Fatal(err)
	}
	if info.Examined != 2 || info.Taken {
		t.Fatalf("info = %+v", info)
	}
	if info.Reason != StepBudgetExhausted {
		t.Fatalf("reason = %q", info.Reason)
	}
	if info.Cursor != 3 {
		t.Fatalf("cursor = %d, want 3", info.Cursor)
	}
	if info.TotalExamined != 2 {
		t.Fatalf("total = %d", info.TotalExamined)
	}
	// Nothing is removed while the scan merely pauses.
	assertBodies(t, info.Remaining, "skip-1", "skip-2", "take", "tail")

	info, err = s.Step(1)
	if err != nil {
		t.Fatal(err)
	}
	if !info.Taken || info.Reason != StepMatched {
		t.Fatalf("info = %+v", info)
	}
	if info.Message.Body != "take" || info.Pattern != "take" {
		t.Fatalf("message = %v pattern = %q", info.Message, info.Pattern)
	}
	if info.Examined != 1 || info.TotalExamined != 3 {
		t.Fatalf("examined = %d total = %d", info.Examined, info.TotalExamined)
	}
	assertBodies(t, info.Remaining, "skip-1", "skip-2", "tail")
}

func TestStepQueueExhaustedThenAppendContinues(t *testing.T) {
	m := New()
	m.AppendAll("a", "b")
	s := m.BeginScan(Exact("late", "late"))

	info, err := s.Step(10)
	if err != nil {
		t.Fatal(err)
	}
	if info.Examined != 2 || info.Reason != StepQueueExhausted || info.Taken {
		t.Fatalf("info = %+v", info)
	}
	if info.Cursor != 3 {
		t.Fatalf("cursor = %d, want 3", info.Cursor)
	}

	// Appending after the scan drained must not be silently missed.
	m.Append("late")
	info, err = s.Step(1)
	if err != nil {
		t.Fatal(err)
	}
	if !info.Taken || info.Message.Body != "late" {
		t.Fatalf("info = %+v", info)
	}
	if info.Examined != 1 {
		t.Fatalf("examined = %d, want 1", info.Examined)
	}
	assertBodies(t, info.Remaining, "a", "b")
}

func TestStepAppendWhilePausedIsExaminedAtTail(t *testing.T) {
	m := New()
	m.AppendAll("skip-1", "skip-2")
	s := m.BeginScan(Exact("late", "late"))

	info, err := s.Step(1)
	if err != nil {
		t.Fatal(err)
	}
	if info.Examined != 1 || info.Reason != StepBudgetExhausted || info.Cursor != 2 {
		t.Fatalf("info = %+v", info)
	}
	// Appending while paused puts the new message at the tail. It must not be
	// inserted before the cursor, and it must not disturb the skipped message.
	m.Append("late")
	info, err = s.Step(-1)
	if err != nil {
		t.Fatal(err)
	}
	if !info.Taken || info.Message.Body != "late" {
		t.Fatalf("info = %+v", info)
	}
	if info.Examined != 2 {
		t.Fatalf("examined = %d, want 2 (skip-2 then late)", info.Examined)
	}
	assertBodies(t, info.Remaining, "skip-1", "skip-2")
}

func TestStepDoesNotReexamineSkippedEarlierMessage(t *testing.T) {
	m := New()
	m.AppendAll("skip", "take")
	// Only look for "take", so the first examination leaves "skip" behind.
	s := m.BeginScan(Exact("take", "take"))
	info, err := s.Step(1)
	if err != nil {
		t.Fatal(err)
	}
	if info.Taken || info.Examined != 1 {
		t.Fatalf("info = %+v", info)
	}
	info, err = s.Step(1)
	if err != nil {
		t.Fatal(err)
	}
	if !info.Taken || info.Message.Body != "take" || info.Examined != 1 {
		t.Fatalf("info = %+v", info)
	}
	assertBodies(t, info.Remaining, "skip")
}

func TestStepExactBudgetAtTailReportsExhaustion(t *testing.T) {
	m := New()
	m.AppendAll("a", "b")
	s := m.BeginScan(Exact("zzz", "zzz"))
	info, err := s.Step(2)
	if err != nil {
		t.Fatal(err)
	}
	if info.Examined != 2 || info.Reason != StepQueueExhausted || info.Taken {
		t.Fatalf("info = %+v", info)
	}
	// The scan remains active and picks up a later append.
	m.Append("zzz")
	if info, err = s.Step(1); err != nil || !info.Taken || info.Message.Body != "zzz" {
		t.Fatalf("info = %+v err = %v", info, err)
	}
}

func TestStepTakesFirstMatchInEnqueueOrder(t *testing.T) {
	m := New()
	m.AppendAll("m-1", "m-2", "m-3")
	s := m.BeginScan(Contains("any-m", "m-"))
	info, err := s.Step(-1)
	if err != nil {
		t.Fatal(err)
	}
	if !info.Taken || info.Message.Body != "m-1" {
		t.Fatalf("info = %+v", info)
	}
	assertBodies(t, info.Remaining, "m-2", "m-3")
}

func TestStepAfterMatchErrors(t *testing.T) {
	m := New()
	m.Append("a")
	s := m.BeginScan(Exact("a", "a"))
	if _, err := s.Step(-1); err != nil {
		t.Fatal(err)
	}
	info, err := s.Step(1)
	if !errors.Is(err, ErrScanClosed) {
		t.Fatalf("err = %v", err)
	}
	if info.Reason != StepClosed || info.Examined != 0 {
		t.Fatalf("info = %+v", info)
	}
	assertBodies(t, info.Remaining)
	assertBodies(t, m.Snapshot())
	if err := s.SetPatterns(Exact("x", "a")); !errors.Is(err, ErrScanClosed) {
		t.Fatalf("SetPatterns err = %v", err)
	}
	if err := s.Cancel(); !errors.Is(err, ErrScanClosed) {
		t.Fatalf("Cancel err = %v", err)
	}
}

func TestCancelScanLeavesMailboxIntact(t *testing.T) {
	m := New()
	m.AppendAll("a", "b")
	// This scan examines "a" but cannot match it, so it stays active.
	s := m.BeginScan(Exact("b", "b"))
	if _, err := s.Step(1); err != nil {
		t.Fatal(err)
	}
	if err := s.Cancel(); err != nil {
		t.Fatal(err)
	}
	if s.Status() != ScanCanceled {
		t.Fatalf("status = %v", s.Status())
	}
	assertBodies(t, m.Snapshot(), "a", "b")
	info, err := s.Step(1)
	if !errors.Is(err, ErrScanCanceled) || info.Reason != StepClosed || info.Examined != 0 {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	if err := s.Cancel(); !errors.Is(err, ErrScanCanceled) {
		t.Fatalf("second cancel err = %v", err)
	}
	if err := s.SetPatterns(Exact("a", "a")); !errors.Is(err, ErrScanCanceled) {
		t.Fatalf("SetPatterns err = %v", err)
	}
}

func TestSetPatternsRewindsSkippedMessages(t *testing.T) {
	m := New()
	m.AppendAll("skip", "take")
	s := m.BeginScan(Exact("take", "take"))

	info, err := s.Step(1)
	if err != nil {
		t.Fatal(err)
	}
	if info.Reason != StepBudgetExhausted || info.Cursor != 2 {
		t.Fatalf("info = %+v", info)
	}
	// "skip" has been passed over; a plain continuation cannot take it.
	if info, err = s.Step(1); err != nil || !info.Taken || info.Message.Body != "take" {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	assertBodies(t, m.Snapshot(), "skip")

	// Reconfiguring a fresh scan rewinds so that "skip" is eligible again.
	m.Append("take-2")
	s2 := m.BeginScan(Exact("never", "never"))
	if info, err = s2.Step(3); err != nil || info.Examined != 2 || info.Reason != StepQueueExhausted {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	if err := s2.SetPatterns(Exact("skip", "skip")); err != nil {
		t.Fatal(err)
	}
	if s2.Cursor() != 1 {
		t.Fatalf("cursor = %d, want rewound to 1", s2.Cursor())
	}
	info, err = s2.Step(1)
	if err != nil || !info.Taken || info.Message.Body != "skip" {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	assertBodies(t, info.Remaining, "take-2")
}

func TestSetPatternsOnEmptyMailboxRewindsToNextSeq(t *testing.T) {
	m := New()
	s := m.BeginScan()
	if err := s.SetPatterns(Exact("a", "a")); err != nil {
		t.Fatal(err)
	}
	m.Append("a")
	info, err := s.Step(1)
	if err != nil || !info.Taken || info.Message.Body != "a" {
		t.Fatalf("info = %+v err = %v", info, err)
	}
}

func TestSetPatternsPriorityOrderIsUsed(t *testing.T) {
	m := New()
	m.Append("both")
	s := m.BeginScan(Exact("first", "both"), Exact("second", "b*"))
	if err := s.SetPatterns(Prefix("second", "bo"), Exact("first", "both")); err != nil {
		t.Fatal(err)
	}
	info, err := s.Step(1)
	if err != nil || !info.Taken || info.Pattern != "second" {
		t.Fatalf("info = %+v err = %v", info, err)
	}
}

func TestStepSkipsSequenceNumbersOfRemovedMessages(t *testing.T) {
	m := New()
	m.AppendAll("a", "b", "c")
	m.Receive(Exact("b", "b"))

	s := m.BeginScan(Exact("c", "c"))
	info, err := s.Step(2)
	if err != nil {
		t.Fatal(err)
	}
	if !info.Taken || info.Message.Body != "c" {
		t.Fatalf("info = %+v", info)
	}
	// "a" was examined and skipped; the removed "b" is never counted.
	if info.Examined != 2 || info.TotalExamined != 2 {
		t.Fatalf("examined = %d total = %d", info.Examined, info.TotalExamined)
	}
	assertBodies(t, info.Remaining, "a")
}
