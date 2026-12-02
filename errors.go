package sigcard

import "errors"

// Stable rejection codes. The codes are part of the public diagnostic API and
// allow callers to distinguish stale confirmations, replay, protocol conflicts
// and card removal without relying on localized error text.
const (
	ReasonInvalidFrame             = "INVALID_FRAME"
	ReasonInvalidSegmentNumber     = "INVALID_SEGMENT_NUMBER"
	ReasonFieldTooLong             = "FIELD_TOO_LONG"
	ReasonSegmentConflict          = "SEGMENT_CONFLICT"
	ReasonInputInvalidated         = "INPUT_INVALIDATED"
	ReasonEmptyChannel             = "EMPTY_CHANNEL"
	ReasonEmptyDisplayCode         = "EMPTY_DISPLAY_CODE"
	ReasonNoCompletedMessage       = "NO_COMPLETED_MESSAGE"
	ReasonNoActiveDisplay          = "NO_ACTIVE_DISPLAY"
	ReasonUnknownDisplayCode       = "UNKNOWN_DISPLAY_CODE"
	ReasonStaleDisplayCode         = "STALE_DISPLAY_CODE"
	ReasonConfirmationConsumed     = "CONFIRMATION_CONSUMED"
	ReasonCardRemoved              = "CARD_REMOVED"
	ReasonInvalidConfirmationEvent = "INVALID_CONFIRMATION_EVENT"
)

// Sentinel errors are wrapped by *Rejection values. Use errors.Is to test a
// rejection class and errors.As to inspect the structured Rejection.
var (
	ErrInvalidFrame             = errors.New("sigcard: invalid length-prefixed segment frame")
	ErrInvalidSegmentNumber     = errors.New("sigcard: segment number must be 1, 2 or 3")
	ErrFieldTooLong             = errors.New("sigcard: length-prefixed field exceeds uint16 range")
	ErrSegmentConflict          = errors.New("sigcard: same segment number was reused with different bytes")
	ErrInputInvalidated         = errors.New("sigcard: current channel input was invalidated by a segment conflict")
	ErrEmptyChannel             = errors.New("sigcard: channel must not be empty")
	ErrEmptyDisplayCode         = errors.New("sigcard: display code must not be empty")
	ErrNoCompletedMessage       = errors.New("sigcard: channel has no complete message to display")
	ErrNoActiveDisplay          = errors.New("sigcard: shared screen has no active display")
	ErrUnknownDisplayCode       = errors.New("sigcard: display code was never issued")
	ErrStaleDisplayCode         = errors.New("sigcard: display code is not the code currently shown")
	ErrConfirmationConsumed     = errors.New("sigcard: display code has already produced a receipt")
	ErrCardRemoved              = errors.New("sigcard: card has been removed")
	ErrInvalidConfirmationEvent = errors.New("sigcard: invalid confirmation event")
)

// Rejection is the structured, distinguishable result of a rejected state
// transition. Reason wraps a sentinel error so errors.Is works.
type Rejection struct {
	Code        string      `json:"code"`
	Reason      error       `json:"-"`
	Channel     Channel     `json:"channel,omitempty"`
	DisplayCode DisplayCode `json:"displayCode,omitempty"`
	EventID     string      `json:"eventId,omitempty"`
	Detail      string      `json:"detail,omitempty"`
}

func (r *Rejection) Error() string {
	if r == nil {
		return "sigcard: nil rejection"
	}
	msg := r.Code
	if r.Detail != "" {
		msg += ": " + r.Detail
	} else if r.Reason != nil {
		msg += ": " + r.Reason.Error()
	}
	return msg
}

// Unwrap exposes the underlying sentinel error.
func (r *Rejection) Unwrap() error {
	if r == nil {
		return nil
	}
	return r.Reason
}

func newRejection(code string, reason error, detail string) *Rejection {
	return &Rejection{Code: code, Reason: reason, Detail: detail}
}
