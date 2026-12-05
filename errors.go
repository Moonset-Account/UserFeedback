// Package archivevalid implements a layout-independent logical validation
// layer for archive pages.
//
// A page stores fixed-width samples in one of two physical layouts:
//
//   - LayoutSampleWords: the historical controller writes each sample as a
//     fixed-width big-endian word, sample after sample.
//   - LayoutBitPlanes: the new controller writes all sample bits for one
//     significance plane, then the next plane.
//
// Both layouts are decoded into the same canonical effective bit stream:
// samples in page order, and within each sample from its most significant
// bit to its least significant bit. Padding bits and bytes are never part of
// that stream.
//
// The logical stream is partitioned into caller-sized fixed-bit segments.
// Each segment has an independently configured CRC remainder. Because segment
// boundaries are derived from logical bit positions rather than page
// boundaries, a segment may cross any number of pages.
package archivevalid

import "errors"

// Sentinel errors returned by the package. Callers can use errors.Is.
var (
	ErrInvalidPage      = errors.New("archivevalid: invalid page")
	ErrInvalidConfig    = errors.New("archivevalid: invalid validation configuration")
	ErrPageNotFound     = errors.New("archivevalid: page not found")
	ErrLengthMismatch   = errors.New("archivevalid: replacement page length does not match")
	ErrRangeOutOfBounds = errors.New("archivevalid: bit range is outside the logical volume")
	ErrDuplicatePageID  = errors.New("archivevalid: duplicate page id")
)
