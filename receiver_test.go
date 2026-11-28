package msgrecv

import (
	"fmt"
	"math/rand"
	"reflect"
	"sync"
	"testing"
)

// --- helpers ---------------------------------------------------------------

// recorder is a tiny in-memory event source + sink: tests feed synthetic
// events in an explicit order and collect every delivery the receiver emits.
type recorder struct {
	t      *testing.T
	r      *Receiver
	del    []Delivery
	acks   []Ack
	evict  []Key
	reason map[string]int
}

func newRecorder(t *testing.T, lim Limits) *recorder {
	t.Helper()
	return &recorder{t: t, r: NewReceiver(lim), reason: map[string]int{}}
}

func (rec *recorder) send(ev Event) Outcome {
	rec.t.Helper()
	out := rec.r.Handle(ev)
	if out.Delivery != nil {
		rec.del = append(rec.del, *out.Delivery)
	}
	if out.Ack != nil {
		rec.acks = append(rec.acks, *out.Ack)
	}
	rec.evict = append(rec.evict, out.Evicted...)
	rec.reason[out.Reason]++
	return out
}

func (rec *recorder) total(k Key, n uint64) Outcome {
	rec.t.Helper()
	return rec.send(Event{Kind: EventTotal, Key: k, Total: n})
}

func (rec *recorder) frag(k Key, off int, b string) Outcome {
	rec.t.Helper()
	return rec.send(Event{Kind: EventFragment, Key: k, Offset: off, Data: []byte(b)})
}

func (rec *recorder) confirm(k Key, off, length int, seq uint64) Outcome {
	rec.t.Helper()
	return rec.send(Event{Kind: EventConfirm, Key: k, Offset: off, Length: length, Seq: seq})
}

func (rec *recorder) mustDeliver(t *testing.T, want string) {
	t.Helper()
	if len(rec.del) == 0 {
		t.Fatalf("expected a delivery %q, got none", want)
	}
	got := rec.del[len(rec.del)-1]
	if string(got.Data) != want {
		t.Fatalf("delivered %q, want %q", got.Data, want)
	}
}

func (rec *recorder) deliverCount() int { return len(rec.del) }

func wantKind(t *testing.T, out Outcome, want OutcomeKind, why string) {
	t.Helper()
	if out.Kind != want {
		t.Fatalf("%s: outcome=%v (%s), want %v", why, out.Kind, out.Reason, want)
	}
}

func wantReason(t *testing.T, out Outcome, want string) {
	t.Helper()
	if out.Reason != want {
		t.Fatalf("reason=%q, want %q (kind=%v)", out.Reason, want, out.Kind)
	}
}

// --- normal path -----------------------------------------------------------

func TestHappyPathThreeFragmentsAnyOrder(t *testing.T) {
	// "hello world" = 11 bytes, declared total first. Three fragments arrive
	// out of order; the last one overlaps identically at its left edge.
	k := Key{Gen: 1, ID: 7}
	rec := newRecorder(t, Limits{})
	rec.total(k, 11)
	if out := rec.frag(k, 6, "world"); out.Kind != OutcomeBuffered {
		t.Fatalf("frag: %v %s", out.Kind, out.Reason)
	}
	if out := rec.frag(k, 0, "hello"); out.Kind != OutcomeBuffered {
		t.Fatalf("frag: %v %s", out.Kind, out.Reason)
	}
	out := rec.frag(k, 5, " world") // overlaps 'o' at 5 identically
	wantKind(t, out, OutcomeDelivered, "final overlapping fragment")
	if out.Ack == nil {
		t.Fatal("delivering fragment must be acknowledged")
	}
	rec.mustDeliver(t, "hello world")
	if rec.deliverCount() != 1 {
		t.Fatalf("deliveries=%d", rec.deliverCount())
	}
}

func TestReassemblyOutOfOrderWithTotalFirst(t *testing.T) {
	k := Key{Gen: 1, ID: 1}
	rec := newRecorder(t, Limits{})
	rec.total(k, 10)
	rec.frag(k, 8, "89")
	if rec.deliverCount() != 0 {
		t.Fatal("must not deliver before full range")
	}
	rec.frag(k, 4, "4567")
	rec.frag(k, 0, "0123")
	rec.mustDeliver(t, "0123456789")
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("buffered bytes after delivery = %d, want 0", got)
	}
}

func TestExactByteCountRequired(t *testing.T) {
	// Total says 10 but the contiguous run is only 9: no delivery even though
	// fragments are adjacent and gap-free.
	k := Key{Gen: 1, ID: 2}
	rec := newRecorder(t, Limits{})
	rec.total(k, 10)
	rec.frag(k, 0, "12345")
	rec.frag(k, 5, "6789")
	if rec.deliverCount() != 0 {
		t.Fatal("delivered short message")
	}
	if info := rec.r.Inspect(k); info.State != StateInFlight || info.ReceivedBytes != 9 {
		t.Fatalf("inspect=%+v, want in-flight with 9 bytes", info)
	}
	rec.frag(k, 9, "0")
	rec.mustDeliver(t, "1234567890")
}

func TestTotalArrivesLastAndCompletes(t *testing.T) {
	k := Key{Gen: 2, ID: 9}
	rec := newRecorder(t, Limits{})
	rec.frag(k, 3, "def")
	rec.frag(k, 0, "abc")
	out := rec.total(k, 6)
	wantKind(t, out, OutcomeDelivered, "total last")
	rec.mustDeliver(t, "abcdef")
}

// --- zero length -----------------------------------------------------------

func TestZeroLengthMessageDeliveredOnTotal(t *testing.T) {
	k := Key{Gen: 1, ID: 0}
	rec := newRecorder(t, Limits{})
	out := rec.total(k, 0)
	wantKind(t, out, OutcomeDelivered, "zero total")
	rec.mustDeliver(t, "")
	if rec.deliverCount() != 1 {
		t.Fatalf("deliveries=%d", rec.deliverCount())
	}
	if info := rec.r.Inspect(k); info.State != StateDelivered {
		t.Fatalf("state=%v", info.State)
	}
}

func TestZeroLengthMessageViaEmptyFragmentAfterZeroTotal(t *testing.T) {
	k := Key{Gen: 1, ID: 3}
	rec := newRecorder(t, Limits{})
	rec.total(k, 0) // delivered already
	out := rec.frag(k, 0, "")
	wantKind(t, out, OutcomeIgnored, "fragment after zero-length delivery")
	wantReason(t, out, ReasonAlreadyDelivered)
	if rec.deliverCount() != 1 {
		t.Fatalf("zero-length message delivered %d times", rec.deliverCount())
	}
}

func TestEmptyFragmentIsIgnored(t *testing.T) {
	k := Key{Gen: 1, ID: 4}
	rec := newRecorder(t, Limits{})
	out := rec.frag(k, 0, "")
	wantKind(t, out, OutcomeIgnored, "empty fragment")
	wantReason(t, out, ReasonEmptyFragment)
	if info := rec.r.Inspect(k); info.State != StateNone {
		t.Fatalf("empty fragment created state %v", info.State)
	}
}

func TestZeroLengthThenNonEmptyFragmentConflicts(t *testing.T) {
	// A message declared zero length cannot grow.
	k := Key{Gen: 1, ID: 5}
	rec := newRecorder(t, Limits{})
	rec.total(k, 0)
	out := rec.frag(k, 0, "x")
	wantKind(t, out, OutcomeIgnored, "fragment after delivery")
	wantReason(t, out, ReasonAlreadyDelivered)
}

// --- half message / boundaries --------------------------------------------

func TestHalfMessageStaysInFlightAcrossEvents(t *testing.T) {
	k := Key{Gen: 1, ID: 11}
	rec := newRecorder(t, Limits{})
	rec.total(k, 20)
	rec.frag(k, 0, "0123456789")
	// Interleave unrelated traffic; it must not disturb the half message.
	other := Key{Gen: 1, ID: 12}
	rec.total(other, 3)
	rec.frag(other, 0, "xyz")
	rec.mustDeliver(t, "xyz")
	if info := rec.r.Inspect(k); info.State != StateInFlight || info.ReceivedBytes != 10 {
		t.Fatalf("half message disturbed: %+v", info)
	}
	rec.frag(k, 10, "abcdefghij")
	rec.mustDeliver(t, "0123456789abcdefghij")
}

func TestFragmentBeyondTotalQuarantines(t *testing.T) {
	k := Key{Gen: 1, ID: 13}
	rec := newRecorder(t, Limits{})
	rec.total(k, 5)
	out := rec.frag(k, 3, "def") // 3..6 exceeds 5
	wantKind(t, out, OutcomeQuarantined, "out of range")
	wantReason(t, out, ReasonFragmentOutOfRange)
	// Completion attempts are refused forever after.
	rec.frag(k, 0, "abcde")
	if rec.deliverCount() != 0 {
		t.Fatal("quarantined message delivered")
	}
}

func TestFragmentBeforeTotalOutOfRangeIsRejectedAtTotal(t *testing.T) {
	k := Key{Gen: 1, ID: 14}
	rec := newRecorder(t, Limits{})
	rec.frag(k, 0, "abcde")
	out := rec.total(k, 3)
	wantKind(t, out, OutcomeQuarantined, "total below existing data")
	wantReason(t, out, ReasonFragmentOutOfRange)
}

func TestNegativeOffsetRejected(t *testing.T) {
	k := Key{Gen: 1, ID: 15}
	rec := newRecorder(t, Limits{})
	out := rec.frag(k, -1, "abc")
	wantKind(t, out, OutcomeRejected, "negative offset")
	wantReason(t, out, ReasonInvalidOffset)
}

func TestTotalTooLargeQuarantines(t *testing.T) {
	k := Key{Gen: 1, ID: 16}
	rec := newRecorder(t, Limits{MaxMessageBytes: 4})
	out := rec.total(k, 5)
	wantKind(t, out, OutcomeQuarantined, "oversize total")
	wantReason(t, out, ReasonTotalTooLarge)
}

func TestOversizeTotalAfterFragmentQuarantines(t *testing.T) {
	// A fragment arrives before the total, then the total proves too large.
	// The buffered message must be quarantined and its buffer released.
	k := Key{Gen: 1, ID: 160}
	rec := newRecorder(t, Limits{MaxMessageBytes: 4})
	rec.frag(k, 0, "ab")
	out := rec.total(k, 5)
	wantKind(t, out, OutcomeQuarantined, "oversize total after fragment")
	wantReason(t, out, ReasonTotalTooLarge)
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("buffer=%d", got)
	}
}

func TestHugeOffsetRejected(t *testing.T) {
	rec := newRecorder(t, Limits{})
	out := rec.frag(Key{Gen: 1, ID: 161}, maxIntValue(), "x")
	wantKind(t, out, OutcomeRejected, "offset overflow")
	wantReason(t, out, ReasonFragmentOutOfRange)
}

func TestNegativeLimitsMeanUnlimited(t *testing.T) {
	rec := newRecorder(t, Limits{
		MaxMessageBytes:  -1,
		MaxBufferedBytes: -1,
		MaxInFlight:      -1,
		MaxHistory:       -1,
	})
	k := Key{Gen: 1, ID: 162}
	rec.total(k, 4)
	rec.frag(k, 0, "abcd")
	rec.mustDeliver(t, "abcd")
	if got := rec.r.Stats().DeliveredMessages; got != 1 {
		t.Fatalf("delivered=%d", got)
	}
}

func TestSmallHistoryDoesNotBreakDelivery(t *testing.T) {
	// With a tiny history the receiver forgets old keys routinely; delivery of
	// the current message must still work and gauges stay balanced.
	rec := newRecorder(t, Limits{MaxHistory: 1})
	for i := 0; i < 10; i++ {
		k := Key{Gen: 1, ID: MessageID(170 + i)}
		rec.total(k, 3)
		out := rec.frag(k, 0, "abc")
		wantKind(t, out, OutcomeDelivered, "delivery under tight history")
	}
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("buffer=%d", got)
	}
	if got := rec.r.Stats().DeliveredMessages; got != 10 {
		t.Fatalf("delivered=%d", got)
	}
}

func TestDuplicateTotalIsIgnored(t *testing.T) {
	k := Key{Gen: 1, ID: 17}
	rec := newRecorder(t, Limits{})
	rec.total(k, 6)
	out := rec.total(k, 6)
	wantKind(t, out, OutcomeIgnored, "identical total")
	wantReason(t, out, ReasonDuplicateTotal)
}

func TestUnknownEventKindIgnored(t *testing.T) {
	rec := newRecorder(t, Limits{})
	out := rec.send(Event{Kind: EventInvalid, Key: Key{Gen: 1, ID: 18}})
	wantKind(t, out, OutcomeIgnored, "invalid kind")
	wantReason(t, out, ReasonUnknownEvent)
}

func TestInvalidConfirmationRejected(t *testing.T) {
	k := Key{Gen: 1, ID: 19}
	rec := newRecorder(t, Limits{})
	out := rec.confirm(k, -1, 2, 1)
	wantKind(t, out, OutcomeRejected, "negative offset")
	wantReason(t, out, ReasonInvalidConfirm)
	out = rec.confirm(k, 0, -1, 2)
	wantKind(t, out, OutcomeRejected, "negative length")
	wantReason(t, out, ReasonInvalidConfirm)
}

func TestConfirmationCappedWhenTotalUnknown(t *testing.T) {
	// No total has arrived, so the only bound is MaxMessageBytes. A ledger
	// that would exceed the per-message cap is rejected rather than grown.
	k := Key{Gen: 1, ID: 199}
	rec := newRecorder(t, Limits{MaxMessageBytes: 4})
	wantKind(t, rec.confirm(k, 0, 4, 1), OutcomeConfirmed, "at cap")
	out := rec.confirm(k, 4, 1, 2) // extends past cap
	wantKind(t, out, OutcomeRejected, "past per-message cap")
	wantReason(t, out, ReasonConfirmOutOfRange)
}

// --- duplicate / conflict --------------------------------------------------

func TestIdenticalDuplicateIsMerged(t *testing.T) {
	k := Key{Gen: 1, ID: 20}
	rec := newRecorder(t, Limits{})
	rec.total(k, 6)
	rec.frag(k, 0, "abc")
	before := rec.r.Stats().BufferedBytes
	out := rec.frag(k, 0, "abc") // identical resend
	wantKind(t, out, OutcomeIgnored, "identical duplicate")
	wantReason(t, out, ReasonDuplicateIdentical)
	if out.Ack == nil {
		t.Fatal("identical duplicate must still be acknowledged")
	}
	if after := rec.r.Stats().BufferedBytes; after != before {
		t.Fatalf("duplicate changed buffer %d -> %d", before, after)
	}
	rec.frag(k, 3, "def")
	rec.mustDeliver(t, "abcdef")
}

func TestPartialOverlapIdenticalMergesOnlyNewBytes(t *testing.T) {
	k := Key{Gen: 1, ID: 21}
	rec := newRecorder(t, Limits{})
	rec.total(k, 8)
	rec.frag(k, 0, "abcd")
	out := rec.frag(k, 2, "cdef") // overlaps "cd" identically, adds "ef"
	wantKind(t, out, OutcomeBuffered, "partial overlap")
	rec.frag(k, 6, "gh")
	rec.mustDeliver(t, "abcdefgh")
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("buffer=%d after delivery", got)
	}
}

func TestContentConflictQuarantinesWholeMessage(t *testing.T) {
	k := Key{Gen: 1, ID: 22}
	rec := newRecorder(t, Limits{})
	rec.total(k, 6)
	rec.frag(k, 0, "abcd")
	out := rec.frag(k, 2, "cXe") // offset 3 stored 'd' vs 'X'
	wantKind(t, out, OutcomeQuarantined, "content conflict")
	wantReason(t, out, ReasonContentConflict)
	// Even fully consistent follow-up fragments cannot repair it.
	rec.frag(k, 3, "def")
	rec.frag(k, 0, "abcdef")
	if rec.deliverCount() != 0 {
		t.Fatal("conflicted message was delivered")
	}
	if info := rec.r.Inspect(k); info.State != StateQuarantined {
		t.Fatalf("state=%v, want quarantined", info.State)
	}
}

func TestConflictAfterConflictStaysQuarantined(t *testing.T) {
	k := Key{Gen: 1, ID: 23}
	rec := newRecorder(t, Limits{})
	rec.total(k, 4)
	rec.frag(k, 0, "ab")
	rec.frag(k, 1, "Z")         // conflict
	out := rec.frag(k, 2, "cd") // ignored, already quarantined
	wantKind(t, out, OutcomeIgnored, "post-quarantine fragment")
	wantReason(t, out, ReasonQuarantined)
}

func TestConflictingTotalQuarantines(t *testing.T) {
	k := Key{Gen: 1, ID: 24}
	rec := newRecorder(t, Limits{})
	rec.total(k, 6)
	out := rec.total(k, 7)
	wantKind(t, out, OutcomeQuarantined, "conflicting total")
	wantReason(t, out, ReasonConflictingTotal)
}

// --- generations -----------------------------------------------------------

func TestSameIDDifferentGenerationsAreIndependent(t *testing.T) {
	g1 := Key{Gen: 1, ID: 100}
	g2 := Key{Gen: 2, ID: 100}
	rec := newRecorder(t, Limits{})

	// Both messages share ID 100 but live in different generations. Each is
	// completed only by its own bytes.
	rec.total(g1, 4)
	rec.total(g2, 4)
	rec.frag(g1, 0, "old!") // g1 complete
	rec.mustDeliver(t, "old!")
	rec.frag(g2, 0, "new!") // g2 complete
	rec.mustDeliver(t, "new!")
	if rec.deliverCount() != 2 {
		t.Fatalf("deliveries=%d, want 2", rec.deliverCount())
	}
}

func TestSameIDGenerationsCannotCrossContaminate(t *testing.T) {
	g1 := Key{Gen: 1, ID: 200}
	g2 := Key{Gen: 2, ID: 200}
	rec := newRecorder(t, Limits{MaxBufferedBytes: 1 << 10})

	// g1 receives conflicting content and is quarantined; g2 must remain
	// unaffected even though it carries the same numeric ID.
	rec.total(g1, 4)
	rec.frag(g1, 0, "ab")
	rec.frag(g1, 0, "zz")
	if info := rec.r.Inspect(g1); info.State != StateQuarantined {
		t.Fatalf("g1=%v", info.State)
	}
	rec.total(g2, 2)
	out := rec.frag(g2, 0, "xy")
	wantKind(t, out, OutcomeDelivered, "g2 unaffected by g1 quarantine")
	rec.mustDeliver(t, "xy")
}

func TestInterleavedGenerationsSameIDDeliverInIsolation(t *testing.T) {
	k1 := Key{Gen: 10, ID: 5}
	k2 := Key{Gen: 11, ID: 5}
	rec := newRecorder(t, Limits{})

	// Interleave fragments of the same ID across generations byte by byte.
	rec.total(k1, 6)
	rec.total(k2, 6)
	rec.frag(k1, 0, "AAA")
	rec.frag(k2, 0, "BBB")
	rec.frag(k1, 1, "AA") // identical overlap, completes? no: 0..3 only
	rec.frag(k2, 3, "BBB")
	rec.frag(k1, 3, "AAA")
	rec.frag(k2, 1, "BB")

	// Both should have delivered exactly their own content.
	if rec.deliverCount() != 2 {
		t.Fatalf("deliveries=%d, want 2", rec.deliverCount())
	}
	byKey := map[Key]string{}
	for _, d := range rec.del {
		byKey[d.Key] = string(d.Data)
	}
	if byKey[k1] != "AAAAAA" {
		t.Fatalf("gen10 got %q", byKey[k1])
	}
	if byKey[k2] != "BBBBBB" {
		t.Fatalf("gen11 got %q", byKey[k2])
	}
}

// --- confirmations ---------------------------------------------------------

func TestConfirmationsOutOfOrderAreLedgered(t *testing.T) {
	k := Key{Gen: 1, ID: 30}
	rec := newRecorder(t, Limits{})
	rec.total(k, 10)

	out := rec.confirm(k, 8, 2, 5)
	wantKind(t, out, OutcomeConfirmed, "later range first")
	out = rec.confirm(k, 0, 4, 4) // out-of-order arrival, older seq
	wantKind(t, out, OutcomeConfirmed, "older range arrives later")
	if got := rec.r.Stats().Confirmations; got != 2 {
		t.Fatalf("confirmations=%d", got)
	}
	// The two disjoint ranges together cover [0,4) and [8,10).
	cs := rec.r.confirms[k]
	if !cs.covers(0, 4) || !cs.covers(8, 2) {
		t.Fatal("confirmed ranges not recorded")
	}
	if cs.covers(0, 10) {
		t.Fatal("gap [4,8) must not be reported covered")
	}
	// Confirmations alone never deliver anything.
	if rec.deliverCount() != 0 {
		t.Fatal("confirmations caused delivery")
	}
}

func TestOverlappingConfirmationIsIdempotent(t *testing.T) {
	k := Key{Gen: 1, ID: 33}
	rec := newRecorder(t, Limits{})
	rec.total(k, 8)
	wantKind(t, rec.confirm(k, 0, 6, 1), OutcomeConfirmed, "first")
	out := rec.confirm(k, 2, 4, 2) // fully inside the earlier range, newer seq
	wantKind(t, out, OutcomeIgnored, "fully covered resend")
	wantReason(t, out, ReasonDuplicateConfirm)
	out = rec.confirm(k, 2, 5, 3) // extends by one byte at 6
	wantKind(t, out, OutcomeConfirmed, "partial extension")
	cs := rec.r.confirms[k]
	if !cs.covers(0, 7) {
		t.Fatal("merged range should cover [0,7)")
	}
}

func TestConfirmationIsIdempotentBySeq(t *testing.T) {
	k := Key{Gen: 1, ID: 31}
	rec := newRecorder(t, Limits{})
	rec.total(k, 4)
	rec.confirm(k, 0, 2, 7)
	out := rec.confirm(k, 0, 2, 7)
	wantKind(t, out, OutcomeIgnored, "duplicate seq")
	wantReason(t, out, ReasonDuplicateConfirm)
	// A different sequence covering the same bytes is still a repeat.
	out = rec.confirm(k, 0, 2, 3)
	wantKind(t, out, OutcomeIgnored, "older seq")
	wantReason(t, out, ReasonDuplicateConfirm)
}

func TestConfirmationOutOfRangeRejected(t *testing.T) {
	k := Key{Gen: 1, ID: 32}
	rec := newRecorder(t, Limits{})
	rec.total(k, 4)
	out := rec.confirm(k, 2, 5, 1)
	wantKind(t, out, OutcomeRejected, "confirm past total")
	wantReason(t, out, ReasonConfirmOutOfRange)
}

// --- eviction / quota ------------------------------------------------------

func TestEvictionUnderByteQuotaThenStaleConfirmCannotRestore(t *testing.T) {
	old := Key{Gen: 1, ID: 40}
	fresh := Key{Gen: 1, ID: 41}
	rec := newRecorder(t, Limits{MaxBufferedBytes: 6})

	rec.total(old, 8)
	rec.frag(old, 0, "OLDOLD") // 6 bytes buffered, quota full, still partial
	if got := rec.r.Stats().BufferedBytes; got != 6 {
		t.Fatalf("buffer=%d", got)
	}

	// A fragment for a new message needs room; the oldest unconfirmed message
	// is evicted to make it.
	rec.total(fresh, 6)
	out := rec.frag(fresh, 0, "FRESH!")
	if len(out.Evicted) != 1 || out.Evicted[0] != old {
		t.Fatalf("evicted=%v, want [%v]", out.Evicted, old)
	}
	wantKind(t, out, OutcomeDelivered, "fresh completes after evicting old")
	rec.mustDeliver(t, "FRESH!")
	if info := rec.r.Inspect(old); info.State != StateEvicted {
		t.Fatalf("old state=%v, want evicted", info.State)
	}
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("buffer after eviction/delivery=%d, want 0", got)
	}

	// A stale confirmation for the evicted message must not restore anything.
	out = rec.confirm(old, 0, 6, 1)
	wantKind(t, out, OutcomeConfirmed, "confirm ledgered")
	if info := rec.r.Inspect(old); info.State != StateEvicted {
		t.Fatalf("stale confirm revived evicted message: %v", info.State)
	}
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("stale confirm restored %d bytes", got)
	}
	if rec.deliverCount() != 1 {
		t.Fatal("stale confirm caused delivery")
	}

	// Even a *total* replay after eviction must not resurrect the old bytes.
	out = rec.total(old, 8)
	wantKind(t, out, OutcomeBuffered, "fresh total re-declares empty message")
	if info := rec.r.Inspect(old); info.State != StateInFlight || info.ReceivedBytes != 0 {
		t.Fatalf("revived data: %+v", info)
	}
}

func TestEvictionResetsPartialProgress(t *testing.T) {
	old := Key{Gen: 1, ID: 50}
	rec := newRecorder(t, Limits{MaxBufferedBytes: 4})
	rec.total(old, 8)
	rec.frag(old, 0, "ab")
	rec.frag(old, 2, "cd") // 4 buffered

	fresh := Key{Gen: 1, ID: 51}
	rec.total(fresh, 2)
	out := rec.frag(fresh, 0, "xy") // needs 2 bytes: evicts old
	if len(out.Evicted) != 1 || out.Evicted[0] != old {
		t.Fatalf("evicted=%v", out.Evicted)
	}
	// Re-declare old and send just the tail; the evicted head must be gone.
	rec.total(old, 8)
	out = rec.frag(old, 4, "efgh")
	wantKind(t, out, OutcomeBuffered, "tail only")
	if info := rec.r.Inspect(old); info.ReceivedBytes != 4 {
		t.Fatalf("evicted bytes came back: %+v", info)
	}
}

func TestEvictionByCount(t *testing.T) {
	rec := newRecorder(t, Limits{MaxInFlight: 2})
	a := Key{Gen: 1, ID: 60}
	b := Key{Gen: 1, ID: 61}
	c := Key{Gen: 1, ID: 62}
	rec.total(a, 4)
	rec.total(b, 4)
	out := rec.total(c, 4)
	if len(out.Evicted) != 1 || out.Evicted[0] != a {
		t.Fatalf("evicted=%v, want [%v]", out.Evicted, a)
	}
	if rec.r.Inspect(a).State != StateEvicted {
		t.Fatal("a not evicted")
	}
}

func TestDeliveredEntriesAreNeverEvicted(t *testing.T) {
	rec := newRecorder(t, Limits{MaxInFlight: 1})
	done := Key{Gen: 1, ID: 63}
	rec.total(done, 2)
	rec.frag(done, 0, "ok")
	next := Key{Gen: 1, ID: 64}
	out := rec.total(next, 2) // must not evict the delivered key
	if len(out.Evicted) != 0 {
		t.Fatalf("delivered key evicted: %v", out.Evicted)
	}
	if rec.r.Inspect(done).State != StateDelivered {
		t.Fatal("delivered state lost")
	}
}

func TestOversizedFragmentRejectedWithoutEvicting(t *testing.T) {
	// Quota is 4 bytes. "keep" occupies all of it but is still incomplete, so
	// it is genuinely a candidate victim. A fragment that could never fit must
	// be rejected without sacrificing it.
	rec := newRecorder(t, Limits{MaxBufferedBytes: 4, MaxMessageBytes: 100})
	k := Key{Gen: 1, ID: 70}
	keep := Key{Gen: 1, ID: 71}
	rec.total(keep, 8)
	rec.frag(keep, 0, "keep")
	out := rec.frag(k, 0, "toolarge!")
	wantKind(t, out, OutcomeRejected, "fragment larger than whole quota")
	wantReason(t, out, ReasonQuotaExceeded)
	if len(out.Evicted) != 0 {
		t.Fatalf("evicted for an impossible request: %v", out.Evicted)
	}
	if rec.r.Inspect(keep).State != StateInFlight {
		t.Fatal("keep was evicted unnecessarily")
	}
	if got := rec.r.Stats().BufferedBytes; got != 4 {
		t.Fatalf("bytes=%d, want 4", got)
	}
}

func TestDeliveredMessageIgnoresLateFragments(t *testing.T) {
	k := Key{Gen: 1, ID: 80}
	rec := newRecorder(t, Limits{})
	rec.total(k, 3)
	rec.frag(k, 0, "abc")
	out := rec.frag(k, 0, "abc")
	wantKind(t, out, OutcomeIgnored, "late fragment")
	wantReason(t, out, ReasonAlreadyDelivered)
	if rec.deliverCount() != 1 {
		t.Fatalf("delivered %d times", rec.deliverCount())
	}
}

func TestAckSequenceMonotonic(t *testing.T) {
	k := Key{Gen: 1, ID: 81}
	rec := newRecorder(t, Limits{})
	rec.total(k, 6)
	rec.frag(k, 3, "def")
	rec.frag(k, 0, "abc")
	if len(rec.acks) != 2 {
		t.Fatalf("acks=%d", len(rec.acks))
	}
	if rec.acks[0].Seq >= rec.acks[1].Seq {
		t.Fatalf("ack seq not monotonic: %d then %d", rec.acks[0].Seq, rec.acks[1].Seq)
	}
	// Acks are in arrival order, not offset order.
	if rec.acks[0].Offset != 3 || rec.acks[1].Offset != 0 {
		t.Fatalf("ack order = %+v", rec.acks)
	}
}

func TestConcurrentUseIsRaceFree(t *testing.T) {
	r := NewReceiver(Limits{})
	var wg sync.WaitGroup
	for g := 0; g < 8; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			k := Key{Gen: Generation(g), ID: 1}
			r.Handle(Event{Kind: EventTotal, Key: k, Total: 4})
			r.Handle(Event{Kind: EventFragment, Key: k, Offset: 0, Data: []byte("abcd")})
			r.Handle(Event{Kind: EventConfirm, Key: k, Offset: 0, Length: 4, Seq: 1})
			_ = r.Stats()
		}(g)
	}
	wg.Wait()
	if got := r.Stats().DeliveredMessages; got != 8 {
		t.Fatalf("delivered=%d, want 8", got)
	}
}

func TestDeterministicReplayMatchesReference(t *testing.T) {
	// Build a fixed event stream from a small synthetic corpus and check the
	// receiver's delivery set is exactly what a straightforward reference
	// assembler produces.
	type msg struct {
		key  Key
		body string
	}
	msgs := []msg{
		{Key{1, 1}, "the quick brown fox"},
		{Key{1, 2}, "jumps over"},
		{Key{2, 1}, "the quick brown fox"}, // same ID, new generation
		{Key{1, 3}, ""},                    // zero length
	}
	rec := newRecorder(t, Limits{})
	for _, m := range msgs {
		rec.total(m.key, uint64(len(m.body)))
		// Split into 3-byte chunks sent in reverse order.
		var chunks []struct {
			off int
			s   string
		}
		for i := 0; i < len(m.body); i += 3 {
			end := i + 3
			if end > len(m.body) {
				end = len(m.body)
			}
			chunks = append(chunks, struct {
				off int
				s   string
			}{i, m.body[i:end]})
		}
		for i := len(chunks) - 1; i >= 0; i-- {
			rec.frag(m.key, chunks[i].off, chunks[i].s)
		}
	}

	got := map[Key]string{}
	for _, d := range rec.del {
		got[d.Key] = string(d.Data)
	}
	wantMap := map[Key]string{
		{1, 1}: "the quick brown fox",
		{1, 2}: "jumps over",
		{2, 1}: "the quick brown fox",
		{1, 3}: "",
	}
	if !reflect.DeepEqual(got, wantMap) {
		t.Fatalf("deliveries=%v, want %v", got, wantMap)
	}
	if rec.deliverCount() != len(wantMap) {
		t.Fatalf("delivery count=%d, want %d", rec.deliverCount(), len(wantMap))
	}
}

func TestReasonCountsForMixedStream(t *testing.T) {
	k := Key{Gen: 1, ID: 90}
	rec := newRecorder(t, Limits{})
	rec.total(k, 4)
	rec.frag(k, 0, "ab")
	rec.frag(k, 0, "ab")   // duplicate-identical
	rec.frag(k, 1, "X")    // content conflict -> quarantine
	rec.frag(k, 0, "abcd") // quarantined
	got := fmt.Sprint(rec.reason)
	want := map[string]int{
		ReasonTotalRecorded:      1,
		ReasonFragmentStored:     1,
		ReasonDuplicateIdentical: 1,
		ReasonContentConflict:    1,
		ReasonQuarantined:        1,
	}
	wantS := fmt.Sprint(want)
	if got != wantS {
		t.Fatalf("reason counts=%s, want %s", got, wantS)
	}
}

// --- accounting / property tests ------------------------------------------

func TestSingleFragmentFastPathDoesNotLeaveNegativeBuffer(t *testing.T) {
	// Regression: a whole-message fragment is delivered without ever entering
	// the in-flight map, so releasing it must not subtract bytes that were
	// never added.
	k := Key{Gen: 1, ID: 95}
	rec := newRecorder(t, Limits{MaxBufferedBytes: 8})
	rec.total(k, 4)
	out := rec.frag(k, 0, "abcd")
	wantKind(t, out, OutcomeDelivered, "whole fragment")
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("BufferedBytes=%d after fast-path delivery, want 0", got)
	}
	if rec.r.Stats().InFlight != 0 {
		t.Fatalf("InFlight=%d, want 0", rec.r.Stats().InFlight)
	}
}

func TestQuarantineOfFastPathFragmentDoesNotCorruptAccounting(t *testing.T) {
	// Owning up a whole-message fragment that then fails range checks must
	// leave the gauges at zero.
	k := Key{Gen: 1, ID: 96}
	rec := newRecorder(t, Limits{MaxMessageBytes: 64})
	rec.total(k, 4)
	out := rec.frag(k, 1, "bcde") // 1..5 exceeds total 4 -> quarantine
	wantKind(t, out, OutcomeQuarantined, "out of range")
	if got := rec.r.Stats().BufferedBytes; got != 0 {
		t.Fatalf("BufferedBytes=%d", got)
	}
	if rec.r.Stats().InFlight != 0 {
		t.Fatalf("InFlight=%d", rec.r.Stats().InFlight)
	}
}

// TestRandomizedQuotaInvariants drives a deterministic pseudo-random mix of
// events against a tight quota and checks structural invariants after every
// event: buffered bytes never negative, never above quota, in-flight never
// above its cap, and no message is delivered twice.
func TestRandomizedQuotaInvariants(t *testing.T) {
	const (
		gens        = 3
		idsPerGen   = 6
		totalBytes  = 12
		maxBuffered = 10
		maxInFlight = 4
	)
	lim := Limits{
		MaxMessageBytes:  16,
		MaxBufferedBytes: maxBuffered,
		MaxInFlight:      maxInFlight,
		MaxHistory:       64,
	}

	seeds := []int64{20261129, 1, 2, 3, 7, 11, 42, 99, 123, 777, 2026}
	for _, seed := range seeds {
		seed := seed
		t.Run(fmt.Sprintf("seed-%d", seed), func(t *testing.T) {
			runRandomizedInvariants(t, lim, seed, gens, idsPerGen, totalBytes, maxBuffered, maxInFlight)
		})
	}
}

func runRandomizedInvariants(t *testing.T, lim Limits, seed int64, gens, idsPerGen, totalBytes, maxBuffered, maxInFlight int) {
	t.Helper()
	r := NewReceiver(lim)
	rng := rand.New(rand.NewSource(seed))

	delivered := map[Key]int{}
	keys := make([]Key, 0, gens*idsPerGen)
	for g := 0; g < gens; g++ {
		for i := 0; i < idsPerGen; i++ {
			keys = append(keys, Key{Gen: Generation(g), ID: MessageID(i)})
		}
	}

	check := func(step int) {
		s := r.Stats()
		if s.BufferedBytes < 0 {
			t.Fatalf("step %d: negative buffered bytes %d", step, s.BufferedBytes)
		}
		if s.BufferedBytes > maxBuffered {
			t.Fatalf("step %d: buffered %d exceeds quota %d", step, s.BufferedBytes, maxBuffered)
		}
		if s.InFlight > maxInFlight {
			t.Fatalf("step %d: in-flight %d exceeds cap %d", step, s.InFlight, maxInFlight)
		}
	}

	for step := 0; step < 4000; step++ {
		k := keys[rng.Intn(len(keys))]
		switch rng.Intn(3) {
		case 0:
			r.Handle(Event{Kind: EventTotal, Key: k, Total: uint64(rng.Intn(totalBytes + 1))})
		case 1:
			off := rng.Intn(totalBytes)
			n := 1 + rng.Intn(5)
			buf := make([]byte, n)
			// Either random bytes or a value derived from the key, so
			// identical duplicates occur naturally for matching offsets.
			for i := range buf {
				if rng.Intn(2) == 0 {
					buf[i] = byte('a' + (off+i)%26)
				} else {
					buf[i] = byte(rng.Intn(256))
				}
			}
			out := r.Handle(Event{Kind: EventFragment, Key: k, Offset: off, Data: buf})
			if out.Kind == OutcomeDelivered {
				delivered[out.Key]++
				if delivered[out.Key] != 1 {
					t.Fatalf("step %d: key %v delivered %d times", step, out.Key, delivered[out.Key])
				}
			}
		case 2:
			off := rng.Intn(totalBytes + 1)
			length := rng.Intn(totalBytes + 1 - off)
			r.Handle(Event{Kind: EventConfirm, Key: k, Offset: off, Length: length, Seq: uint64(step)})
		}
		check(step)
	}

	// Zero-length messages must always deliver exactly once.
	for _, k := range keys {
		r.Handle(Event{Kind: EventTotal, Key: k, Total: 0})
		if info := r.Inspect(k); info.State != StateDelivered && info.State != StateQuarantined {
			// A key may have been quarantined earlier by a conflict; that is
			// legitimate isolation and must not be overridden.
			t.Fatalf("key %v after zero total: %+v", k, info)
		}
	}
	check(4000)
}
