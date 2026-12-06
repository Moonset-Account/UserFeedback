package channelbinding

import (
	"errors"
	"testing"
)

// syntheticSession builds a deterministic two-party binding exchange whose
// extension fragments are scattered and interleaved across the wire, with a
// retransmitted fragment. Extension acknowledgment completion order is
// flow-control first, ack-window second, even though ack-window fragments
// appear first on the wire.
func syntheticSession(t *testing.T) (events []Event, expected *Context) {
	t.Helper()

	extA := testExtensions()[0] // ext.flow-control, 40 bytes
	extB := testExtensions()[1] // ext.ack-window, 25 bytes
	fragsA, err := SplitExtension(extA, 7)
	if err != nil {
		t.Fatal(err)
	}
	fragsB, err := SplitExtension(extB, 5)
	if err != nil {
		t.Fatal(err)
	}

	var ev []Event
	id := uint64(0)
	nextID := func() uint64 { id++; return id }

	ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindEpoch, Generation: 1})
	ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindNonce, Nonce: testInitNonce})
	ev = append(ev, Event{ID: nextID(), Sender: RoleResponder, Kind: KindNonce, Nonce: testRespNonce})
	ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindChoice,
		Choice: Choice{Key: "version", Value: "local-channel-1"}})
	ev = append(ev, Event{ID: nextID(), Sender: RoleResponder, Kind: KindChoice,
		Choice: Choice{Key: "cipher", Value: "SYNTH-AEAD-256"}})
	ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindChoice,
		Choice: Choice{Key: "hash", Value: "SHA-256"}})

	// Interleaved, out-of-order fragment transport. each entry is (extension, index).
	transportOrder := []struct {
		frags []Fragment
		idx   int
	}{
		{fragsB, 0}, {fragsA, 0},
		{fragsB, 1}, {fragsA, 3},
		{fragsB, 2}, {fragsA, 1},
		{fragsB, 3}, {fragsA, 4},
		{fragsB, 4}, {fragsA, 2},
		{fragsA, 5},
	}
	for _, item := range transportOrder {
		f := item.frags[item.idx]
		ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindFragment, Fragment: f})
	}
	// Retransmission of extA index 2 (identical bytes, new wire event id).
	ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindFragment, Fragment: fragsA[2]})

	// Mutual acknowledgments: extA completes first (responder then initiator),
	// then extB. This joint completion order determines binding extension order.
	ev = append(ev, Event{ID: nextID(), Sender: RoleResponder, Kind: KindAck,
		ExtID: extA.ID, AckRole: RoleResponder})
	ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindAck,
		ExtID: extA.ID, AckRole: RoleInitiator})
	ev = append(ev, Event{ID: nextID(), Sender: RoleResponder, Kind: KindAck,
		ExtID: extB.ID, AckRole: RoleResponder})
	ev = append(ev, Event{ID: nextID(), Sender: RoleInitiator, Kind: KindAck,
		ExtID: extB.ID, AckRole: RoleInitiator})

	expected = mustNewContext(t, 1, []Extension{extA, extB})
	return ev, expected
}

func TestTranscript_OppositeDirectionsRecomputeSameBinding(t *testing.T) {
	events, expected := syntheticSession(t)

	initLog, err := NewTranscript(RoleInitiator, events)
	if err != nil {
		t.Fatalf("NewTranscript(initiator): %v", err)
	}
	respLog, err := NewTranscript(RoleResponder, events)
	if err != nil {
		t.Fatalf("NewTranscript(responder): %v", err)
	}

	// Direction annotations must be mirrors for every wire event.
	for i := range events {
		wantInit := DirRecv
		if events[i].Sender == RoleInitiator {
			wantInit = DirSent
		}
		wantResp := DirRecv
		if events[i].Sender == RoleResponder {
			wantResp = DirSent
		}
		if initLog.Records[i].Dir != wantInit {
			t.Fatalf("initiator record %d dir = %s want %s", events[i].ID, initLog.Records[i].Dir, wantInit)
		}
		if respLog.Records[i].Dir != wantResp {
			t.Fatalf("responder record %d dir = %s want %s", events[i].ID, respLog.Records[i].Dir, wantResp)
		}
		if initLog.Records[i].Dir == respLog.Records[i].Dir {
			t.Fatalf("records for event %d have same direction", events[i].ID)
		}
	}

	if inc := FindFirstInconsistency(initLog, respLog); inc != nil {
		t.Fatalf("expected reconciled transcripts, got first inconsistency: %v", inc)
	}

	rep := VerifyTranscriptPair(initLog, respLog)
	if rep.First != nil {
		t.Fatalf("pair report first inconsistency: %v", rep.First)
	}
	if rep.RecomputeErrA != nil || rep.RecomputeErrB != nil {
		t.Fatalf("replay errors: A=%v B=%v", rep.RecomputeErrA, rep.RecomputeErrB)
	}
	if !rep.BindingEqual {
		t.Fatalf("opposite transcripts recomputed different bindings:\nA=%s\nB=%s", rep.BindingA, rep.BindingB)
	}
	wantDigest := mustBind(t, expected)
	if rep.BindingA != wantDigest || rep.BindingB != wantDigest {
		t.Fatalf("recomputed binding %s/%s does not match expected %s",
			rep.BindingA, rep.BindingB, wantDigest)
	}
	if !rep.ContextA.Equal(expected) || !rep.ContextB.Equal(expected) {
		d := FirstContextDifference(rep.ContextA, expected)
		t.Fatalf("recomputed context differs from expected: %v", d)
	}

	// Extension order must follow mutual acknowledgment completion, not
	// fragment arrival order (extB fragments arrived first).
	if len(rep.ContextA.Extensions) != 2 {
		t.Fatalf("expected 2 bound extensions, got %d", len(rep.ContextA.Extensions))
	}
	if rep.ContextA.Extensions[0].ID != "ext.flow-control" ||
		rep.ContextA.Extensions[1].ID != "ext.ack-window" {
		t.Fatalf("extension order = [%s, %s], want [ext.flow-control, ext.ack-window]",
			rep.ContextA.Extensions[0].ID, rep.ContextA.Extensions[1].ID)
	}
}

func TestTranscript_FirstInconsistencyCases(t *testing.T) {
	baseEvents, _ := syntheticSession(t)

	t.Run("missing event in right log", func(t *testing.T) {
		full, err := NewTranscript(RoleInitiator, baseEvents)
		if err != nil {
			t.Fatal(err)
		}
		subset, err := NewTranscript(RoleResponder, baseEvents[:len(baseEvents)-1])
		if err != nil {
			t.Fatal(err)
		}
		inc := FindFirstInconsistency(full, subset)
		if inc == nil || inc.Code != IncMissingEvent {
			t.Fatalf("expected missing-event, got %+v", inc)
		}
		if inc.EventID != baseEvents[len(baseEvents)-1].ID || inc.Position != len(baseEvents)-1 {
			t.Fatalf("missing item定位 wrong: %+v", inc)
		}
	})

	t.Run("extra event in right log", func(t *testing.T) {
		subset, err := NewTranscript(RoleInitiator, baseEvents[:len(baseEvents)-1])
		if err != nil {
			t.Fatal(err)
		}
		full, err := NewTranscript(RoleResponder, baseEvents)
		if err != nil {
			t.Fatal(err)
		}
		inc := FindFirstInconsistency(subset, full)
		if inc == nil || inc.Code != IncExtraEvent {
			t.Fatalf("expected extra-event, got %+v", inc)
		}
	})

	t.Run("nonce payload tamper", func(t *testing.T) {
		tampered := cloneEvents(baseEvents)
		// Event ID 3 is the responder nonce.
		tampered[2].Nonce[0] ^= 0xFF
		left, err := NewTranscript(RoleInitiator, tampered)
		if err != nil {
			t.Fatal(err)
		}
		right, err := NewTranscript(RoleResponder, baseEvents)
		if err != nil {
			t.Fatal(err)
		}
		inc := FindFirstInconsistency(left, right)
		if inc == nil || inc.Code != IncPayloadMismatch || inc.EventID != 3 {
			t.Fatalf("expected payload-mismatch at event 3, got %+v", inc)
		}
		rep := VerifyTranscriptPair(left, right)
		if rep.BindingEqual {
			t.Fatal("tampered nonce transcripts should recompute different bindings")
		}
	})

	t.Run("choice payload tamper", func(t *testing.T) {
		tampered := cloneEvents(baseEvents)
		// Event ID 5 carries the cipher choice.
		idx := recordEventIndex(baseEvents, 5)
		tampered[idx].Choice.Value = "TAMPERED-SUITE"
		left, _ := NewTranscript(RoleInitiator, tampered)
		right, _ := NewTranscript(RoleResponder, baseEvents)
		inc := FindFirstInconsistency(left, right)
		if inc == nil || inc.Code != IncPayloadMismatch || inc.EventID != 5 {
			t.Fatalf("expected payload-mismatch at event 5, got %+v", inc)
		}
	})

	t.Run("direction annotation flip", func(t *testing.T) {
		left, _ := NewTranscript(RoleInitiator, baseEvents)
		right, _ := NewTranscript(RoleResponder, baseEvents)
		idx := recordIndexByID(t, right, 2) // initiator nonce event: right should be recv
		right.Records[idx].Dir = DirSent    // wrongly annotated as sent
		inc := FindFirstInconsistency(left, right)
		if inc == nil || inc.Code != IncDirectionMismatch || inc.EventID != 2 {
			t.Fatalf("expected direction-mismatch at event 2, got %+v", inc)
		}
		// Direction is viewpoint metadata: replay ignores it, so both logs can
		// still recompute the same binding while the record-level fault is located.
		rep := VerifyTranscriptPair(left, right)
		if !rep.BindingEqual {
			t.Fatal("direction-only annotation fault should not change replay binding")
		}
		if rep.First == nil || rep.First.Code != IncDirectionMismatch {
			t.Fatalf("report should surface direction fault, got %+v", rep.First)
		}
	})

	t.Run("reordered records", func(t *testing.T) {
		reordered := cloneEvents(baseEvents)
		// Swap the two choice events with IDs 4 and 5.
		i4 := recordEventIndex(baseEvents, 4)
		i5 := recordEventIndex(baseEvents, 5)
		reordered[i4], reordered[i5] = reordered[i5], reordered[i4]
		left, _ := NewTranscript(RoleInitiator, baseEvents)
		right, err := NewTranscript(RoleResponder, reordered)
		if err != nil {
			t.Fatal(err)
		}
		inc := FindFirstInconsistency(left, right)
		if inc == nil || inc.Code != IncOrderMismatch {
			t.Fatalf("expected order-mismatch, got %+v", inc)
		}
	})

	t.Run("same recorder role", func(t *testing.T) {
		a, _ := NewTranscript(RoleInitiator, baseEvents)
		b, _ := NewTranscript(RoleInitiator, baseEvents)
		inc := FindFirstInconsistency(a, b)
		if inc == nil || inc.Code != IncSameRecorder {
			t.Fatalf("expected same-recorder-role, got %+v", inc)
		}
	})

	t.Run("nil transcript", func(t *testing.T) {
		a, _ := NewTranscript(RoleInitiator, baseEvents)
		inc := FindFirstInconsistency(a, nil)
		if inc == nil || inc.Code != IncMalformedTranscript {
			t.Fatalf("expected malformed-transcript, got %+v", inc)
		}
	})

	t.Run("comparison orientation both flag divergence", func(t *testing.T) {
		full, _ := NewTranscript(RoleInitiator, baseEvents)
		subset, _ := NewTranscript(RoleResponder, baseEvents[:len(baseEvents)-1])
		if FindFirstInconsistency(full, subset) == nil {
			t.Fatal("forward comparison should find divergence")
		}
		if FindFirstInconsistency(subset, full) == nil {
			t.Fatal("reverse comparison should find divergence")
		}
	})
}

func recordEventIndex(events []Event, id uint64) int {
	for i := range events {
		if events[i].ID == id {
			return i
		}
	}
	return -1
}

func TestTranscript_RecomputeErrors(t *testing.T) {
	epoch := Event{ID: 1, Sender: RoleInitiator, Kind: KindEpoch, Generation: 1}
	initNonceEv := Event{ID: 2, Sender: RoleInitiator, Kind: KindNonce, Nonce: testInitNonce}
	respNonceEv := Event{ID: 3, Sender: RoleResponder, Kind: KindNonce, Nonce: testRespNonce}

	if _, err := RecomputeContext(mustTranscript(t, RoleInitiator, []Event{initNonceEv, respNonceEv})); !errors.Is(err, ErrTranscript) {
		t.Fatalf("missing epoch err = %v", err)
	}
	if _, err := RecomputeContext(mustTranscript(t, RoleInitiator, []Event{epoch, initNonceEv})); !errors.Is(err, ErrTranscript) {
		t.Fatalf("missing responder nonce err = %v", err)
	}
	conflicting := []Event{
		epoch, initNonceEv, respNonceEv,
		{ID: 4, Sender: RoleInitiator, Kind: KindNonce, Nonce: patternBytes(0x99, 32)},
	}
	if _, err := RecomputeContext(mustTranscript(t, RoleInitiator, conflicting)); !errors.Is(err, ErrTranscript) {
		t.Fatalf("conflicting nonce err = %v", err)
	}
	epochConflict := []Event{
		epoch,
		{ID: 9, Sender: RoleInitiator, Kind: KindEpoch, Generation: 2},
		initNonceEv, respNonceEv,
	}
	if _, err := RecomputeContext(mustTranscript(t, RoleInitiator, epochConflict)); !errors.Is(err, ErrTranscript) {
		t.Fatalf("epoch conflict err = %v", err)
	}
	unknownAck := []Event{
		epoch, initNonceEv, respNonceEv,
		{ID: 4, Sender: RoleResponder, Kind: KindAck, ExtID: "ghost-ext", AckRole: RoleResponder},
	}
	if _, err := RecomputeContext(mustTranscript(t, RoleInitiator, unknownAck)); !errors.Is(err, ErrTranscript) {
		t.Fatalf("ack unknown extension err = %v", err)
	}
	ackSenderMismatch := []Event{
		epoch, initNonceEv, respNonceEv,
		{ID: 4, Sender: RoleInitiator, Kind: KindAck, ExtID: "e", AckRole: RoleResponder},
	}
	if _, err := RecomputeContext(mustTranscript(t, RoleInitiator, ackSenderMismatch)); !errors.Is(err, ErrTranscript) {
		t.Fatalf("ack sender mismatch err = %v", err)
	}
	if _, err := RecomputeContext(nil); !errors.Is(err, ErrTranscript) {
		t.Fatalf("nil transcript err = %v", err)
	}
}

func TestTranscript_UnackedExtensionExcludedFromBinding(t *testing.T) {
	events, expected := syntheticSession(t)
	// Drop the final initiator ack for ext.ack-window: extB now has only the
	// responder ack and must be excluded; extA stays fully approved.
	filtered := make([]Event, 0, len(events))
	for _, e := range events {
		if e.Kind == KindAck && e.ExtID == "ext.ack-window" && e.AckRole == RoleInitiator {
			continue
		}
		filtered = append(filtered, e)
	}
	tr := mustTranscript(t, RoleResponder, filtered)
	ctx, err := RecomputeContext(tr)
	if err != nil {
		t.Fatalf("recompute with pending extension: %v", err)
	}
	if len(ctx.Extensions) != 1 || ctx.Extensions[0].ID != "ext.flow-control" {
		t.Fatalf("unacked extension should be excluded, got %+v", ctx.Extensions)
	}
	want := mustNewContext(t, 1, []Extension{expected.Extensions[0]})
	if mustBind(t, ctx) != mustBind(t, want) {
		t.Fatal("binding should cover only mutually acknowledged extensions")
	}
}

func TestFirstContextDifference_LocatesFirstField(t *testing.T) {
	base := mustNewContext(t, 1, testExtensions())

	cases := []struct {
		name string
		mut  func(*Context)
		path string
	}{
		{"generation", func(c *Context) { c.Generation = 2 }, "generation"},
		{"nonce", func(c *Context) { c.Parties[1].Nonce[0] ^= 1 }, "parties[responder].nonce"},
		{"choice value", func(c *Context) {
			// Sorted keys: cipher(0), hash(1), version(2).
			c.Selection.Choices[1].Value = "other"
		}, "selection.choices[1].value"},
		{"extension order", func(c *Context) {
			c.Extensions[0], c.Extensions[1] = c.Extensions[1], c.Extensions[0]
		}, "extensions[0].id"},
		{"extension data", func(c *Context) { c.Extensions[0].Data[0] ^= 1 }, "extensions[0].data"},
		{"extension count", func(c *Context) { c.Extensions = c.Extensions[:1] }, "extensions"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			other := base.Clone()
			tc.mut(other)
			diff := FirstContextDifference(base, other)
			if diff == nil {
				t.Fatalf("expected difference at %s", tc.path)
			}
			if diff.Path != tc.path {
				t.Fatalf("path = %q, want %q (detail: %s)", diff.Path, tc.path, diff.Detail)
			}
		})
	}

	if d := FirstContextDifference(base, base.Clone()); d != nil {
		t.Fatalf("equal contexts reported difference: %v", d)
	}
	if d := FirstContextDifference(nil, base); d == nil || d.Path != "$" {
		t.Fatalf("nil side difference wrong: %+v", d)
	}
}

func mustTranscript(t *testing.T, recorder Role, events []Event) *Transcript {
	t.Helper()
	tr, err := NewTranscript(recorder, events)
	if err != nil {
		t.Fatalf("NewTranscript: %v", err)
	}
	return tr
}
