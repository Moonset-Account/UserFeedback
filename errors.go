package cliphist

import "errors"

// Sentinel errors returned by the library. Callers can inspect them with
// errors.Is.
var (
	// ErrEmptyText is returned when an operation is given no output text
	// while it needs at least one character (for example a whole-block
	// transform whose provenance cannot be attached to nothing).
	ErrEmptyText = errors.New("cliphist: output text is empty")

	// ErrEntryNotFound is returned when an operation references an entry
	// that does not exist in the library.
	ErrEntryNotFound = errors.New("cliphist: history entry not found")

	// ErrDuplicateInput is returned when one transform references the same
	// input entry more than once; provenance resolution must be unambiguous.
	ErrDuplicateInput = errors.New("cliphist: duplicate input entry")

	// ErrInvalidInterval is returned when a half-open [Start, End) interval
	// has Start < 0, End < Start or End beyond the referenced text length.
	ErrInvalidInterval = errors.New("cliphist: invalid character interval")

	// ErrOutputNotCovered is returned by an explicit transform when the
	// RangeMaps do not cover every output character exactly once, or when
	// the output text does not match the union of the output intervals.
	ErrOutputNotCovered = errors.New("cliphist: output intervals do not cover the output text exactly once")

	// ErrApprovedOverlap is returned when two approved (independently
	// sourced) ranges in one transform overlap each other.
	ErrApprovedOverlap = errors.New("cliphist: approved output ranges overlap")

	// ErrApprovedRangeInvalid is returned when an approved range does not
	// lie inside the output text.
	ErrApprovedRangeInvalid = errors.New("cliphist: approved range outside output text")

	// ErrNothingToUndo is returned when Undo is called on an entry that
	// has no previous version (no user edit has been applied yet).
	ErrNothingToUndo = errors.New("cliphist: no user edit to undo")
)
