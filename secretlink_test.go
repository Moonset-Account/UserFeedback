package secretlink_test

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"errors"
	"fmt"
	"sync"
	"sync/atomic"
	"testing"

	"secretlink"
)

// ---- synthetic trusted-side material (local only, no network) ----

const syntheticKey = "synthetic-trusted-side-key-for-tests"

// syntheticMAC is a deterministic stand-in for the trusted-side whole-message
// authentication value. The component under test only sees the injected
// verifier; the real scheme (HMAC/Ed25519/...) is outside this package.
func syntheticMAC(msg []byte) []byte {
	h := hmac.New(sha256.New, []byte(syntheticKey))
	h.Write(msg)
	return h.Sum(nil)
}

func syntheticVerifier(msg, auth []byte) bool {
	return hmac.Equal(syntheticMAC(msg), auth)
}

func syntheticSkipProof(stream string, seq uint64) []byte {
	h := hmac.New(sha256.New, []byte(syntheticKey))
	fmt.Fprintf(h, "explicit-skip\x00%s\x00%d", stream, seq)
	return h.Sum(nil)
}

func syntheticSkipVerifier(stream string, seq uint64, proof []byte) bool {
	return hmac.Equal(syntheticSkipProof(stream, seq), proof)
}

// synthMask returns a deterministic n-byte mask derived from label.
func synthMask(label string, n int) []byte {
	m := make([]byte, n)
	for off := 0; off < n; off += sha256.Size {
		sum := sha256.Sum256([]byte(fmt.Sprintf("%s#%d", label, off)))
		copy(m[off:], sum[:])
	}
	return m[:n]
}

// splitShares produces the two XOR shares A=R, B=M XOR R.
func splitShares(msg []byte, label string) (shareA, shareB []byte) {
	mask := synthMask(label, len(msg))
	shareA = append([]byte(nil), mask...)
	shareB = make([]byte, len(msg))
	for i := range msg {
		shareB[i] = msg[i] ^ mask[i]
	}
	return shareA, shareB
}

// msgFor returns a fixed-length (16 byte) synthetic message for a sequence.
func msgFor(seq uint64) []byte {
	return []byte(fmt.Sprintf("msg-%012d", seq)) // "msg-" + 12 digits = 16
}

func makeDelivery(stream string, seq uint64, batch string, pos secretlink.Position, data, auth []byte) secretlink.Delivery {
	return secretlink.Delivery{
		StreamID: stream,
		Seq:      seq,
		BatchID:  batch,
		Position: pos,
		Data:     data,
		Auth:     auth,
	}
}

func receiveOK(t *testing.T, r *secretlink.Receiver, d secretlink.Delivery) secretlink.Receipt {
	t.Helper()
	rc, err := r.Receive(d)
	if err != nil {
		t.Fatalf("Receive(%s seq=%d batch=%s pos=%d) returned unexpected error: %v",
			d.StreamID, d.Seq, d.BatchID, d.Position, err)
	}
	return rc
}

func receiveErrIs(t *testing.T, r *secretlink.Receiver, d secretlink.Delivery, want error) secretlink.Receipt {
	t.Helper()
	rc, err := r.Receive(d)
	if !errors.Is(err, want) {
		t.Fatalf("Receive(%s seq=%d batch=%s pos=%d) error=%v, want errors.Is %v",
			d.StreamID, d.Seq, d.BatchID, d.Position, err, want)
	}
	return rc
}

// recorder collects published messages under a mutex.
type recorder struct {
	mu   sync.Mutex
	msgs []secretlink.Message
}

func (c *recorder) onMessage(m secretlink.Message) {
	c.mu.Lock()
	c.msgs = append(c.msgs, m)
	c.mu.Unlock()
}

func (c *recorder) snapshot() []secretlink.Message {
	c.mu.Lock()
	defer c.mu.Unlock()
	return append([]secretlink.Message(nil), c.msgs...)
}

func assertSeqOrder(t *testing.T, msgs []secretlink.Message, want []uint64) {
	t.Helper()
	if len(msgs) != len(want) {
		got := make([]uint64, len(msgs))
		for i, m := range msgs {
			got[i] = m.Seq
		}
		t.Fatalf("published %d messages seqs=%v, want %d seqs=%v", len(msgs), got, len(want), want)
	}
	for i, w := range want {
		if msgs[i].Seq != w {
			t.Fatalf("published order at index %d: seq=%d want %d (full=%v)", i, msgs[i].Seq, w, want)
		}
	}
}

func assertMessageContent(t *testing.T, m secretlink.Message, stream, batch string, seq uint64, wantData []byte, wantAuth []byte) {
	t.Helper()
	if m.StreamID != stream || m.Seq != seq || m.BatchID != batch {
		t.Fatalf("message identity = (%s,%d,%s), want (%s,%d,%s)",
			m.StreamID, m.Seq, m.BatchID, stream, seq, batch)
	}
	if !bytes.Equal(m.Data, wantData) {
		t.Fatalf("message data = %q, want %q", m.Data, wantData)
	}
	if !bytes.Equal(m.Auth, wantAuth) {
		t.Fatalf("message auth mismatch")
	}
}

// deliverPairWith sends both shares of a pre-split message in the given order.
func deliverPairWith(t *testing.T, r *secretlink.Receiver, stream, batch string, seq uint64,
	a, b, auth []byte, order [2]secretlink.Position) []secretlink.Receipt {
	t.Helper()
	shares := map[secretlink.Position][]byte{
		secretlink.PositionRouteA: a,
		secretlink.PositionRouteB: b,
	}
	var receipts []secretlink.Receipt
	for _, pos := range order {
		rc := receiveOK(t, r, makeDelivery(stream, seq, batch, pos, shares[pos], auth))
		receipts = append(receipts, rc)
	}
	return receipts
}

func newTestReceiver(opts ...secretlink.Option) *secretlink.Receiver {
	base := []secretlink.Option{secretlink.WithMessageVerifier(syntheticVerifier)}
	return secretlink.New(append(base, opts...)...)
}

// ---------------------------------------------------------------------------
// 1. Normal scenario: both routes arrive, XOR reconstruction + verification,
//    exactly one publication, independent of arrival order.
// ---------------------------------------------------------------------------

func TestNormalTwoRoutesPublishOnce(t *testing.T) {
	for _, order := range [][2]secretlink.Position{
		{secretlink.PositionRouteA, secretlink.PositionRouteB},
		{secretlink.PositionRouteB, secretlink.PositionRouteA},
	} {
		order := order
		t.Run(fmt.Sprintf("order-%d-%d", order[0], order[1]), func(t *testing.T) {
			r := newTestReceiver()
			rec := &recorder{}
			unsub := r.Subscribe(rec.onMessage)
			defer unsub()

			msg := msgFor(1)
			a, b := splitShares(msg, fmt.Sprintf("normal/1/b1/order%v", order))
			auth := syntheticMAC(msg)

			receipts := deliverPairWith(t, r, "stream-normal", "batch-1", 1, a, b, auth, order)
			last := receipts[len(receipts)-1]
			if last.Status != secretlink.StatusPublished {
				t.Fatalf("final receipt status=%s, want published", last.Status)
			}
			if len(last.Published) != 1 || last.Published[0].Seq != 1 {
				t.Fatalf("receipt.Published=%+v, want one seq=1", last.Published)
			}

			got := rec.snapshot()
			assertSeqOrder(t, got, []uint64{1})
			assertMessageContent(t, got[0], "stream-normal", "batch-1", 1, msg, auth)

			if !r.HasPublished("stream-normal", 1) {
				t.Fatal("HasPublished should be true after publication")
			}
			view, ok := r.Inspect("stream-normal", 1)
			if !ok || view.Phase != secretlink.PhasePublished {
				t.Fatalf("Inspect = %+v ok=%v, want phase published", view, ok)
			}
			for _, bv := range view.Batches {
				if !bv.Verified || !bv.HasPosition[0] || !bv.HasPosition[1] {
					t.Fatalf("batch view not fully verified: %+v", bv)
				}
			}
		})
	}
}

// ---------------------------------------------------------------------------
// 2. Injectable verifier: rejection fails closed; no verifier => no publish.
// ---------------------------------------------------------------------------

func TestVerifierRejectsBadAuthentication(t *testing.T) {
	t.Run("wrong auth tag", func(t *testing.T) {
		r := newTestReceiver()
		rec := &recorder{}
		r.Subscribe(rec.onMessage)

		msg := msgFor(1)
		a, b := splitShares(msg, "bad-auth")
		goodAuth := syntheticMAC(msg)

		receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteA, a, goodAuth))
		rc := receiveErrIs(t, r,
			makeDelivery("s", 1, "b", secretlink.PositionRouteB, b, []byte("tampered-auth")),
			secretlink.ErrVerificationFailed)
		if rc.Status != secretlink.StatusVerifyFailed {
			t.Fatalf("status=%s want verify-failed", rc.Status)
		}
		if got := rec.snapshot(); len(got) != 0 {
			t.Fatalf("verification failure published %d messages", len(got))
		}
		view, _ := r.Inspect("s", 1)
		if view.Phase != secretlink.PhaseVerifyFailed {
			t.Fatalf("phase=%s want verify-failed", view.Phase)
		}
	})

	t.Run("tampered share bytes with valid tag", func(t *testing.T) {
		r := newTestReceiver()
		rec := &recorder{}
		r.Subscribe(rec.onMessage)

		msg := msgFor(1)
		a, b := splitShares(msg, "tampered-share")
		auth := syntheticMAC(msg) // tag is valid for the original message
		// Mutate one byte of the route-B share in transit.
		tamperedB := append([]byte(nil), b...)
		tamperedB[3] ^= 0x01

		receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteA, a, auth))
		rc := receiveErrIs(t, r,
			makeDelivery("s", 1, "b", secretlink.PositionRouteB, tamperedB, auth),
			secretlink.ErrVerificationFailed)
		if rc.Status != secretlink.StatusVerifyFailed {
			t.Fatalf("status=%s want verify-failed", rc.Status)
		}
		if got := rec.snapshot(); len(got) != 0 {
			t.Fatalf("tampered share reconstructed and published: %+v", got)
		}
	})

	t.Run("verifier always false", func(t *testing.T) {
		r := secretlink.New(secretlink.WithMessageVerifier(func(message, auth []byte) bool {
			return false
		}))
		rec := &recorder{}
		r.Subscribe(rec.onMessage)

		msg := msgFor(1)
		a, b := splitShares(msg, "always-fail")
		receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteA, a, syntheticMAC(msg)))
		receiveErrIs(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteB, b, syntheticMAC(msg)),
			secretlink.ErrVerificationFailed)
		if got := rec.snapshot(); len(got) != 0 {
			t.Fatalf("rejected message was published: %+v", got)
		}
	})

	t.Run("no verifier injected fails closed", func(t *testing.T) {
		r := secretlink.New()
		rec := &recorder{}
		r.Subscribe(rec.onMessage)

		msg := msgFor(1)
		a, b := splitShares(msg, "no-verifier")
		receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteA, a, nil))
		receiveErrIs(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteB, b, nil),
			secretlink.ErrNoVerifier)
		if got := rec.snapshot(); len(got) != 0 {
			t.Fatalf("unverified message was published: %+v", got)
		}
	})
}

// ---------------------------------------------------------------------------
// 3. Ordering gate: later verified sequence waits for predecessors; interleaved
//    share arrival still releases in sequence order.
// ---------------------------------------------------------------------------

func TestLaterSequenceWaitsForPredecessor(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m1 := msgFor(1)
	m2 := msgFor(2)
	a2, b2 := splitShares(m2, "order/seq2")
	auth2 := syntheticMAC(m2)

	// Sequence 2 fully arrives and verifies BEFORE sequence 1 exists.
	rc := receiveOK(t, r, makeDelivery("stream-order", 2, "b2", secretlink.PositionRouteA, a2, auth2))
	if rc.Status != secretlink.StatusAccepted {
		t.Fatalf("seq2 posA status=%s", rc.Status)
	}
	rc = receiveOK(t, r, makeDelivery("stream-order", 2, "b2", secretlink.PositionRouteB, b2, auth2))
	if rc.Status != secretlink.StatusReady {
		t.Fatalf("seq2 completion status=%s want ready (waiting for seq1)", rc.Status)
	}
	if got := rec.snapshot(); len(got) != 0 {
		t.Fatalf("seq2 published before predecessor: %+v", got)
	}
	if view, _ := r.Inspect("stream-order", 2); view.Phase != secretlink.PhaseReady {
		t.Fatalf("seq2 phase=%s want ready", view.Phase)
	}

	// Now sequence 1 arrives complete; the gate cascades [1, 2] in order.
	a1, b1 := splitShares(m1, "order/seq1")
	auth1 := syntheticMAC(m1)
	receiveOK(t, r, makeDelivery("stream-order", 1, "b1", secretlink.PositionRouteA, a1, auth1))
	rc = receiveOK(t, r, makeDelivery("stream-order", 1, "b1", secretlink.PositionRouteB, b1, auth1))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("seq1 completion status=%s want published", rc.Status)
	}
	assertSeqOrder(t, rc.Published, []uint64{1, 2})

	got := rec.snapshot()
	assertSeqOrder(t, got, []uint64{1, 2})
	assertMessageContent(t, got[0], "stream-order", "b1", 1, m1, auth1)
	assertMessageContent(t, got[1], "stream-order", "b2", 2, m2, auth2)
}

func TestInterleavedShareArrivalReleasesInOrder(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m1 := msgFor(1)
	m2 := msgFor(2)
	a1, b1 := splitShares(m1, "interleave/1")
	a2, b2 := splitShares(m2, "interleave/2")
	auth1, auth2 := syntheticMAC(m1), syntheticMAC(m2)

	// Interleave individual shares across the two sequences.
	receiveOK(t, r, makeDelivery("s", 2, "b", secretlink.PositionRouteA, a2, auth2))       // seq2 A
	receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteA, a1, auth1))       // seq1 A
	rc := receiveOK(t, r, makeDelivery("s", 2, "b", secretlink.PositionRouteB, b2, auth2)) // seq2 B -> ready
	if rc.Status != secretlink.StatusReady {
		t.Fatalf("seq2 should wait, got %s", rc.Status)
	}
	receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteB, b1, auth1)) // seq1 B -> cascade

	got := rec.snapshot()
	assertSeqOrder(t, got, []uint64{1, 2})
	assertMessageContent(t, got[1], "s", "b", 2, m2, auth2)
}

// ---------------------------------------------------------------------------
// 4. Signed explicit skip releases waiting later sequences; forged skips and
//    missing skip verifier are rejected; multiple gaps skip one by one.
// ---------------------------------------------------------------------------

func TestSignedSkipReleasesWaitingSequence(t *testing.T) {
	r := newTestReceiver(secretlink.WithSkipVerifier(syntheticSkipVerifier))
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m2 := msgFor(2)
	a2, b2 := splitShares(m2, "skip/seq2")
	auth2 := syntheticMAC(m2)
	receiveOK(t, r, makeDelivery("skip-stream", 2, "b2", secretlink.PositionRouteA, a2, auth2))
	receiveOK(t, r, makeDelivery("skip-stream", 2, "b2", secretlink.PositionRouteB, b2, auth2))
	if got := rec.snapshot(); len(got) != 0 {
		t.Fatalf("seq2 published before skip/predecessor: %+v", got)
	}

	// Valid signed skip for missing seq 1 releases seq 2.
	rc, err := r.Skip(secretlink.SkipRequest{
		StreamID: "skip-stream", Seq: 1, Proof: syntheticSkipProof("skip-stream", 1),
	})
	if err != nil {
		t.Fatalf("valid Skip returned error: %v", err)
	}
	if rc.Status != secretlink.StatusPublished || len(rc.Published) != 1 || rc.Published[0].Seq != 2 {
		t.Fatalf("skip receipt=%+v, want published [2]", rc)
	}
	got := rec.snapshot()
	assertSeqOrder(t, got, []uint64{2})
	assertMessageContent(t, got[0], "skip-stream", "b2", 2, m2, auth2)
	if view, _ := r.Inspect("skip-stream", 1); view.Phase != secretlink.PhaseSkipped {
		t.Fatalf("seq1 phase=%s want skipped", view.Phase)
	}
	// Skip is idempotent.
	rc, err = r.Skip(secretlink.SkipRequest{
		StreamID: "skip-stream", Seq: 1, Proof: syntheticSkipProof("skip-stream", 1),
	})
	if err != nil || rc.Status != secretlink.StatusSkipped {
		t.Fatalf("duplicate skip rc=%+v err=%v", rc, err)
	}
	if len(rec.snapshot()) != 1 {
		t.Fatal("duplicate skip caused another publication")
	}
}

func TestForgedSkipRejected(t *testing.T) {
	r := newTestReceiver(secretlink.WithSkipVerifier(syntheticSkipVerifier))
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m2 := msgFor(2)
	a2, b2 := splitShares(m2, "forged/seq2")
	auth2 := syntheticMAC(m2)
	receiveOK(t, r, makeDelivery("forge", 2, "b", secretlink.PositionRouteA, a2, auth2))
	receiveOK(t, r, makeDelivery("forge", 2, "b", secretlink.PositionRouteB, b2, auth2))

	_, err := r.Skip(secretlink.SkipRequest{StreamID: "forge", Seq: 1, Proof: []byte("not-a-valid-signature")})
	if !errors.Is(err, secretlink.ErrSkipRejected) {
		t.Fatalf("forged skip err=%v want ErrSkipRejected", err)
	}
	if got := rec.snapshot(); len(got) != 0 {
		t.Fatalf("forged skip released messages: %+v", got)
	}
	if view, _ := r.Inspect("forge", 2); view.Phase != secretlink.PhaseReady {
		t.Fatalf("seq2 phase=%s want still ready", view.Phase)
	}

	// The correct signed skip then works.
	if _, err := r.Skip(secretlink.SkipRequest{StreamID: "forge", Seq: 1, Proof: syntheticSkipProof("forge", 1)}); err != nil {
		t.Fatalf("valid skip after forged attempt failed: %v", err)
	}
	assertSeqOrder(t, rec.snapshot(), []uint64{2})
}

func TestSkipRequiresInjectableVerifier(t *testing.T) {
	r := newTestReceiver() // no WithSkipVerifier
	_, err := r.Skip(secretlink.SkipRequest{StreamID: "s", Seq: 1, Proof: []byte("x")})
	if !errors.Is(err, secretlink.ErrNoSkipVerifier) {
		t.Fatalf("Skip without verifier err=%v want ErrNoSkipVerifier", err)
	}
}

func TestMultipleGapsNeedEachPredecessorSkip(t *testing.T) {
	r := newTestReceiver(secretlink.WithSkipVerifier(syntheticSkipVerifier))
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m3 := msgFor(3)
	a3, b3 := splitShares(m3, "gaps/3")
	auth3 := syntheticMAC(m3)
	receiveOK(t, r, makeDelivery("gaps", 3, "b", secretlink.PositionRouteA, a3, auth3))
	receiveOK(t, r, makeDelivery("gaps", 3, "b", secretlink.PositionRouteB, b3, auth3))

	// Skip seq 1 only: cursor stops at missing seq 2, seq 3 stays blocked.
	rc, err := r.Skip(secretlink.SkipRequest{StreamID: "gaps", Seq: 1, Proof: syntheticSkipProof("gaps", 1)})
	if err != nil {
		t.Fatal(err)
	}
	if rc.Status != secretlink.StatusSkipped || len(rc.Published) != 0 {
		t.Fatalf("skip seq1 receipt=%+v, want no cascade", rc)
	}
	if got := rec.snapshot(); len(got) != 0 {
		t.Fatalf("seq3 released while seq2 unresolved: %+v", got)
	}

	// Skip seq 2: contiguous prefix resolved, seq 3 released.
	rc, err = r.Skip(secretlink.SkipRequest{StreamID: "gaps", Seq: 2, Proof: syntheticSkipProof("gaps", 2)})
	if err != nil {
		t.Fatal(err)
	}
	if rc.Status != secretlink.StatusPublished || len(rc.Published) != 1 || rc.Published[0].Seq != 3 {
		t.Fatalf("skip seq2 receipt=%+v", rc)
	}
	assertSeqOrder(t, rec.snapshot(), []uint64{3})
}

// ---------------------------------------------------------------------------
// 5. Same-position byte conflict seals the batch; replacement arrives under a
//    new batch code; old shares of both routes are never lent to the new batch.
// ---------------------------------------------------------------------------

func TestConflictSealsBatchAndReplacementPublishes(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	msg := msgFor(1)
	oldA, oldB := splitShares(msg, "conflict/old-batch")
	newA, newB := splitShares(msg, "conflict/new-batch") // fresh mask = replacement batch
	auth := syntheticMAC(msg)

	// Old batch route A arrives.
	rc := receiveOK(t, r, makeDelivery("seal", 1, "old", secretlink.PositionRouteA, oldA, auth))
	if rc.Status != secretlink.StatusAccepted {
		t.Fatalf("first share status=%s", rc.Status)
	}

	// Different bytes at the same (batch, position): seal this batch.
	conflicting := append([]byte(nil), oldA...)
	conflicting[0] ^= 0xFF
	rc, err := r.Receive(makeDelivery("seal", 1, "old", secretlink.PositionRouteA, conflicting, auth))
	if !errors.Is(err, secretlink.ErrConflictSealed) {
		t.Fatalf("conflict error=%v want ErrConflictSealed", err)
	}
	if rc.Status != secretlink.StatusSealed {
		t.Fatalf("conflict receipt status=%s want sealed", rc.Status)
	}
	var conflictErr *secretlink.ConflictError
	if !errors.As(err, &conflictErr) {
		t.Fatalf("error %T is not *ConflictError", err)
	}
	if conflictErr.StreamID != "seal" || conflictErr.Seq != 1 || conflictErr.BatchID != "old" ||
		conflictErr.Position != secretlink.PositionRouteA ||
		!bytes.Equal(conflictErr.Existing, oldA) || !bytes.Equal(conflictErr.Incoming, conflicting) {
		t.Fatalf("ConflictError details wrong: %+v", conflictErr)
	}

	view, ok := r.Inspect("seal", 1)
	if !ok || view.Phase != secretlink.PhaseSealed {
		t.Fatalf("after conflict Inspect=%+v ok=%v want sealed", view, ok)
	}
	if len(view.Batches) != 1 || !view.Batches[0].Sealed || view.Batches[0].BatchID != "old" {
		t.Fatalf("batch views after conflict: %+v", view.Batches)
	}
	if got := rec.snapshot(); len(got) != 0 {
		t.Fatalf("conflicted message was published: %+v", got)
	}

	// Any further delivery to the sealed batch (even the original bytes or the
	// other route) is rejected and cannot reopen or mutate it.
	receiveErrIs(t, r, makeDelivery("seal", 1, "old", secretlink.PositionRouteA, oldA, auth),
		secretlink.ErrBatchSealed)
	receiveErrIs(t, r, makeDelivery("seal", 1, "old", secretlink.PositionRouteB, oldB, auth),
		secretlink.ErrBatchSealed)

	// Same position with different bytes under a NEW batch code is NOT a
	// conflict: it is the replacement batch's own first share.
	rc = receiveOK(t, r, makeDelivery("seal", 1, "new", secretlink.PositionRouteA, newA, auth))
	if rc.Status != secretlink.StatusAccepted {
		t.Fatalf("replacement first share status=%s", rc.Status)
	}
	bv, _ := r.Inspect("seal", 1)
	var newBatch *secretlink.BatchView
	for i := range bv.Batches {
		if bv.Batches[i].BatchID == "new" {
			newBatch = &bv.Batches[i]
		}
	}
	if newBatch == nil || newBatch.Sealed || !newBatch.HasPosition[0] || newBatch.HasPosition[1] {
		t.Fatalf("replacement batch view wrong: %+v (all=%+v)", newBatch, bv.Batches)
	}

	// Complete the replacement batch with its OWN route B share.
	rc = receiveOK(t, r, makeDelivery("seal", 1, "new", secretlink.PositionRouteB, newB, auth))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("replacement completion status=%s want published", rc.Status)
	}
	got := rec.snapshot()
	assertSeqOrder(t, got, []uint64{1})
	assertMessageContent(t, got[0], "seal", "new", 1, msg, auth)

	// The sealed old batch remains recorded as sealed in the final view.
	finalView, _ := r.Inspect("seal", 1)
	var oldSealed bool
	for _, b := range finalView.Batches {
		if b.BatchID == "old" && b.Sealed {
			oldSealed = true
		}
	}
	if !oldSealed {
		t.Fatalf("old sealed batch disappeared from state: %+v", finalView.Batches)
	}
}

func TestSealWithdrawsVerifiedWaitingMessageAndReplacementReleases(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m1 := msgFor(1)
	m2 := msgFor(2)
	oldA, oldB := splitShares(m2, "withdraw/old")
	newA, newB := splitShares(m2, "withdraw/new")
	auth1, auth2 := syntheticMAC(m1), syntheticMAC(m2)

	// Seq 2 old batch fully verified but blocked behind missing seq 1.
	receiveOK(t, r, makeDelivery("w", 2, "old", secretlink.PositionRouteA, oldA, auth2))
	rc := receiveOK(t, r, makeDelivery("w", 2, "old", secretlink.PositionRouteB, oldB, auth2))
	if rc.Status != secretlink.StatusReady {
		t.Fatalf("seq2 old should be ready, got %s", rc.Status)
	}

	// Conflict on seq2 old batch withdraws the ready-but-unpublished message.
	bad := append([]byte(nil), oldA...)
	bad[len(bad)-1] ^= 0x01
	receiveErrIs(t, r, makeDelivery("w", 2, "old", secretlink.PositionRouteA, bad, auth2),
		secretlink.ErrConflictSealed)
	if view, _ := r.Inspect("w", 2); view.Phase != secretlink.PhaseSealed {
		t.Fatalf("seq2 phase=%s want sealed", view.Phase)
	}

	// Replacement batch for seq2 arrives; it verifies and waits for seq1.
	receiveOK(t, r, makeDelivery("w", 2, "new", secretlink.PositionRouteA, newA, auth2))
	rc = receiveOK(t, r, makeDelivery("w", 2, "new", secretlink.PositionRouteB, newB, auth2))
	if rc.Status != secretlink.StatusReady {
		t.Fatalf("replacement seq2 should wait for seq1, got %s", rc.Status)
	}
	if view, _ := r.Inspect("w", 2); view.Phase != secretlink.PhaseReady {
		t.Fatalf("seq2 phase=%s want ready (replacement)", view.Phase)
	}

	// Seq 1 completes; gate releases seq1 then the replacement seq2.
	a1, b1 := splitShares(m1, "withdraw/1")
	receiveOK(t, r, makeDelivery("w", 1, "b1", secretlink.PositionRouteA, a1, auth1))
	rc = receiveOK(t, r, makeDelivery("w", 1, "b1", secretlink.PositionRouteB, b1, auth1))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("seq1 completion status=%s", rc.Status)
	}
	assertSeqOrder(t, rc.Published, []uint64{1, 2})

	got := rec.snapshot()
	assertSeqOrder(t, got, []uint64{1, 2})
	assertMessageContent(t, got[1], "w", "new", 2, m2, auth2)
}

func TestOldSharesCannotBeLentToNewBatch(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m1 := msgFor(1)
	msg2 := msgFor(2)
	oldA, oldB := splitShares(msg2, "lend/old")
	newA, newB := splitShares(msg2, "lend/new")
	auth2 := syntheticMAC(msg2)
	auth1 := syntheticMAC(m1)

	// Old batch for seq 2 completes and verifies but is blocked by missing
	// predecessor seq 1, so it is not yet confirmed.
	receiveOK(t, r, makeDelivery("lend", 2, "old", secretlink.PositionRouteA, oldA, auth2))
	rc := receiveOK(t, r, makeDelivery("lend", 2, "old", secretlink.PositionRouteB, oldB, auth2))
	if rc.Status != secretlink.StatusReady {
		t.Fatalf("old batch seq2 status=%s want ready", rc.Status)
	}

	// A conflicting re-delivery at the old batch's route-B position seals it
	// and withdraws its verified-but-unpublished message.
	badB := append([]byte(nil), oldB...)
	badB[0] ^= 0x01
	receiveErrIs(t, r, makeDelivery("lend", 2, "old", secretlink.PositionRouteB, badB, auth2),
		secretlink.ErrConflictSealed)

	// The replacement batch receives ONLY its route-B share. The sealed old
	// batch still holds a route-A share; the component must never pair across
	// batch keys, so nothing is published and the new batch stays half-filled.
	receiveOK(t, r, makeDelivery("lend", 2, "new", secretlink.PositionRouteB, newB, auth2))
	if got := rec.snapshot(); len(got) != 0 {
		t.Fatalf("cross-batch pairing published: %+v", got)
	}
	view, _ := r.Inspect("lend", 2)
	for _, bv := range view.Batches {
		switch bv.BatchID {
		case "new":
			if bv.HasPosition[0] || !bv.HasPosition[1] || bv.Sealed {
				t.Fatalf("new batch slot state wrong: %+v", bv)
			}
		case "old":
			if !bv.Sealed {
				t.Fatalf("old batch should remain sealed: %+v", bv)
			}
		}
	}

	// Completing the new batch with its OWN route-A share verifies it; it still
	// waits for predecessor seq 1.
	rc = receiveOK(t, r, makeDelivery("lend", 2, "new", secretlink.PositionRouteA, newA, auth2))
	if rc.Status != secretlink.StatusReady {
		t.Fatalf("new batch completion status=%s want ready (blocked by seq1)", rc.Status)
	}

	// Delivering predecessor seq 1 cascades release of [1, 2]; seq 2 must come
	// from the replacement batch with the correct reconstructed bytes.
	a1, b1 := splitShares(m1, "lend/seq1")
	receiveOK(t, r, makeDelivery("lend", 1, "b1", secretlink.PositionRouteA, a1, auth1))
	rc = receiveOK(t, r, makeDelivery("lend", 1, "b1", secretlink.PositionRouteB, b1, auth1))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("seq1 completion status=%s want published", rc.Status)
	}
	got := rec.snapshot()
	assertSeqOrder(t, got, []uint64{1, 2})
	assertMessageContent(t, got[1], "lend", "new", 2, msg2, auth2)

	// Synthetic proof that mixing old and new route shares yields garbage,
	// never the original message — the cross-batch lending path the design
	// forbids is not merely untested but structurally absent.
	if bytes.Equal(xorForTest(oldA, newB), msg2) {
		t.Fatal("cross-batch XOR oldA^newB unexpectedly equals message")
	}
	if bytes.Equal(xorForTest(oldB, newA), msg2) {
		t.Fatal("cross-batch XOR oldB^newA unexpectedly equals message")
	}
}

func xorForTest(a, b []byte) []byte {
	out := make([]byte, len(a))
	for i := range a {
		out[i] = a[i] ^ b[i]
	}
	return out
}

// ---------------------------------------------------------------------------
// 6. Identical repeated bytes are retransmission: idempotent, no republish.
// ---------------------------------------------------------------------------

func TestDuplicateSameBytesIsRetransmission(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	msg := msgFor(1)
	a, b := splitShares(msg, "dup")
	auth := syntheticMAC(msg)

	rc := receiveOK(t, r, makeDelivery("dup", 1, "b", secretlink.PositionRouteA, a, auth))
	if rc.Status != secretlink.StatusAccepted {
		t.Fatalf("first A status=%s", rc.Status)
	}

	// Same bytes at the same position, repeated (even with a different auth
	// tag attached): pure retransmission, no state change.
	rc = receiveOK(t, r, makeDelivery("dup", 1, "b", secretlink.PositionRouteA, a, auth))
	if rc.Status != secretlink.StatusRetransmitted {
		t.Fatalf("duplicate A status=%s want retransmitted", rc.Status)
	}
	rc = receiveOK(t, r, makeDelivery("dup", 1, "b", secretlink.PositionRouteA, a, []byte("different-auth-carried")))
	if rc.Status != secretlink.StatusRetransmitted {
		t.Fatalf("duplicate A with other auth status=%s want retransmitted", rc.Status)
	}

	// Completion happens once.
	rc = receiveOK(t, r, makeDelivery("dup", 1, "b", secretlink.PositionRouteB, b, auth))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("B completion status=%s", rc.Status)
	}
	if len(rec.snapshot()) != 1 {
		t.Fatalf("expected exactly one publication, got %d", len(rec.snapshot()))
	}

	// Replaying either share after confirmation is a terminal no-op error and
	// must not publish a second time.
	rc = receiveErrIs(t, r, makeDelivery("dup", 1, "b", secretlink.PositionRouteA, a, auth),
		secretlink.ErrAlreadyConfirmed)
	if rc.Status != secretlink.StatusAlreadyConfirmed {
		t.Fatalf("post-confirm replay status=%s", rc.Status)
	}
	receiveErrIs(t, r, makeDelivery("dup", 1, "b", secretlink.PositionRouteB, b, auth),
		secretlink.ErrAlreadyConfirmed)
	if len(rec.snapshot()) != 1 {
		t.Fatalf("replay after confirm caused duplicate publication: %+v", rec.snapshot())
	}
}

// ---------------------------------------------------------------------------
// 7. Input validation boundaries.
// ---------------------------------------------------------------------------

func TestDeliveryValidation(t *testing.T) {
	r := newTestReceiver()

	bad := []struct {
		name string
		d    secretlink.Delivery
		want error
	}{
		{"empty stream", secretlink.Delivery{BatchID: "b", Position: secretlink.PositionRouteA, Data: []byte("x")}, secretlink.ErrInvalidStream},
		{"empty batch", secretlink.Delivery{StreamID: "s", Position: secretlink.PositionRouteA, Data: []byte("x")}, secretlink.ErrInvalidBatch},
		{"bad position 2", secretlink.Delivery{StreamID: "s", BatchID: "b", Position: 2, Data: []byte("x")}, secretlink.ErrInvalidPosition},
		{"bad position 255", secretlink.Delivery{StreamID: "s", BatchID: "b", Position: secretlink.Position(255), Data: []byte("x")}, secretlink.ErrInvalidPosition},
		{"empty data", secretlink.Delivery{StreamID: "s", BatchID: "b", Position: secretlink.PositionRouteA}, secretlink.ErrEmptyShare},
	}
	for _, tc := range bad {
		t.Run(tc.name, func(t *testing.T) {
			_, err := r.Receive(tc.d)
			if !errors.Is(err, tc.want) {
				t.Fatalf("err=%v want %v", err, tc.want)
			}
		})
	}

	t.Run("fixed message size enforced", func(t *testing.T) {
		rs := secretlink.New(secretlink.WithMessageVerifier(syntheticVerifier), secretlink.WithMessageSize(16))
		_, err := rs.Receive(makeDelivery("s", 1, "b", secretlink.PositionRouteA, make([]byte, 15), nil))
		if !errors.Is(err, secretlink.ErrLengthMismatch) {
			t.Fatalf("err=%v want ErrLengthMismatch", err)
		}
		// Exactly 16 bytes is accepted at intake (pair may still need B).
		rc := receiveOK(t, rs, makeDelivery("s", 1, "b", secretlink.PositionRouteA, make([]byte, 16), nil))
		if rc.Status != secretlink.StatusAccepted {
			t.Fatalf("status=%s", rc.Status)
		}
	})

	t.Run("unequal share lengths", func(t *testing.T) {
		ru := newTestReceiver()
		receiveOK(t, ru, makeDelivery("s", 1, "b", secretlink.PositionRouteA, []byte("0123456789abcdef"), nil))
		receiveErrIs(t, ru, makeDelivery("s", 1, "b", secretlink.PositionRouteB, []byte("short"), nil),
			secretlink.ErrShareLengthMismatch)
	})
}

// ---------------------------------------------------------------------------
// 8. Subscription lifecycle and defensive copies.
// ---------------------------------------------------------------------------

func TestUnsubscribeStopsDelivery(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	unsub := r.Subscribe(rec.onMessage)
	unsub()
	unsub() // idempotent

	msg := msgFor(1)
	a, b := splitShares(msg, "unsub")
	deliverPairWith(t, r, "s", "b", 1, a, b, syntheticMAC(msg),
		[2]secretlink.Position{secretlink.PositionRouteA, secretlink.PositionRouteB})
	if got := rec.snapshot(); len(got) != 0 {
		t.Fatalf("unsubscribed subscriber received %d messages", len(got))
	}
}

func TestBuffersAreDefensivelyCopied(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	msg := msgFor(1)
	a, b := splitShares(msg, "copy")
	auth := syntheticMAC(msg)

	receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteA, a, auth))
	// Mutate the caller's buffers after the call; stored state must be stable.
	for i := range a {
		a[i] ^= 0xFF
	}
	for i := range auth {
		auth[i] ^= 0xFF
	}

	// Use the original route-B share and the ORIGINAL auth? auth was mutated;
	// recompute a fresh tag over msg to simulate the trusted side value.
	freshAuth := syntheticMAC(msg)
	rc := receiveOK(t, r, makeDelivery("s", 1, "b", secretlink.PositionRouteB, b, freshAuth))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("completion status=%s", rc.Status)
	}
	got := rec.snapshot()
	if len(got) != 1 || !bytes.Equal(got[0].Data, msg) {
		t.Fatalf("reconstructed data wrong after caller mutation: %+v", got)
	}
}

func TestExportedXORHelper(t *testing.T) {
	out, err := secretlink.XOR([]byte{0x01, 0x02}, []byte{0x03, 0x01})
	if err != nil || !bytes.Equal(out, []byte{0x02, 0x03}) {
		t.Fatalf("XOR = %v err=%v", out, err)
	}
	if _, err := secretlink.XOR([]byte{1}, []byte{1, 2}); !errors.Is(err, secretlink.ErrShareLengthMismatch) {
		t.Fatalf("XOR length error=%v", err)
	}
}

// ---------------------------------------------------------------------------
// 9. Concurrency: duplicate same-message deliveries under races publish once;
//    distinct streams all publish exactly once.
// ---------------------------------------------------------------------------

func TestConcurrentDuplicateDeliveriesPublishOnce(t *testing.T) {
	r := newTestReceiver()
	var published int64
	r.Subscribe(func(secretlink.Message) { atomic.AddInt64(&published, 1) })

	msg := msgFor(1)
	a, b := splitShares(msg, "race-same")
	auth := syntheticMAC(msg)

	const goroutines = 64
	var wg sync.WaitGroup
	for g := 0; g < goroutines; g++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			_, _ = r.Receive(makeDelivery("race", 1, "b", secretlink.PositionRouteA, a, auth))
			_, _ = r.Receive(makeDelivery("race", 1, "b", secretlink.PositionRouteB, b, auth))
		}()
	}
	wg.Wait()

	if n := atomic.LoadInt64(&published); n != 1 {
		t.Fatalf("published count=%d want exactly 1 under concurrent duplicates", n)
	}
	if !r.HasPublished("race", 1) {
		t.Fatal("sequence not marked confirmed")
	}
}

func TestConcurrentDistinctStreamsAllPublishOnce(t *testing.T) {
	r := newTestReceiver()
	var published int64
	r.Subscribe(func(secretlink.Message) { atomic.AddInt64(&published, 1) })

	const n = 32
	var wg sync.WaitGroup
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			stream := fmt.Sprintf("stream-%02d", i)
			seq := uint64(i + 1)
			msg := msgFor(seq)
			a, b := splitShares(msg, fmt.Sprintf("race-distinct/%s", stream))
			auth := syntheticMAC(msg)
			_, _ = r.Receive(makeDelivery(stream, 1, "b", secretlink.PositionRouteA, a, auth))
			_, _ = r.Receive(makeDelivery(stream, 1, "b", secretlink.PositionRouteB, b, auth))
		}(i)
	}
	wg.Wait()

	if got := atomic.LoadInt64(&published); got != int64(n) {
		t.Fatalf("published count=%d want %d", got, n)
	}
	for i := 0; i < n; i++ {
		if !r.HasPublished(fmt.Sprintf("stream-%02d", i), 1) {
			t.Fatalf("stream-%02d not published", i)
		}
	}
}

// ---------------------------------------------------------------------------
// 10. Configurable stream start sequence.
// ---------------------------------------------------------------------------

func TestCustomStartSeqGate(t *testing.T) {
	r := newTestReceiver(secretlink.WithStartSeq(10))
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m10 := msgFor(10)
	if len(m10) != 16 {
		t.Fatalf("fixture message length=%d want 16", len(m10))
	}
	a, b := splitShares(m10, "start-seq-10")
	receipts := deliverPairWith(t, r, "start-stream", "b", 10, a, b, syntheticMAC(m10),
		[2]secretlink.Position{secretlink.PositionRouteA, secretlink.PositionRouteB})
	if receipts[1].Status != secretlink.StatusPublished {
		t.Fatalf("seq=10 with start=10 status=%s want published", receipts[1].Status)
	}
	assertSeqOrder(t, rec.snapshot(), []uint64{10})
}
