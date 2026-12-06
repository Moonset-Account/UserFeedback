package mailbox

import (
	"reflect"
	"testing"
)

func bodies(ms []Message) []string {
	if len(ms) == 0 {
		return nil
	}
	out := make([]string, len(ms))
	for i, m := range ms {
		out[i] = m.Body
	}
	return out
}

func assertBodies(t *testing.T, got []Message, want ...string) {
	t.Helper()
	if len(want) == 0 {
		want = nil
	}
	if g := bodies(got); !reflect.DeepEqual(g, want) {
		t.Fatalf("bodies = %v, want %v", g, want)
	}
}

func assertSeqs(t *testing.T, got []Message, want ...uint64) {
	t.Helper()
	out := make([]uint64, len(got))
	for i, m := range got {
		out[i] = m.Seq
	}
	if len(want) == 0 {
		want = nil
	}
	if !reflect.DeepEqual(out, want) {
		t.Fatalf("seqs = %v, want %v", out, want)
	}
}

func TestAppendAssignsStrictlyIncreasingSeq(t *testing.T) {
	m := New()
	msgs := m.AppendAll("a", "b", "c")
	assertSeqs(t, msgs, 1, 2, 3)
	if got := m.Append("d").Seq; got != 4 {
		t.Fatalf("seq = %d, want 4", got)
	}
	assertBodies(t, m.Snapshot(), "a", "b", "c", "d")
}

func TestSnapshotIsDefensiveCopy(t *testing.T) {
	m := New()
	m.AppendAll("a", "b")
	got := m.Snapshot()
	got[0].Body = "mutated"
	if s := m.Snapshot(); s[0].Body != "a" {
		t.Fatalf("snapshot aliased mailbox: %+v", s)
	}
}

func TestReceiveUsesEnqueueOrderNotPatternOrder(t *testing.T) {
	m := New()
	m.AppendAll("alpha", "beta", "gamma")

	msg, pat, ok := m.Receive(Exact("beta", "beta"), Exact("alpha", "alpha"))
	if !ok {
		t.Fatal("expected a match")
	}
	if msg.Body != "alpha" {
		t.Fatalf("body = %q, want alpha (enqueue order wins)", msg.Body)
	}
	if pat != "alpha" {
		t.Fatalf("pattern = %q, want alpha", pat)
	}
	assertBodies(t, m.Snapshot(), "beta", "gamma")
}

func TestReceivePrefersEarliestDeclaredPatternOnSameMessage(t *testing.T) {
	m := New()
	m.AppendAll("target")

	_, pat, ok := m.Receive(
		Prefix("by-suffix", "-get"),
		Contains("by-contains", "arg"),
		Exact("by-exact", "target"),
	)
	if !ok {
		t.Fatal("expected a match")
	}
	if pat != "by-contains" {
		t.Fatalf("pattern = %q, want by-contains (first declared match wins)", pat)
	}
	assertBodies(t, m.Snapshot())
}

func TestNonMatchingMessagesStayInPlace(t *testing.T) {
	m := New()
	m.AppendAll("skip-1", "take", "skip-2")
	msg, _, ok := m.Receive(Exact("take", "take"))
	if !ok || msg.Body != "take" {
		t.Fatalf("got %v ok=%v", msg, ok)
	}
	assertBodies(t, m.Snapshot(), "skip-1", "skip-2")
	assertSeqs(t, m.Snapshot(), 1, 3)
}

func TestReceiveWithoutMatchLeavesMailboxUnchanged(t *testing.T) {
	m := New()
	m.AppendAll("a", "b")
	if _, _, ok := m.Receive(Exact("nope", "zzz")); ok {
		t.Fatal("unexpected match")
	}
	assertBodies(t, m.Snapshot(), "a", "b")
}

func TestReceiveNilPredicateNeverMatches(t *testing.T) {
	m := New()
	m.Append("a")
	if _, _, ok := m.Receive(Predicate("nil", nil)); ok {
		t.Fatal("nil predicate must not match")
	}
}

func TestEmptyPatternListNeverMatches(t *testing.T) {
	m := New()
	m.Append("a")
	if _, _, ok := m.Receive(); ok {
		t.Fatal("empty pattern list must not match")
	}
	assertBodies(t, m.Snapshot(), "a")
}

func TestLenAndSnapshotAfterReceive(t *testing.T) {
	m := New()
	msgs := m.AppendAll("x", "y")
	if m.Len() != 2 {
		t.Fatalf("len = %d", m.Len())
	}
	m.Receive(Exact("x", "x"))
	if m.Len() != 1 {
		t.Fatalf("len = %d", m.Len())
	}
	if s := m.Snapshot(); s[0].Seq != msgs[1].Seq {
		t.Fatalf("unexpected survivor: %+v", s)
	}
}
