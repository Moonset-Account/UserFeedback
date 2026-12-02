package sigcard

import (
	"crypto/ed25519"
	"errors"
	"sync"
	"testing"
	"time"
)

func mustMessageDigest(t *testing.T, fields FieldSet) string {
	t.Helper()
	digest, _, err := MessageDigest(fields)
	if err != nil {
		t.Fatalf("MessageDigest() error = %v", err)
	}
	return digest
}

func mustFeedSegment(t *testing.T, card *Card, channel Channel, number int, value string) FeedResult {
	t.Helper()
	result, err := card.FeedSegment(channel, Segment{Number: number, Value: value})
	if err != nil {
		t.Fatalf("FeedSegment(%q, segment %d) unexpected error: %v", channel, number, err)
	}
	return result
}

func feedAllSegments(t *testing.T, card *Card, channel Channel, fields FieldSet) *Display {
	t.Helper()
	values := []string{fields.Payee, fields.Amount, fields.Currency}
	var last FeedResult
	for number, value := range values {
		last = mustFeedSegment(t, card, channel, number+1, value)
	}
	if !last.Complete || last.Display == nil {
		t.Fatalf("channel %q did not complete after all segments: %+v", channel, last)
	}
	return last.Display
}

func requireRejection(t *testing.T, err error, code string, sentinel error, wantCode DisplayCode) *Rejection {
	t.Helper()
	if err == nil {
		t.Fatalf("expected rejection code %q, got nil error", code)
	}

	var rejection *Rejection
	if !errors.As(err, &rejection) {
		t.Fatalf("expected *Rejection with code %q, got %T: %v", code, err, err)
	}
	if rejection.Code != code {
		t.Fatalf("rejection code = %q, want %q (error: %v)", rejection.Code, code, err)
	}
	if sentinel != nil && !errors.Is(err, sentinel) {
		t.Fatalf("error %v does not wrap %v", err, sentinel)
	}
	if wantCode != "" && rejection.DisplayCode != wantCode {
		t.Fatalf("rejection display code = %q, want %q", rejection.DisplayCode, wantCode)
	}
	return rejection
}

func TestPromptScenarioInterleavingSwitchStaleConfirmationAndRemoval(t *testing.T) {
	t.Parallel()

	jia := FieldSet{
		Payee:    "星河支付商户",
		Amount:   "1280.50",
		Currency: "CNY",
	}
	yi := FieldSet{
		Payee:    "Nordic Vendor AB",
		Amount:   "99.99",
		Currency: "EUR",
	}
	jiaDigest := mustMessageDigest(t, jia)
	yiDigest := mustMessageDigest(t, yi)

	fixedTime := time.Date(2026, 12, 3, 8, 30, 0, 0, time.UTC)
	card := NewCard(WithClock(func() time.Time { return fixedTime }))

	// Interleave the first two fields of both channels before either completes.
	firstJiaPart := mustFeedSegment(t, card, ChannelJia, SegmentPayee, jia.Payee)
	if firstJiaPart.Complete || firstJiaPart.Display != nil {
		t.Fatalf("payee segment must not complete instruction: %+v", firstJiaPart)
	}
	mustFeedSegment(t, card, ChannelYi, SegmentPayee, yi.Payee)
	mustFeedSegment(t, card, ChannelJia, SegmentAmount, jia.Amount)
	mustFeedSegment(t, card, ChannelYi, SegmentAmount, yi.Amount)

	// Jia's currency arrives last and activates the shared screen.
	jiaFinal := mustFeedSegment(t, card, ChannelJia, SegmentCurrency, jia.Currency)
	if !jiaFinal.Complete || jiaFinal.Display == nil {
		t.Fatalf("Jia final segment did not activate display: %+v", jiaFinal)
	}
	firstJiaDisplay := jiaFinal.Display
	if firstJiaDisplay.Code != DisplayCode("甲-0001") {
		t.Fatalf("first Jia code = %q, want 甲-0001", firstJiaDisplay.Code)
	}
	if firstJiaDisplay.Activation != 1 || firstJiaDisplay.Channel != ChannelJia {
		t.Fatalf("unexpected first Jia display: %+v", firstJiaDisplay)
	}
	if firstJiaDisplay.Digest != jiaDigest || firstJiaDisplay.Fields != jia {
		t.Fatalf("first Jia display did not bind complete message: %+v", firstJiaDisplay)
	}
	active, ok := card.ActiveDisplay()
	if !ok || active.Code != firstJiaDisplay.Code {
		t.Fatalf("shared screen = %+v, ok=%v; want first Jia display", active, ok)
	}

	// Identical retransmission can be absorbed after completion without making
	// another display or changing the shared screen.
	duplicateJia := mustFeedSegment(t, card, ChannelJia, SegmentPayee, jia.Payee)
	if !duplicateJia.Accepted || !duplicateJia.Duplicate || !duplicateJia.Complete {
		t.Fatalf("identical retransmission result wrong: %+v", duplicateJia)
	}
	if duplicateJia.Display.Code != firstJiaDisplay.Code {
		t.Fatalf("retransmission changed display code to %q", duplicateJia.Display.Code)
	}
	active, ok = card.ActiveDisplay()
	if !ok || active.Code != firstJiaDisplay.Code {
		t.Fatalf("retransmission unexpectedly changed shared screen: %+v", active)
	}

	// Yi's final segment now presents Yi on the shared screen.
	yiFinal := mustFeedSegment(t, card, ChannelYi, SegmentCurrency, yi.Currency)
	firstYiDisplay := yiFinal.Display
	if firstYiDisplay.Code != DisplayCode("乙-0001") {
		t.Fatalf("first Yi code = %q, want 乙-0001", firstYiDisplay.Code)
	}
	active, ok = card.ActiveDisplay()
	if !ok || active.Channel != ChannelYi || active.Code != firstYiDisplay.Code {
		t.Fatalf("shared screen did not switch to Yi: %+v, ok=%v", active, ok)
	}
	explicitYiSwitch, err := card.SwitchChannel(ChannelYi)
	if err != nil {
		t.Fatalf("SwitchChannel(Yi) while Yi is active error = %v", err)
	}
	if explicitYiSwitch.Code != firstYiDisplay.Code {
		t.Fatalf("switching to already-active Yi rotated code: got %q want %q", explicitYiSwitch.Code, firstYiDisplay.Code)
	}

	// Returning to Jia presents the same complete message under a fresh code.
	currentJiaDisplay, err := card.SwitchChannel(ChannelJia)
	if err != nil {
		t.Fatalf("SwitchChannel(Jia) error = %v", err)
	}
	if currentJiaDisplay.Code == firstJiaDisplay.Code {
		t.Fatal("returning to Jia reused the first display code")
	}
	if currentJiaDisplay.Code != DisplayCode("甲-0002") || currentJiaDisplay.Activation != 2 {
		t.Fatalf("current Jia display = %+v, want 甲-0002 activation 2", currentJiaDisplay)
	}
	if currentJiaDisplay.Digest != jiaDigest {
		t.Fatalf("returned Jia digest = %s, want %s", currentJiaDisplay.Digest, jiaDigest)
	}
	active, ok = card.ActiveDisplay()
	if !ok || active.Code != currentJiaDisplay.Code {
		t.Fatalf("shared screen = %+v; want current Jia code", active)
	}

	// The delayed event for the first Jia display is an old confirmation and
	// must be rejected as stale, not accepted against the new screen code.
	staleReceipt, err := card.SubmitConfirmation(ConfirmationEvent{
		ID:   "first-jia-display-event",
		Code: firstJiaDisplay.Code,
	})
	if staleReceipt.ID != "" {
		t.Fatalf("stale confirmation produced receipt: %+v", staleReceipt)
	}
	staleRejection := requireRejection(t, err, ReasonStaleDisplayCode, ErrStaleDisplayCode, firstJiaDisplay.Code)
	if staleRejection.Channel != ChannelJia || staleRejection.EventID != "first-jia-display-event" {
		t.Fatalf("stale rejection metadata wrong: %+v", staleRejection)
	}
	if receipts := card.Receipts(); len(receipts) != 0 {
		t.Fatalf("stale event created receipts: %+v", receipts)
	}

	// A new confirmation key press targets the code currently shown and signs
	// Jia's complete message.
	jiaReceipt, err := card.ConfirmCurrent()
	if err != nil {
		t.Fatalf("ConfirmCurrent() error = %v", err)
	}
	if jiaReceipt.Channel != ChannelJia {
		t.Fatalf("receipt channel = %q, want %q", jiaReceipt.Channel, ChannelJia)
	}
	if jiaReceipt.DisplayCode != currentJiaDisplay.Code {
		t.Fatalf("receipt display code = %q, want %q", jiaReceipt.DisplayCode, currentJiaDisplay.Code)
	}
	if jiaReceipt.MessageDigest != jiaDigest {
		t.Fatalf("receipt digest = %s, want %s", jiaReceipt.MessageDigest, jiaDigest)
	}
	if jiaReceipt.Fields != jia {
		t.Fatalf("receipt fields = %+v, want %+v", jiaReceipt.Fields, jia)
	}
	if jiaReceipt.Algorithm != "Ed25519" || len(jiaReceipt.Signature) == 0 {
		t.Fatalf("receipt missing algorithm/signature: %+v", jiaReceipt)
	}
	if !jiaReceipt.Verify(card.PublicKey()) {
		t.Fatal("jia receipt signature does not verify with card public key")
	}
	if !card.VerifyReceipt(jiaReceipt) {
		t.Fatal("card.VerifyReceipt rejected its own receipt")
	}
	if jiaReceipt.SignedAt != fixedTime {
		t.Fatalf("SignedAt = %v, want deterministic clock time %v", jiaReceipt.SignedAt, fixedTime)
	}
	if receipts := card.Receipts(); len(receipts) != 1 || receipts[0].ID != jiaReceipt.ID {
		t.Fatalf("receipt store mismatch: %+v", receipts)
	}

	// Replaying the consumed current code is a distinct old-confirmation
	// rejection.
	_, err = card.ConfirmCurrent()
	consumedRejection := requireRejection(t, err, ReasonConfirmationConsumed, ErrConfirmationConsumed, currentJiaDisplay.Code)
	_, err = card.SubmitConfirmation(ConfirmationEvent{Code: currentJiaDisplay.Code})
	requireRejection(t, err, ReasonConfirmationConsumed, ErrConfirmationConsumed, currentJiaDisplay.Code)

	// Switching to Yi and confirming its new presentation proves the other
	// channel's complete message is independently signable.
	currentYiDisplay, err := card.SwitchChannel(ChannelYi)
	if err != nil {
		t.Fatalf("SwitchChannel(Yi) error = %v", err)
	}
	if currentYiDisplay.Code != DisplayCode("乙-0002") {
		t.Fatalf("current Yi code = %q, want 乙-0002", currentYiDisplay.Code)
	}
	yiReceipt, err := card.ConfirmCurrent()
	if err != nil {
		t.Fatalf("Yi ConfirmCurrent() error = %v", err)
	}
	if yiReceipt.Channel != ChannelYi || yiReceipt.DisplayCode != currentYiDisplay.Code || yiReceipt.MessageDigest != yiDigest {
		t.Fatalf("Yi receipt binding wrong: %+v", yiReceipt)
	}
	if !yiReceipt.Verify(card.PublicKey()) {
		t.Fatal("yi receipt signature does not verify")
	}

	// Create an unprocessed event for a fresh Jia presentation, leave it in the
	// queue, then remove the card.
	leftoverJiaDisplay, err := card.SwitchChannel(ChannelJia)
	if err != nil {
		t.Fatalf("SwitchChannel(Jia) before removal error = %v", err)
	}
	if leftoverJiaDisplay.Code != DisplayCode("甲-0003") {
		t.Fatalf("leftover Jia code = %q, want 甲-0003", leftoverJiaDisplay.Code)
	}
	leftoverEvent := ConfirmationEvent{
		ID:   "leftover-before-removal",
		Code: leftoverJiaDisplay.Code,
	}
	if err := card.EnqueueConfirmation(leftoverEvent); err != nil {
		t.Fatalf("EnqueueConfirmation() error = %v", err)
	}
	if pending := card.PendingConfirmationEvents(); len(pending) != 1 || pending[0].ID != leftoverEvent.ID {
		t.Fatalf("pending queue = %+v", pending)
	}

	card.RemoveCard()
	if !card.IsRemoved() {
		t.Fatal("IsRemoved() = false after RemoveCard()")
	}

	// Direct delivery after removal has a dedicated rejection class.
	_, err = card.SubmitConfirmation(ConfirmationEvent{
		ID:   "direct-after-removal",
		Code: leftoverJiaDisplay.Code,
	})
	removedRejection := requireRejection(t, err, ReasonCardRemoved, ErrCardRemoved, leftoverJiaDisplay.Code)

	// The event left queued before removal is drained after removal and gets
	// the same distinguishable card-removed result.
	results := card.DrainConfirmations()
	if len(results) != 1 {
		t.Fatalf("DrainConfirmations() returned %d results, want 1: %+v", len(results), results)
	}
	drained := results[0]
	if drained.EventID != leftoverEvent.ID || drained.Receipt != nil || drained.Rejection == nil {
		t.Fatalf("unexpected drained result: %+v", drained)
	}
	if drained.Rejection.Code != ReasonCardRemoved || !errors.Is(drained.Rejection, ErrCardRemoved) {
		t.Fatalf("drained leftover rejection = %+v", drained.Rejection)
	}

	// Segment and queue operations after removal are also card-removed.
	_, err = card.FeedSegment(ChannelYi, Segment{Number: SegmentCurrency, Value: yi.Currency})
	requireRejection(t, err, ReasonCardRemoved, ErrCardRemoved, "")
	if err := card.EnqueueConfirmation(ConfirmationEvent{Code: leftoverJiaDisplay.Code}); !errors.Is(err, ErrCardRemoved) {
		t.Fatalf("enqueue after removal error = %v, want ErrCardRemoved", err)
	}

	// The three required failure outcomes have stable, distinct codes.
	if staleRejection.Code == consumedRejection.Code ||
		consumedRejection.Code == removedRejection.Code ||
		staleRejection.Code == removedRejection.Code {
		t.Fatalf("rejection codes are not distinguishable: stale=%q consumed=%q removed=%q",
			staleRejection.Code, consumedRejection.Code, removedRejection.Code)
	}
}

func TestSegmentConflictInvalidatesInputAndKeepsOtherChannelUsable(t *testing.T) {
	t.Parallel()

	card := NewCard()
	jia := FieldSet{Payee: "甲收款方", Amount: "10.00", Currency: "CNY"}
	yi := FieldSet{Payee: "B Business", Amount: "20.00", Currency: "USD"}

	mustFeedSegment(t, card, ChannelA, SegmentPayee, jia.Payee)
	mustFeedSegment(t, card, ChannelA, SegmentAmount, jia.Amount)

	// Identical retransmission of an already received segment continues assembly.
	duplicate, err := card.FeedSegment(ChannelA, Segment{Number: SegmentAmount, Value: jia.Amount})
	if err != nil {
		t.Fatalf("identical retransmission error = %v", err)
	}
	if !duplicate.Duplicate || duplicate.Complete {
		t.Fatalf("duplicate middle segment result wrong: %+v", duplicate)
	}

	// Same number, different bytes invalidates the current A instruction.
	_, err = card.FeedSegment(ChannelA, Segment{Number: SegmentAmount, Value: "10.01"})
	conflict := requireRejection(t, err, ReasonSegmentConflict, ErrSegmentConflict, "")
	if conflict.Channel != ChannelA {
		t.Fatalf("conflict channel = %q, want A", conflict.Channel)
	}
	if _, ok := card.ActiveDisplay(); ok {
		t.Fatal("conflict before completion must not leave a display")
	}

	// Further segments on the invalidated assembly are rejected until reset.
	_, err = card.FeedSegment(ChannelA, Segment{Number: SegmentCurrency, Value: jia.Currency})
	requireRejection(t, err, ReasonInputInvalidated, ErrInputInvalidated, "")

	// Channel B has independent state and can complete while A is invalid.
	yiDisplay := feedAllSegments(t, card, ChannelB, yi)
	if yiDisplay.Code != DisplayCode("B-0001") {
		t.Fatalf("B display code = %q, want B-0001", yiDisplay.Code)
	}
	active, ok := card.ActiveDisplay()
	if !ok || active.Channel != ChannelB {
		t.Fatalf("B should own screen during A failure: %+v ok=%v", active, ok)
	}

	// Reset A and start a clean instruction.
	if err := card.ResetChannel(ChannelA); err != nil {
		t.Fatalf("ResetChannel(A) error = %v", err)
	}
	aDisplay := feedAllSegments(t, card, ChannelA, jia)
	if aDisplay.Code != DisplayCode("A-0001") {
		t.Fatalf("reset A display code = %q, want A-0001", aDisplay.Code)
	}
	active, ok = card.ActiveDisplay()
	if !ok || active.Code != aDisplay.Code {
		t.Fatalf("reset A should activate its display: %+v", active)
	}

	// A contradictory retransmission after display invalidates the shown input
	// and clears the shared screen.
	duplicateAfterComplete := mustFeedSegment(t, card, ChannelA, SegmentPayee, jia.Payee)
	if !duplicateAfterComplete.Duplicate || duplicateAfterComplete.Display.Code != aDisplay.Code {
		t.Fatalf("completed duplicate result wrong: %+v", duplicateAfterComplete)
	}
	_, err = card.FeedSegment(ChannelA, Segment{Number: SegmentAmount, Value: "999.99"})
	requireRejection(t, err, ReasonSegmentConflict, ErrSegmentConflict, "")
	if _, ok := card.ActiveDisplay(); ok {
		t.Fatal("conflicting segment after display should clear shared screen")
	}

	// B's completed instruction remains available and signable.
	bCurrent, err := card.SwitchChannel(ChannelB)
	if err != nil {
		t.Fatalf("SwitchChannel(B) after A conflict error = %v", err)
	}
	if bCurrent.Code != DisplayCode("B-0002") {
		t.Fatalf("B re-presentation code = %q, want B-0002", bCurrent.Code)
	}
	receipt, err := card.ConfirmCurrent()
	if err != nil {
		t.Fatalf("B confirmation after A conflict error = %v", err)
	}
	if receipt.MessageDigest != mustMessageDigest(t, yi) || receipt.Channel != ChannelB {
		t.Fatalf("B receipt binding wrong: %+v", receipt)
	}
	if !receipt.Verify(card.PublicKey()) {
		t.Fatal("B receipt signature verification failed")
	}
}

func TestWireDeliveryRetransmissionAndMalformedFrame(t *testing.T) {
	t.Parallel()

	card := NewCard()
	fields := FieldSet{Payee: "Wire Payee", Amount: "5.00", Currency: "EUR"}
	values := []string{fields.Payee, fields.Amount, fields.Currency}

	var final *FeedResult
	for number, value := range values {
		frame, err := EncodeSegment(Segment{Number: number + 1, Value: value})
		if err != nil {
			t.Fatalf("EncodeSegment() error = %v", err)
		}
		result, err := card.FeedWire(ChannelA, frame)
		if err != nil {
			t.Fatalf("FeedWire(segment %d) error = %v", number+1, err)
		}
		final = &result
	}
	if final == nil || !final.Complete || final.Display == nil {
		t.Fatalf("wire delivery did not complete: %+v", final)
	}
	if final.Display.Digest != mustMessageDigest(t, fields) {
		t.Fatalf("wire-assembled digest mismatch: %s", final.Display.Digest)
	}

	frame, err := EncodeSegment(Segment{Number: SegmentPayee, Value: fields.Payee})
	if err != nil {
		t.Fatal(err)
	}
	result, err := card.FeedWire(ChannelA, frame)
	if err != nil {
		t.Fatalf("wire retransmission error = %v", err)
	}
	if !result.Duplicate || result.Display.Code != final.Display.Code {
		t.Fatalf("wire identical retransmission wrong: %+v", result)
	}

	conflictingFrame, err := EncodeSegment(Segment{Number: SegmentPayee, Value: "Different Payee Bytes"})
	if err != nil {
		t.Fatal(err)
	}
	_, err = card.FeedWire(ChannelA, conflictingFrame)
	requireRejection(t, err, ReasonSegmentConflict, ErrSegmentConflict, "")

	_, err = card.FeedWire(ChannelA, []byte{SegmentPayee, 0x00})
	rejection := requireRejection(t, err, ReasonInvalidFrame, ErrInvalidFrame, "")
	if rejection.Channel != ChannelA {
		t.Fatalf("malformed frame rejection channel = %q", rejection.Channel)
	}
}

func TestConfirmationLifecycleAndQueueResults(t *testing.T) {
	t.Parallel()

	card := NewCard()

	_, err := card.ConfirmCurrent()
	requireRejection(t, err, ReasonNoActiveDisplay, ErrNoActiveDisplay, "")

	_, err = card.SubmitConfirmation(ConfirmationEvent{Code: "NEVER-ISSUED"})
	requireRejection(t, err, ReasonUnknownDisplayCode, ErrUnknownDisplayCode, "NEVER-ISSUED")

	_, err = card.SubmitConfirmation(ConfirmationEvent{})
	requireRejection(t, err, ReasonEmptyDisplayCode, ErrEmptyDisplayCode, "")

	_, err = card.ShowChannel(ChannelA)
	requireRejection(t, err, ReasonNoCompletedMessage, ErrNoCompletedMessage, "")

	_, err = card.FeedSegment(Channel(""), Segment{Number: SegmentPayee, Value: "x"})
	requireRejection(t, err, ReasonEmptyChannel, ErrEmptyChannel, "")

	fields := FieldSet{Payee: "Queue Payee", Amount: "42.00", Currency: "USD"}
	display := feedAllSegments(t, card, ChannelA, fields)

	events := []ConfirmationEvent{
		{ID: "queue-valid", Code: display.Code},
		{ID: "queue-replay", Code: display.Code},
		{ID: "queue-unknown", Code: "GHOST-CODE"},
	}
	for _, event := range events {
		if err := card.EnqueueConfirmation(event); err != nil {
			t.Fatalf("EnqueueConfirmation(%s) error = %v", event.ID, err)
		}
	}
	if pending := card.PendingConfirmationEvents(); len(pending) != 3 {
		t.Fatalf("pending events = %d, want 3", len(pending))
	}

	results := card.DrainConfirmations()
	if len(results) != 3 {
		t.Fatalf("DrainConfirmations() = %d results, want 3", len(results))
	}
	if results[0].EventID != "queue-valid" || results[0].Receipt == nil || results[0].Rejection != nil {
		t.Fatalf("valid queue result wrong: %+v", results[0])
	}
	if results[0].Receipt.DisplayCode != display.Code || results[0].Receipt.MessageDigest != mustMessageDigest(t, fields) {
		t.Fatalf("queue receipt binding wrong: %+v", results[0].Receipt)
	}
	if results[1].EventID != "queue-replay" || results[1].Receipt != nil || results[1].Rejection == nil {
		t.Fatalf("replay queue result wrong: %+v", results[1])
	}
	requireRejection(t, results[1].Rejection, ReasonConfirmationConsumed, ErrConfirmationConsumed, display.Code)
	if results[2].EventID != "queue-unknown" || results[2].Rejection == nil {
		t.Fatalf("unknown queue result wrong: %+v", results[2])
	}
	requireRejection(t, results[2].Rejection, ReasonUnknownDisplayCode, ErrUnknownDisplayCode, "GHOST-CODE")

	if pending := card.PendingConfirmationEvents(); len(pending) != 0 {
		t.Fatalf("queue not drained: %+v", pending)
	}

	receipt := *results[0].Receipt
	if !receipt.Verify(card.PublicKey()) {
		t.Fatal("queued receipt signature failed verification")
	}
	tampered := receipt
	tampered.Fields.Amount = "43.00"
	if tampered.Verify(card.PublicKey()) {
		t.Fatal("tampered receipt unexpectedly verified")
	}
	zeroKey := ed25519.PublicKey(make([]byte, ed25519.PublicKeySize))
	if receipt.Verify(zeroKey) {
		t.Fatal("receipt verified against zero public key")
	}
}

func TestConcurrentInterleavedChannelFeeds(t *testing.T) {
	t.Parallel()

	card := NewCard()
	messages := map[Channel]FieldSet{
		ChannelA: {Payee: "Concurrent A Payee", Amount: "1.11", Currency: "USD"},
		ChannelB: {Payee: "Concurrent B Payee", Amount: "2.22", Currency: "EUR"},
	}

	var wg sync.WaitGroup
	for channel, fields := range messages {
		values := []string{fields.Payee, fields.Amount, fields.Currency}
		for number, value := range values {
			wg.Add(1)
			go func(channel Channel, number int, value string) {
				defer wg.Done()
				if _, err := card.FeedSegment(channel, Segment{Number: number + 1, Value: value}); err != nil {
					t.Errorf("concurrent FeedSegment(%q, %d) error: %v", channel, number+1, err)
				}
			}(channel, number, value)
		}
	}
	wg.Wait()

	for channel, fields := range messages {
		display, ok := card.LatestDisplay(channel)
		if !ok {
			t.Fatalf("channel %q has no completed display after concurrent feeds", channel)
		}
		if display.Digest != mustMessageDigest(t, fields) {
			t.Fatalf("channel %q digest = %s, want %s", channel, display.Digest, mustMessageDigest(t, fields))
		}
	}
}

func TestShowChannelAlwaysMintsFreshPresentation(t *testing.T) {
	t.Parallel()

	card := NewCard()
	fields := FieldSet{Payee: "Redisplay Payee", Amount: "7.77", Currency: "CHF"}
	first := feedAllSegments(t, card, ChannelA, fields)

	second, err := card.ShowChannel(ChannelA)
	if err != nil {
		t.Fatalf("ShowChannel() error = %v", err)
	}
	if second.Code == first.Code || second.Activation != first.Activation+1 {
		t.Fatalf("ShowChannel did not mint fresh code: first=%+v second=%+v", first, second)
	}
	active, ok := card.ActiveDisplay()
	if !ok || active.Code != second.Code {
		t.Fatalf("ShowChannel did not activate new display: %+v ok=%v", active, ok)
	}
	latest, ok := card.LatestDisplay(ChannelA)
	if !ok || latest.Code != second.Code {
		t.Fatalf("LatestDisplay = %+v ok=%v, want %q", latest, ok, second.Code)
	}

	// Switching to the channel already on screen is idempotent for code identity.
	current, err := card.SwitchChannel(ChannelA)
	if err != nil {
		t.Fatalf("SwitchChannel(active) error = %v", err)
	}
	if current.Code != second.Code {
		t.Fatalf("SwitchChannel to active channel changed code from %q to %q", second.Code, current.Code)
	}
}
