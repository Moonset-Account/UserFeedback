package channelbinding

import "errors"

// Sentinel errors for the local channel-binding model. Callers can use
// errors.Is to branch on a specific failure class.
var (
	// ErrCodecTruncated is returned when a TLV frame is shorter than its header
	// or declared length.
	ErrCodecTruncated = errors.New("channelbinding: truncated canonical TLV frame")

	// ErrInvalidRole means a role value is neither initiator nor responder.
	ErrInvalidRole = errors.New("channelbinding: invalid endpoint role")

	// ErrInvalidContext means a binding context fails structural validation.
	ErrInvalidContext = errors.New("channelbinding: invalid binding context")

	// ErrEmptyNonce means one party's random quantity is empty.
	ErrEmptyNonce = errors.New("channelbinding: empty party nonce")

	// ErrDuplicateChoice means two confirmed selections share a key.
	ErrDuplicateChoice = errors.New("channelbinding: duplicate protocol choice key")

	// ErrConflictingExtension means the same logical extension id appears with
	// different version or payload.
	ErrConflictingExtension = errors.New("channelbinding: conflicting logical extension")

	// ErrFragmentInvalid means a transport fragment has malformed indexing.
	ErrFragmentInvalid = errors.New("channelbinding: invalid extension fragment")

	// ErrFragmentConflict means duplicate fragments for the same index carry
	// different bytes or the group's total/version changes.
	ErrFragmentConflict = errors.New("channelbinding: conflicting extension fragments")

	// ErrFragmentIncomplete means not every fragment index was reassembled.
	ErrFragmentIncomplete = errors.New("channelbinding: incomplete extension fragments")

	// ErrPendingExists means a renegotiation proposal is already awaiting both
	// confirmations.
	ErrPendingExists = errors.New("channelbinding: renegotiation proposal already pending")

	// ErrNoPendingProposal means no pending candidate matches the request.
	ErrNoPendingProposal = errors.New("channelbinding: no pending renegotiation proposal")

	// ErrGenerationNotAdvancing means a candidate generation is not strictly
	// newer than the committed generation.
	ErrGenerationNotAdvancing = errors.New("channelbinding: renegotiation generation must advance")

	// ErrUnknownGeneration means no committed context exists for a generation.
	ErrUnknownGeneration = errors.New("channelbinding: unknown committed generation")

	// ErrTranscript means a directional transcript cannot be replayed.
	ErrTranscript = errors.New("channelbinding: invalid binding transcript")

	// ErrInvalidChannel means a channel cannot be constructed or driven with
	// an invalid configuration.
	ErrInvalidChannel = errors.New("channelbinding: invalid channel configuration")
)
