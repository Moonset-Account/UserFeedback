package mailbox_test

import (
	"sort"
	"testing"

	"mailbox"
)

// TestBlackBoxReceives verifies the documented behaviour through the exported
// API only, without internal helpers.
func TestBlackBoxReceives(t *testing.T) {
	box := mailbox.New()
	box.AppendAll("cmd:ping", "log:info", "cmd:stop")

	// Selective receive: enqueue order beats pattern declaration order.
	got, reason, ok := box.Receive(
		mailbox.Prefix("stop", "cmd:stop"),
		mailbox.Prefix("ping", "cmd:ping"),
	)
	if !ok || got.Body != "cmd:ping" || reason != "ping" {
		t.Fatalf("got = %v reason = %q ok = %v", got, reason, ok)
	}
	rest := box.Snapshot()
	if len(rest) != 2 || rest[0].Body != "log:info" || rest[1].Body != "cmd:stop" {
		t.Fatalf("rest = %v", rest)
	}

	// A pausable scan with a bounded step.
	scan := box.BeginScan(mailbox.Prefix("cmd", "cmd:"))
	var reasons []string
	var bodies []string
	for i := 0; i < 3 && scan.Status() == mailbox.ScanActive; i++ {
		info, err := scan.Step(1)
		if err != nil {
			t.Fatal(err)
		}
		reasons = append(reasons, string(info.Reason))
		for _, m := range info.Remaining {
			bodies = append(bodies, m.Body)
		}
	}
	if len(reasons) != 2 || reasons[0] != string(mailbox.StepBudgetExhausted) || reasons[1] != string(mailbox.StepMatched) {
		t.Fatalf("reasons = %v", reasons)
	}
	if scan.Status() != mailbox.ScanTaken {
		t.Fatalf("status = %v", scan.Status())
	}
	remaining := box.Snapshot()
	if len(remaining) != 1 || remaining[0].Body != "log:info" {
		t.Fatalf("remaining = %v", remaining)
	}
}

// TestBlackBoxWaiterOrder checks that a later waiter never sees a message an
// earlier waiter already took.
func TestBlackBoxWaiterOrder(t *testing.T) {
	box := mailbox.New()
	w1 := box.NewWaiter(mailbox.Contains("shared", "x"))
	w2 := box.NewWaiter(mailbox.Contains("shared", "x"))
	box.Append("x")
	deliveries := box.Deliver()
	if len(deliveries) != 1 || deliveries[0].WaiterID != w1.ID() {
		t.Fatalf("deliveries = %+v", deliveries)
	}
	if got := deliveries[0].RemainingAfter; len(got) != 0 {
		t.Fatalf("remaining after = %v", got)
	}
	if w2.Status() != mailbox.WaiterPending {
		t.Fatalf("w2 status = %v", w2.Status())
	}
	box.Append("x")
	deliveries = box.Deliver()
	if len(deliveries) != 1 || deliveries[0].WaiterID != w2.ID() {
		t.Fatalf("deliveries = %+v", deliveries)
	}
}

// TestBlackBoxSeqMonotonic checks sequence numbers through the public API.
func TestBlackBoxSeqMonotonic(t *testing.T) {
	box := mailbox.New()
	var all []uint64
	for i := 0; i < 5; i++ {
		all = append(all, box.Append("m").Seq)
	}
	if !sort.SliceIsSorted(all, func(i, j int) bool { return all[i] < all[j] }) {
		t.Fatalf("seqs = %v", all)
	}
	if all[0] != 1 || all[len(all)-1] != 5 {
		t.Fatalf("seq range = %v", all)
	}
	box.Receive(mailbox.Contains("m", "m"))
	for _, m := range box.Snapshot() {
		if m.Seq < 2 {
			t.Fatalf("unexpected seq after removal: %v", m)
		}
	}
}
