package securepage

import "errors"

// Sentinel errors returned by the public API. Callers can use errors.Is.
var (
	// ErrInvalidPageSize means a page does not have the configured fixed size.
	ErrInvalidPageSize = errors.New("securepage: invalid fixed page size")

	// ErrInvalidTreeSize means the configured number of pages is not a power
	// of two or is zero.
	ErrInvalidTreeSize = errors.New("securepage: page count must be a power of two")

	// ErrPageIndexOutOfRange means a page index is outside [0, NumPages).
	ErrPageIndexOutOfRange = errors.New("securepage: page index out of range")

	// ErrSlotNotFound means an atomic device slot has never been written.
	ErrSlotNotFound = errors.New("securepage: device slot not found")

	// ErrPowerLost is returned by a fault-injecting device after the simulated
	// power-loss boundary. The underlying writes completed before the boundary
	// remain durable.
	ErrPowerLost = errors.New("securepage: simulated power loss")

	// ErrProofInvalid means a proof did not reproduce the trusted root.
	ErrProofInvalid = errors.New("securepage: invalid Merkle proof")

	// ErrRootNotFound means no committed root record matches the requested root.
	ErrRootNotFound = errors.New("securepage: committed root not found")

	// ErrStoreClosed is returned after a Store or Device has been closed.
	ErrStoreClosed = errors.New("securepage: store is closed")

	// ErrCorruptRootRecord means a root slot failed magic, checksum, size, or
	// Merkle-root validation.
	ErrCorruptRootRecord = errors.New("securepage: corrupt root record")
)
