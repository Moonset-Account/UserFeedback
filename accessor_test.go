package mailbox

import (
	"strings"
	"testing"
)

func TestAccessorsAndFormatting(t *testing.T) {
	m := New()
	msg := m.Append("hello")
	if got := msg.String(); !strings.Contains(got, "#1") || !strings.Contains(got, `"hello"`) {
		t.Fatalf("Message.String = %q", got)
	}

	s := m.BeginScan(Exact("x", "hello"), Prefix("y", "he"))
	if got := s.Patterns(); len(got) != 2 || got[0].Name != "x" || got[1].Name != "y" {
		t.Fatalf("scan patterns = %+v", got)
	}
	info, err := s.Step(-1)
	if err != nil || !info.Taken {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	if s.Status() != ScanTaken || s.Examined() != 1 {
		t.Fatalf("status = %v examined = %d", s.Status(), s.Examined())
	}

	w := m.NewWaiter(Exact("z", "later"))
	if got := w.Patterns(); len(got) != 1 || got[0].Name != "z" {
		t.Fatalf("waiter patterns = %+v", got)
	}
	m.Append("later")
	ds := m.Deliver()
	if len(ds) != 1 {
		t.Fatalf("deliveries = %+v", ds)
	}
	if got := ds[0].String(); !strings.Contains(got, "waiter 1") || !strings.Contains(got, "later") {
		t.Fatalf("Delivery.String = %q", got)
	}
	if ds[0].Reason != StepMatched {
		t.Fatalf("reason = %q", ds[0].Reason)
	}
}

func TestAppendAllWithNoBodies(t *testing.T) {
	m := New()
	if got := m.AppendAll(); len(got) != 0 {
		t.Fatalf("messages = %v", got)
	}
	if m.Len() != 0 {
		t.Fatalf("len = %d", m.Len())
	}
}

func TestContainsEmptyStringMatchesEverything(t *testing.T) {
	m := New()
	m.AppendAll("anything", "else")
	if _, pat, ok := m.Receive(Contains("all", "")); !ok || pat != "all" {
		t.Fatalf("pattern = %q ok = %v", pat, ok)
	}
}

func TestScanRewindAfterEverythingTaken(t *testing.T) {
	m := New()
	m.Append("only")
	s := m.BeginScan(Exact("only", "only"))
	if _, err := s.Step(-1); err != nil {
		t.Fatal(err)
	}
	// A fresh scan on an empty mailbox rewinds to nextSeq+1 and immediately
	// reports exhaustion without examining anything.
	s2 := m.BeginScan(Contains("any", ""))
	info, err := s2.Step(5)
	if err != nil || info.Examined != 0 || info.Reason != StepQueueExhausted {
		t.Fatalf("info = %+v err = %v", info, err)
	}
}
