package secretlink_test

import (
	"bytes"
	"errors"
	"testing"

	"secretlink"
)

// TestReloadConfirmedMessagesNotRepublished is the core power-loss requirement:
// state exported after confirmation is reloaded into a fresh Receiver, and
// replaying the same deliveries never produces a second publication.
func TestReloadConfirmedMessagesNotRepublished(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	// Two contiguous confirmed messages on one stream, each with its batch.
	type fixture struct {
		seq   uint64
		batch string
		msg   []byte
		a, b  []byte
		auth  []byte
	}
	fixtures := make([]fixture, 0, 2)
	for _, seq := range []uint64{1, 2} {
		msg := msgFor(seq)
		a, b := splitShares(msg, "reload-confirmed")
		auth := syntheticMAC(msg)
		batch := "batch-" + string(rune('0'+seq))
		deliverPairWith(t, r, "persist-stream", batch, seq, a, b, auth,
			[2]secretlink.Position{secretlink.PositionRouteA, secretlink.PositionRouteB})
		fixtures = append(fixtures, fixture{seq: seq, batch: batch, msg: msg, a: a, b: b, auth: auth})
	}
	before := rec.snapshot()
	assertSeqOrder(t, before, []uint64{1, 2})

	// Export before the (simulated) power loss.
	jsonData, err := r.ExportJSON()
	if err != nil {
		t.Fatalf("ExportJSON: %v", err)
	}
	snap := r.ExportSnapshot()

	// Restart: a brand-new Receiver with a fresh subscriber loads the JSON state.
	r2 := newTestReceiver()
	rec2 := &recorder{}
	r2.Subscribe(rec2.onMessage)
	if err := r2.LoadJSON(jsonData); err != nil {
		t.Fatalf("LoadJSON: %v", err)
	}
	if got := rec2.snapshot(); len(got) != 0 {
		t.Fatalf("reload republished confirmed messages immediately: %+v", got)
	}
	for _, f := range fixtures {
		if !r2.HasPublished("persist-stream", f.seq) {
			t.Fatalf("seq %d not restored as confirmed", f.seq)
		}
	}

	// Replay every original share delivery against the reloaded Receiver.
	for _, f := range fixtures {
		for _, pos := range []secretlink.Position{secretlink.PositionRouteA, secretlink.PositionRouteB} {
			data := f.a
			if pos == secretlink.PositionRouteB {
				data = f.b
			}
			rc, err := r2.Receive(makeDelivery("persist-stream", f.seq, f.batch, pos, data, f.auth))
			if !errors.Is(err, secretlink.ErrAlreadyConfirmed) {
				t.Fatalf("replay seq=%d pos=%d err=%v want ErrAlreadyConfirmed", f.seq, pos, err)
			}
			if rc.Status != secretlink.StatusAlreadyConfirmed {
				t.Fatalf("replay seq=%d status=%s", f.seq, rc.Status)
			}
		}
	}
	if got := rec2.snapshot(); len(got) != 0 {
		t.Fatalf("replay after reload published duplicates: %+v", got)
	}

	// The structured snapshot path has the same dedup guarantee.
	r3 := newTestReceiver()
	rec3 := &recorder{}
	r3.Subscribe(rec3.onMessage)
	if err := r3.LoadSnapshot(snap); err != nil {
		t.Fatalf("LoadSnapshot: %v", err)
	}
	f := fixtures[0]
	receiveErrIs(t, r3, makeDelivery("persist-stream", f.seq, f.batch, secretlink.PositionRouteA, f.a, f.auth),
		secretlink.ErrAlreadyConfirmed)
	if got := rec3.snapshot(); len(got) != 0 {
		t.Fatalf("snapshot reload republished: %+v", got)
	}

	// The original Receiver also still counts exactly one publication each.
	if got := rec.snapshot(); len(got) != 2 {
		t.Fatalf("original receiver subscriber count=%d want 2", len(got))
	}
}

// TestReloadPendingVerifiedMessageResumesOrdering verifies that a verified
// message waiting behind a missing predecessor survives export/reload and is
// released in order once the predecessor arrives after restart.
func TestReloadPendingVerifiedMessageResumesOrdering(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	m2 := msgFor(2)
	a2, b2 := splitShares(m2, "reload-pending/2")
	auth2 := syntheticMAC(m2)
	receiveOK(t, r, makeDelivery("resume", 2, "b2", secretlink.PositionRouteA, a2, auth2))
	rc := receiveOK(t, r, makeDelivery("resume", 2, "b2", secretlink.PositionRouteB, b2, auth2))
	if rc.Status != secretlink.StatusReady {
		t.Fatalf("pre-reload seq2 status=%s want ready", rc.Status)
	}

	data, err := r.ExportJSON()
	if err != nil {
		t.Fatal(err)
	}

	r2 := newTestReceiver()
	rec2 := &recorder{}
	r2.Subscribe(rec2.onMessage)
	if err := r2.LoadJSON(data); err != nil {
		t.Fatalf("LoadJSON: %v", err)
	}
	if got := rec2.snapshot(); len(got) != 0 {
		t.Fatalf("restored pending message was published without predecessor: %+v", got)
	}
	if view, ok := r2.Inspect("resume", 2); !ok || view.Phase != secretlink.PhaseReady {
		t.Fatalf("restored seq2 view=%+v ok=%v want ready", view, ok)
	}

	// After restart, predecessor seq 1 arrives and the restored seq2 cascades.
	m1 := msgFor(1)
	a1, b1 := splitShares(m1, "reload-pending/1")
	auth1 := syntheticMAC(m1)
	receiveOK(t, r2, makeDelivery("resume", 1, "b1", secretlink.PositionRouteA, a1, auth1))
	rc = receiveOK(t, r2, makeDelivery("resume", 1, "b1", secretlink.PositionRouteB, b1, auth1))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("post-reload seq1 completion status=%s", rc.Status)
	}
	assertSeqOrder(t, rc.Published, []uint64{1, 2})

	got := rec2.snapshot()
	assertSeqOrder(t, got, []uint64{1, 2})
	assertMessageContent(t, got[0], "resume", "b1", 1, m1, auth1)
	assertMessageContent(t, got[1], "resume", "b2", 2, m2, auth2)

	// Replaying restored seq2 after release must not duplicate.
	receiveErrIs(t, r2, makeDelivery("resume", 2, "b2", secretlink.PositionRouteB, b2, auth2),
		secretlink.ErrAlreadyConfirmed)
	if len(rec2.snapshot()) != 2 {
		t.Fatalf("post-release replay changed publication count: %+v", rec2.snapshot())
	}
}

// TestReloadPreservesSealedBatch verifies the seal/quarantine state survives
// reload: the sealed old batch stays frozen and a fresh replacement batch can
// still complete.
func TestReloadPreservesSealedBatch(t *testing.T) {
	r := newTestReceiver()
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	msg := msgFor(1)
	oldA, oldB := splitShares(msg, "reload-seal/old")
	newA, newB := splitShares(msg, "reload-seal/new")
	auth := syntheticMAC(msg)

	receiveOK(t, r, makeDelivery("seal-reload", 1, "old", secretlink.PositionRouteA, oldA, auth))
	bad := append([]byte(nil), oldA...)
	bad[0] ^= 0x02
	receiveErrIs(t, r, makeDelivery("seal-reload", 1, "old", secretlink.PositionRouteA, bad, auth),
		secretlink.ErrConflictSealed)
	// Old route B would have been the completing share; the batch is sealed so
	// it must be rejected.
	receiveErrIs(t, r, makeDelivery("seal-reload", 1, "old", secretlink.PositionRouteB, oldB, auth),
		secretlink.ErrBatchSealed)

	data, err := r.ExportJSON()
	if err != nil {
		t.Fatal(err)
	}

	r2 := newTestReceiver()
	rec2 := &recorder{}
	r2.Subscribe(rec2.onMessage)
	if err := r2.LoadJSON(data); err != nil {
		t.Fatal(err)
	}

	// Sealed state restored: touching the old batch still fails closed.
	receiveErrIs(t, r2, makeDelivery("seal-reload", 1, "old", secretlink.PositionRouteA, oldA, auth),
		secretlink.ErrBatchSealed)
	view, _ := r2.Inspect("seal-reload", 1)
	var oldSealed bool
	for _, bv := range view.Batches {
		if bv.BatchID == "old" && bv.Sealed {
			oldSealed = true
		}
	}
	if !oldSealed {
		t.Fatalf("sealed batch not restored: %+v", view.Batches)
	}

	// Replacement batch under a new code completes and publishes exactly once.
	rc := receiveOK(t, r2, makeDelivery("seal-reload", 1, "new", secretlink.PositionRouteA, newA, auth))
	if rc.Status != secretlink.StatusAccepted {
		t.Fatalf("new A status=%s", rc.Status)
	}
	rc = receiveOK(t, r2, makeDelivery("seal-reload", 1, "new", secretlink.PositionRouteB, newB, auth))
	if rc.Status != secretlink.StatusPublished {
		t.Fatalf("replacement status=%s want published", rc.Status)
	}
	got := rec2.snapshot()
	if len(got) != 1 || !bytes.Equal(got[0].Data, msg) || got[0].BatchID != "new" {
		t.Fatalf("post-reload replacement publication wrong: %+v", got)
	}
}

func TestLoadSnapshotValidation(t *testing.T) {
	r := newTestReceiver()

	if err := r.LoadSnapshot(nil); !errors.Is(err, secretlink.ErrNilSnapshot) {
		t.Fatalf("nil snapshot err=%v want ErrNilSnapshot", err)
	}
	bad := &secretlink.Snapshot{Version: 42}
	if err := r.LoadSnapshot(bad); !errors.Is(err, secretlink.ErrSnapshotVersion) {
		t.Fatalf("bad version err=%v want ErrSnapshotVersion", err)
	}
	if err := r.LoadJSON([]byte("{not-json")); err == nil {
		t.Fatal("invalid JSON should fail")
	}
	// A valid empty snapshot loads cleanly.
	if err := r.LoadJSON([]byte(`{"version":1,"streams":{}}`)); err != nil {
		t.Fatalf("empty snapshot load: %v", err)
	}
}

// TestReloadSkippedSequenceStaysSkipped ensures a signed skip is durable and
// a late delivery for the skipped sequence never becomes a publication.
func TestReloadSkippedSequenceStaysSkipped(t *testing.T) {
	r := newTestReceiver(secretlink.WithSkipVerifier(syntheticSkipVerifier))
	rec := &recorder{}
	r.Subscribe(rec.onMessage)

	// Skip seq 1 on stream "sk".
	if _, err := r.Skip(secretlink.SkipRequest{
		StreamID: "sk", Seq: 1, Proof: syntheticSkipProof("sk", 1),
	}); err != nil {
		t.Fatal(err)
	}
	data, err := r.ExportJSON()
	if err != nil {
		t.Fatal(err)
	}

	r2 := newTestReceiver(secretlink.WithSkipVerifier(syntheticSkipVerifier))
	rec2 := &recorder{}
	r2.Subscribe(rec2.onMessage)
	if err := r2.LoadJSON(data); err != nil {
		t.Fatal(err)
	}
	if view, _ := r2.Inspect("sk", 1); view.Phase != secretlink.PhaseSkipped {
		t.Fatalf("restored skip phase=%s want skipped", view.Phase)
	}

	// A late pair for the skipped seq 1 must not publish and is classified
	// as skipped on intake.
	msg := msgFor(1)
	a, b := splitShares(msg, "reload-skip-late")
	auth := syntheticMAC(msg)
	rc := receiveOK(t, r2, makeDelivery("sk", 1, "late", secretlink.PositionRouteA, a, auth))
	if rc.Status != secretlink.StatusSkipped {
		t.Fatalf("late share for skipped seq status=%s want skipped", rc.Status)
	}
	rc = receiveOK(t, r2, makeDelivery("sk", 1, "late", secretlink.PositionRouteB, b, auth))
	if rc.Status != secretlink.StatusSkipped {
		t.Fatalf("late share for skipped seq status=%s want skipped", rc.Status)
	}
	if got := rec2.snapshot(); len(got) != 0 {
		t.Fatalf("late delivery to skipped sequence published: %+v", got)
	}
}
