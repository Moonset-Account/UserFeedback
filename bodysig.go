// Package bodysig canonicalizes the body of a preserved mail message and
// verifies its SHA-256 body signature.
//
// The input is the preserved original byte stream, split into arbitrary
// chunks. Chunk boundaries never influence the result: a CRLF pair whose CR
// and LF land in different chunks is treated exactly like one contiguous
// read.
//
// Two canonicalization flavours are available:
//
//   - Strict collapses the trailing run of empty lines into one line ending.
//   - Relaxed does the same and additionally folds every run of SP/TAB inside
//     a line into one SP and deletes the SP/TAB at the end of each line.
//
// A body without any content byte (zero bytes, only line endings, or in
// relaxed mode only whitespace and line endings) canonicalizes to a single
// CRLF in strict mode and to the empty string in relaxed mode.
//
// The optional signature byte limit applies to the canonical result, never to
// the raw input. When the canonical result is longer than the limit, only its
// prefix is hashed.
//
// Besides the match conclusion, Verify reports the original byte ranges the
// signature actually covers. A folded whitespace run is represented by one
// Segment that keeps the complete source span of the run, so every source
// byte stays traceable, including runs that were split across chunks.
package bodysig

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
)

// Mode selects the body canonicalization flavour.
type Mode string

const (
	// Strict only collapses the trailing run of empty lines into a single
	// line ending.
	Strict Mode = "strict"
	// Relaxed additionally folds runs of SP/TAB inside a line into one SP
	// and deletes the SP/TAB at the end of each line.
	Relaxed Mode = "relaxed"
)

var (
	// ErrUnknownMode is returned for a mode other than Strict or Relaxed.
	ErrUnknownMode = errors.New("bodysig: unknown mode")
	// ErrNegativeLimit is returned when the signature byte limit is negative.
	ErrNegativeLimit = errors.New("bodysig: negative limit")
	// ErrInvalidDigest is returned when a hex digest is not 64 hex digits.
	ErrInvalidDigest = errors.New("bodysig: invalid expected digest")
)

// Span is a half-open byte range [Start, End) in the concatenation of all
// input chunks. Offsets start at 0.
type Span struct {
	Start int
	End   int
}

// Len reports the number of bytes in the span.
func (s Span) Len() int { return s.End - s.Start }

// ChunkSpan is a half-open byte range [Start, End) inside one specific chunk.
type ChunkSpan struct {
	Chunk int
	Start int
	End   int
}

// Segment maps one run of canonical bytes back to the preserved original
// bytes. A verbatim segment is copied one byte for one. A folded segment is a
// single SP standing for every Source byte of its whitespace run. A deleted
// segment produced no canonical output. A synthesized segment (only the strict
// canonicalization of a zero-byte body) has no source at all.
type Segment struct {
	// Canon is the canonical bytes contributed by this segment.
	Canon []byte
	// Source holds the original spans consumed for those canonical bytes.
	// It is nil for a synthesized segment.
	Source []Span
	// Folded marks a whitespace run folded into one SP.
	Folded bool
	// Deleted marks original bytes that produced no canonical output.
	Deleted bool
	// Synthesized marks a canonical line ending with no original source.
	Synthesized bool
	// SourceBytes is the number of original bytes consumed. For a folded
	// segment it is the length of the whole whitespace run.
	SourceBytes int
}

// Body is the canonicalization result without signature verification.
type Body struct {
	Mode      Mode
	Canonical []byte
	Segments  []Segment
}

// Request describes one verification.
type Request struct {
	// Chunks is the preserved original body split into zero or more chunks.
	// Chunks may be empty; their lengths are not part of the result.
	Chunks [][]byte
	Mode   Mode
	// Limit is the optional signature byte limit; nil means no limit. The
	// limit applies to the canonical result, never to the raw bytes.
	Limit *int
	// Expected is the expected SHA-256 of the covered canonical bytes.
	Expected [32]byte
}

// Result is the outcome of Verify.
type Result struct {
	Mode      Mode
	Canonical []byte
	Segments  []Segment
	// NormalizedLen is len(Canonical); the limit is compared against it.
	NormalizedLen int
	// Covered holds the original byte ranges that were actually hashed, as
	// absolute offsets into the chunk concatenation.
	Covered []Span
	// CoveredBytes is the number of canonical bytes hashed, i.e.
	// min(NormalizedLen, Limit) when a limit is present.
	CoveredBytes int
	// Limit is a copy of the request limit, nil when absent.
	Limit *int
	// LimitExceeded reports NormalizedLen > Limit.
	LimitExceeded bool
	// ActualSHA256 is the digest of Canonical[:CoveredBytes].
	ActualSHA256 [32]byte
	// Match reports ActualSHA256 == Expected.
	Match bool
}

// ActualHex returns the covered canonical digest as lowercase hex.
func (r *Result) ActualHex() string { return hex.EncodeToString(r.ActualSHA256[:]) }

// CoveredSegments returns the segments behind the covered canonical prefix.
// Canon is clipped for a byte-for-byte copy; an atomic segment (a folded
// whitespace run, a rewritten line ending, a synthesized CRLF) keeps its
// whole Canon and Source because it is consumed as a unit. Deleted segments
// never appear, since they produce no canonical bytes.
func (r *Result) CoveredSegments() []Segment {
	var out []Segment
	pos := 0
	for _, s := range r.Segments {
		if pos >= r.CoveredBytes {
			break
		}
		if len(s.Canon) == 0 {
			continue
		}
		take := r.CoveredBytes - pos
		if s.splittable() && take < len(s.Canon) {
			s.Canon = s.Canon[:take]
			if len(s.Source) == 1 {
				s.Source = []Span{{s.Source[0].Start, s.Source[0].Start + take}}
			}
			s.SourceBytes = take
		}
		out = append(out, s)
		pos += len(s.Canon)
	}
	return out
}

// Verify canonicalizes the chunks, applies the optional limit to the
// canonical result, hashes the covered prefix, and compares it with the
// expected digest.
func Verify(req Request) (*Result, error) {
	if req.Mode != Strict && req.Mode != Relaxed {
		return nil, fmt.Errorf("%w: %q", ErrUnknownMode, req.Mode)
	}
	if req.Limit != nil && *req.Limit < 0 {
		return nil, fmt.Errorf("%w: %d", ErrNegativeLimit, *req.Limit)
	}
	body, err := Canonicalize(req.Chunks, req.Mode)
	if err != nil {
		return nil, err
	}
	covered := len(body.Canonical)
	exceeded := false
	if req.Limit != nil && len(body.Canonical) > *req.Limit {
		covered = *req.Limit
		exceeded = true
	}
	sum := sha256.Sum256(body.Canonical[:covered])
	res := &Result{
		Mode:          req.Mode,
		Canonical:     body.Canonical,
		Segments:      body.Segments,
		NormalizedLen: len(body.Canonical),
		Covered:       coverage(body.Segments, covered),
		CoveredBytes:  covered,
		LimitExceeded: exceeded,
		ActualSHA256:  sum,
		Match:         sum == req.Expected,
	}
	if req.Limit != nil {
		limit := *req.Limit
		res.Limit = &limit
	}
	return res, nil
}

// VerifyHex is Verify with the expected digest supplied as 64 hex digits.
func VerifyHex(chunks [][]byte, mode Mode, limit *int, expectedHex string) (*Result, error) {
	d, err := DecodeDigest(expectedHex)
	if err != nil {
		return nil, err
	}
	return Verify(Request{Chunks: chunks, Mode: mode, Limit: limit, Expected: d})
}

// DecodeDigest parses a 64-digit hex SHA-256; surrounding whitespace is
// ignored.
func DecodeDigest(s string) ([32]byte, error) {
	var out [32]byte
	b, err := hex.DecodeString(strings.TrimSpace(s))
	if err != nil || len(b) != 32 {
		return out, fmt.Errorf("%w: %q", ErrInvalidDigest, s)
	}
	copy(out[:], b)
	return out, nil
}

// Canonicalize returns the canonical body and its source mapping without
// checking a signature.
func Canonicalize(chunks [][]byte, mode Mode) (*Body, error) {
	if mode != Strict && mode != Relaxed {
		return nil, fmt.Errorf("%w: %q", ErrUnknownMode, mode)
	}
	canon, segs := normalize(chunks, mode)
	return &Body{Mode: mode, Canonical: canon, Segments: segs}, nil
}

// ChunkSpans splits an absolute span into per-chunk spans. Empty chunks are
// skipped. Spans outside the supplied sizes are clipped to the known bytes.
func ChunkSpans(s Span, sizes []int) []ChunkSpan {
	var out []ChunkSpan
	if s.Start >= s.End || s.Start < 0 {
		return out
	}
	total := 0
	for _, n := range sizes {
		total += n
	}
	end := s.End
	if end > total {
		end = total
	}
	pos := 0
	for ci, n := range sizes {
		cs, ce := pos, pos+n
		pos = ce
		if n == 0 {
			continue
		}
		lo, hi := s.Start, end
		if lo < cs {
			lo = cs
		}
		if hi > ce {
			hi = ce
		}
		if lo < hi {
			out = append(out, ChunkSpan{Chunk: ci, Start: lo - cs, End: hi - cs})
		}
		if pos >= end {
			break
		}
	}
	return out
}
