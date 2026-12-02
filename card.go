package sigcard

import (
	"crypto/ed25519"
	"crypto/rand"
	"errors"
	"fmt"
	"math"
	"sync"
	"time"
)

// Channel identifies one of the two business channels sharing the card. The
// constants are convenient names; any non-empty channel identifier is kept
// in an independent assembly state.
type Channel string

const (
	ChannelA   Channel = "A"
	ChannelB   Channel = "B"
	ChannelJia Channel = "甲"
	ChannelYi  Channel = "乙"
)

// DisplayCode is the code rendered on the shared confirmation screen for one
// particular presentation of a complete message.
type DisplayCode string

// Display is the pending-sign content shown on the shared screen.
type Display struct {
	Code       DisplayCode
	Channel    Channel
	Activation uint64
	Fields     FieldSet
	Digest     string
	CreatedAt  time.Time
}

// ConfirmationEvent is a confirmation key event delivered to the card state
// machine. Code is the display code captured for the key press. Events may be
// delivered immediately or retained in the card's small event queue.
type ConfirmationEvent struct {
	ID         string
	Code       DisplayCode
	OccurredAt time.Time
}

// Receipt is the signed acknowledgment produced after a valid confirmation.
// It always binds the business channel, the complete-message digest and the
// exact display code that was current when the confirmation was accepted.
type Receipt struct {
	ID              string
	EventID         string
	Channel         Channel
	DisplayCode     DisplayCode
	MessageDigest   string
	Fields          FieldSet
	SignedAt        time.Time
	Algorithm       string
	SignerPublicKey ed25519.PublicKey
	Signature       []byte
}

// ConfirmationResult pairs a drained event with either its receipt or its
// structured rejection.
type ConfirmationResult struct {
	EventID   string
	Receipt   *Receipt
	Rejection *Rejection
}

// FeedResult describes one segment delivery. Display is non-nil when this call
// completes the instruction and activates a shared-screen presentation.
type FeedResult struct {
	Channel   Channel
	Segment   Segment
	Accepted  bool
	Duplicate bool
	Complete  bool
	Display   *Display
}

// Option configures a Card.
type Option func(*Card)

// Card is the card-side instruction and confirmation state machine. All
// exported methods are safe for concurrent use.
type Card struct {
	mu sync.Mutex

	now        func() time.Time
	publicKey  ed25519.PublicKey
	privateKey ed25519.PrivateKey

	removed bool
	active  *Display

	displays         map[DisplayCode]*Display
	usedCodes        map[DisplayCode]bool
	channels         map[Channel]*channelAssembly
	activationCounts map[Channel]uint64

	queue        []ConfirmationEvent
	receipts     []Receipt
	receiptCount uint64
}

type channelAssembly struct {
	fields      FieldSet
	digest      string
	values      [segmentCount]string
	received    [segmentCount]bool
	complete    bool
	invalid     bool
	lastDisplay *Display
}

// NewCard creates an inserted card with a fresh Ed25519 signing key.
func NewCard(options ...Option) *Card {
	publicKey, privateKey, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		panic(fmt.Sprintf("sigcard: cannot generate card signing key: %v", err))
	}

	card := &Card{
		now:              time.Now,
		publicKey:        publicKey,
		privateKey:       privateKey,
		displays:         make(map[DisplayCode]*Display),
		usedCodes:        make(map[DisplayCode]bool),
		channels:         make(map[Channel]*channelAssembly),
		activationCounts: make(map[Channel]uint64),
	}
	for _, option := range options {
		option(card)
	}
	if card.now == nil {
		card.now = time.Now
	}
	return card
}

// WithClock overrides the clock used for display and receipt timestamps.
// It is intended for deterministic tests.
func WithClock(now func() time.Time) Option {
	return func(card *Card) {
		if now != nil {
			card.now = now
		}
	}
}

// PublicKey returns a copy of the card's Ed25519 public key.
func (c *Card) PublicKey() ed25519.PublicKey {
	c.mu.Lock()
	defer c.mu.Unlock()
	return append(ed25519.PublicKey(nil), c.publicKey...)
}

// IsRemoved reports whether RemoveCard has been called.
func (c *Card) IsRemoved() bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.removed
}

// RemoveCard terminates the current card session. The shared screen is cleared
// and every later confirmation or segment operation is rejected with
// ErrCardRemoved. Queued events are retained so DrainConfirmations can return
// their distinguishable post-removal rejection results.
func (c *Card) RemoveCard() {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.removed = true
	c.active = nil
}

// ActiveDisplay returns the display currently on the shared screen.
func (c *Card) ActiveDisplay() (Display, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.active == nil {
		return Display{}, false
	}
	return *c.active, true
}

// LatestDisplay returns the most recent presentation issued for a channel,
// even if another channel currently owns the shared screen.
func (c *Card) LatestDisplay(channel Channel) (Display, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	state := c.channels[channel]
	if state == nil || state.lastDisplay == nil {
		return Display{}, false
	}
	return *state.lastDisplay, true
}

// Receipts returns a copy of all receipts successfully produced by the card.
func (c *Card) Receipts() []Receipt {
	c.mu.Lock()
	defer c.mu.Unlock()
	return append([]Receipt(nil), c.receipts...)
}

// PendingConfirmationEvents returns a copy of events still in the queue.
func (c *Card) PendingConfirmationEvents() []ConfirmationEvent {
	c.mu.Lock()
	defer c.mu.Unlock()
	return append([]ConfirmationEvent(nil), c.queue...)
}

// FeedSegment accepts one numbered segment for a channel. Channels have
// independent assembly state, so their segments may be interleaved freely.
//
// Identical retransmission of an already received segment is accepted and
// does not restart assembly. The same number with different bytes invalidates
// that channel's current instruction and returns ErrSegmentConflict; use
// ResetChannel before starting a replacement instruction.
func (c *Card) FeedSegment(channel Channel, segment Segment) (FeedResult, error) {
	c.mu.Lock()
	defer c.mu.Unlock()

	result := FeedResult{Channel: channel, Segment: segment}

	if c.removed {
		return result, c.cardRemovedRejectionLocked("segment delivery after card removal")
	}
	if rejection := validateChannel(channel); rejection != nil {
		return result, rejection
	}
	if segment.Number < SegmentPayee || segment.Number > SegmentCurrency {
		return result, &Rejection{
			Code:    ReasonInvalidSegmentNumber,
			Reason:  ErrInvalidSegmentNumber,
			Channel: channel,
			Detail:  fmt.Sprintf("segment number %d is outside 1..%d", segment.Number, segmentCount),
		}
	}
	if len(segment.Value) > math.MaxUint16 {
		return result, &Rejection{
			Code:    ReasonFieldTooLong,
			Reason:  ErrFieldTooLong,
			Channel: channel,
			Detail:  fmt.Sprintf("segment %d value is %d bytes", segment.Number, len(segment.Value)),
		}
	}

	state := c.channels[channel]
	if state == nil {
		state = &channelAssembly{}
		c.channels[channel] = state
	}
	if state.invalid {
		return result, &Rejection{
			Code:    ReasonInputInvalidated,
			Reason:  ErrInputInvalidated,
			Channel: channel,
			Detail:  "conflicting segment invalidated this instruction; call ResetChannel",
		}
	}

	index := segment.Number - 1
	if state.received[index] {
		if state.values[index] == segment.Value {
			result.Accepted = true
			result.Duplicate = true
			if state.complete && state.lastDisplay != nil {
				result.Complete = true
				result.Display = state.lastDisplay
			}
			return result, nil
		}

		// A segment number is an identity within one instruction. Reusing it
		// with different bytes means the assembled input cannot be trusted.
		state.invalid = true
		state.complete = false
		state.fields = FieldSet{}
		state.digest = ""
		state.values = [segmentCount]string{}
		state.received = [segmentCount]bool{}
		state.lastDisplay = nil
		if c.active != nil && c.active.Channel == channel {
			c.active = nil
		}

		return result, &Rejection{
			Code:    ReasonSegmentConflict,
			Reason:  ErrSegmentConflict,
			Channel: channel,
			Detail:  fmt.Sprintf("segment %d was previously received with different bytes", segment.Number),
		}
	}

	state.values[index] = segment.Value
	state.received[index] = true
	result.Accepted = true

	if allSegmentsReceived(state) {
		fields := FieldSet{
			Payee:    state.values[SegmentPayee-1],
			Amount:   state.values[SegmentAmount-1],
			Currency: state.values[SegmentCurrency-1],
		}
		digest, _, err := MessageDigest(fields)
		if err != nil {
			return result, &Rejection{
				Code:    ReasonFieldTooLong,
				Reason:  ErrFieldTooLong,
				Channel: channel,
				Detail:  err.Error(),
			}
		}

		state.fields = fields
		state.digest = digest
		state.complete = true
		display := c.activateLocked(channel, fields, digest)
		state.lastDisplay = display

		result.Complete = true
		result.Display = display
	}

	return result, nil
}

// FeedWire decodes one length-prefixed segment frame and feeds it.
func (c *Card) FeedWire(channel Channel, frame []byte) (FeedResult, error) {
	segment, err := DecodeSegment(frame)
	if err != nil {
		return FeedResult{Channel: channel}, &Rejection{
			Code:    ReasonInvalidFrame,
			Reason:  err,
			Channel: channel,
			Detail:  err.Error(),
		}
	}
	return c.FeedSegment(channel, segment)
}

// ResetChannel discards a channel's assembly and invalidation state. The next
// segment delivery starts a new instruction.
func (c *Card) ResetChannel(channel Channel) error {
	c.mu.Lock()
	defer c.mu.Unlock()

	if c.removed {
		return c.cardRemovedRejectionLocked("reset after card removal")
	}
	if rejection := validateChannel(channel); rejection != nil {
		return rejection
	}

	delete(c.channels, channel)
	if c.active != nil && c.active.Channel == channel {
		c.active = nil
	}
	return nil
}

// ShowChannel presents the channel's complete message on the shared screen and
// mints a fresh display code for this presentation.
func (c *Card) ShowChannel(channel Channel) (Display, error) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if c.removed {
		return Display{}, c.cardRemovedRejectionLocked("channel display after card removal")
	}
	if rejection := validateChannel(channel); rejection != nil {
		return Display{}, rejection
	}

	state := c.channels[channel]
	if state == nil || !state.complete || state.lastDisplay == nil {
		return Display{}, &Rejection{
			Code:    ReasonNoCompletedMessage,
			Reason:  ErrNoCompletedMessage,
			Channel: channel,
			Detail:  "all three segments must be collected before display",
		}
	}

	display := c.activateLocked(channel, state.fields, state.digest)
	state.lastDisplay = display
	return *display, nil
}

// SwitchChannel models a physical channel selection. Switching to a channel
// that is not currently on the shared screen creates a new presentation code;
// switching to the channel already shown returns its current display.
func (c *Card) SwitchChannel(channel Channel) (Display, error) {
	if current, ok := c.ActiveDisplay(); ok && current.Channel == channel {
		return current, nil
	}
	return c.ShowChannel(channel)
}

// ConfirmCurrent is the confirmation key press: it targets the display code
// currently on the shared screen at the instant of the press.
func (c *Card) ConfirmCurrent() (Receipt, error) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if c.removed {
		return Receipt{}, c.cardRemovedRejectionLocked("confirmation key pressed after card removal")
	}
	if c.active == nil {
		return Receipt{}, newRejection(ReasonNoActiveDisplay, ErrNoActiveDisplay, "the shared screen is empty")
	}
	return c.confirmLocked(c.active.Code, "")
}

// SubmitConfirmation delivers a confirmation event carrying the display code
// captured by the confirmation key. A delayed or queued event is accepted only
// when its code is the current, unused display code.
func (c *Card) SubmitConfirmation(event ConfirmationEvent) (Receipt, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.confirmLocked(event.Code, event.ID)
}

// EnqueueConfirmation stores a confirmation event without processing it.
// This models key events left in an input queue when the card is removed.
func (c *Card) EnqueueConfirmation(event ConfirmationEvent) error {
	c.mu.Lock()
	defer c.mu.Unlock()

	if c.removed {
		return c.cardRemovedRejectionLocked("enqueue confirmation event after card removal")
	}
	if event.Code == "" {
		return &Rejection{
			Code:    ReasonInvalidConfirmationEvent,
			Reason:  ErrInvalidConfirmationEvent,
			EventID: event.ID,
			Detail:  "confirmation event has no display code",
		}
	}
	if event.OccurredAt.IsZero() {
		event.OccurredAt = c.now().UTC()
	}
	c.queue = append(c.queue, event)
	return nil
}

// DrainConfirmations processes all queued events in FIFO order. It always
// returns one result per queued event; failures are structured rejections rather
// than stopping the drain.
func (c *Card) DrainConfirmations() []ConfirmationResult {
	c.mu.Lock()
	events := append([]ConfirmationEvent(nil), c.queue...)
	c.queue = nil
	c.mu.Unlock()

	results := make([]ConfirmationResult, 0, len(events))
	for _, event := range events {
		result := ConfirmationResult{EventID: event.ID}
		receipt, err := c.SubmitConfirmation(event)
		if err != nil {
			var rejection *Rejection
			if errors.As(err, &rejection) {
				result.Rejection = rejection
			} else {
				result.Rejection = &Rejection{Code: "INTERNAL", Reason: err, Detail: err.Error()}
			}
		} else {
			result.Receipt = &receipt
		}
		results = append(results, result)
	}
	return results
}

// VerifyReceipt checks the Ed25519 signature using this card's public key.
func (c *Card) VerifyReceipt(receipt Receipt) bool {
	c.mu.Lock()
	publicKey := append(ed25519.PublicKey(nil), c.publicKey...)
	c.mu.Unlock()
	return receipt.Verify(publicKey)
}

func (c *Card) activateLocked(channel Channel, fields FieldSet, digest string) *Display {
	c.activationCounts[channel]++
	activation := c.activationCounts[channel]
	code := DisplayCode(fmt.Sprintf("%s-%04d", channel, activation))

	display := &Display{
		Code:       code,
		Channel:    channel,
		Activation: activation,
		Fields:     fields,
		Digest:     digest,
		CreatedAt:  c.now().UTC(),
	}
	c.displays[code] = display
	c.active = display
	return display
}

func (c *Card) confirmLocked(code DisplayCode, eventID string) (Receipt, error) {
	if c.removed {
		return Receipt{}, &Rejection{
			Code:        ReasonCardRemoved,
			Reason:      ErrCardRemoved,
			DisplayCode: code,
			EventID:     eventID,
			Detail:      "card was removed before the confirmation event was processed",
		}
	}
	if code == "" {
		return Receipt{}, &Rejection{
			Code:    ReasonEmptyDisplayCode,
			Reason:  ErrEmptyDisplayCode,
			EventID: eventID,
			Detail:  "confirmation event did not carry a display code",
		}
	}

	display, exists := c.displays[code]
	if !exists {
		return Receipt{}, &Rejection{
			Code:        ReasonUnknownDisplayCode,
			Reason:      ErrUnknownDisplayCode,
			DisplayCode: code,
			EventID:     eventID,
			Detail:      "the code was never issued by this card",
		}
	}

	if c.usedCodes[code] {
		return Receipt{}, &Rejection{
			Code:        ReasonConfirmationConsumed,
			Reason:      ErrConfirmationConsumed,
			Channel:     display.Channel,
			DisplayCode: code,
			EventID:     eventID,
			Detail:      "this display code already produced a receipt",
		}
	}

	if c.active == nil || c.active.Code != code {
		current := DisplayCode("")
		if c.active != nil {
			current = c.active.Code
		}
		return Receipt{}, &Rejection{
			Code:        ReasonStaleDisplayCode,
			Reason:      ErrStaleDisplayCode,
			Channel:     display.Channel,
			DisplayCode: code,
			EventID:     eventID,
			Detail:      fmt.Sprintf("code %s is not the current screen code %s", code, current),
		}
	}

	state := c.channels[display.Channel]
	if state == nil || state.invalid || !state.complete || state.lastDisplay == nil || state.lastDisplay.Code != code {
		return Receipt{}, &Rejection{
			Code:        ReasonInputInvalidated,
			Reason:      ErrInputInvalidated,
			Channel:     display.Channel,
			DisplayCode: code,
			EventID:     eventID,
			Detail:      "the channel instruction behind this display is no longer valid",
		}
	}

	c.receiptCount++
	receipt := Receipt{
		ID:              fmt.Sprintf("RCPT-%06d", c.receiptCount),
		EventID:         eventID,
		Channel:         display.Channel,
		DisplayCode:     display.Code,
		MessageDigest:   display.Digest,
		Fields:          display.Fields,
		SignedAt:        c.now().UTC(),
		Algorithm:       "Ed25519",
		SignerPublicKey: append(ed25519.PublicKey(nil), c.publicKey...),
	}
	receipt.Signature = ed25519.Sign(c.privateKey, ReceiptSigningBytes(receipt))

	c.usedCodes[code] = true
	c.receipts = append(c.receipts, receipt)
	return receipt, nil
}

func (c *Card) cardRemovedRejectionLocked(detail string) *Rejection {
	return &Rejection{
		Code:   ReasonCardRemoved,
		Reason: ErrCardRemoved,
		Detail: detail,
	}
}

func validateChannel(channel Channel) *Rejection {
	if channel == "" {
		return &Rejection{
			Code:   ReasonEmptyChannel,
			Reason: ErrEmptyChannel,
			Detail: "channel identifier is empty",
		}
	}
	return nil
}

func allSegmentsReceived(state *channelAssembly) bool {
	for _, received := range state.received {
		if !received {
			return false
		}
	}
	return true
}
