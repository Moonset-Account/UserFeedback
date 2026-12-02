package tscompress

import "errors"

// Errors returned for invalid options, out-of-range reads and corrupt or
// truncated bit streams.
var (
	// ErrInvalidOption is returned when MaxReplay or IndexBits is out of
	// range.
	ErrInvalidOption = errors.New("tscompress: invalid encoder option")
	// ErrOutOfRange is returned when reading a sample number that does not
	// exist in the archive.
	ErrOutOfRange = errors.New("tscompress: sample number out of range")
	// ErrTruncatedStream is returned when the bit stream ends before a
	// value has been fully decoded.
	ErrTruncatedStream = errors.New("tscompress: truncated bit stream")
	// ErrCorruptStream is returned when a decoded window descriptor is
	// impossible or the stream is otherwise structurally invalid.
	ErrCorruptStream = errors.New("tscompress: corrupt bit stream")
)
