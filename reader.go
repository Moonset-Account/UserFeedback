package blockarc

import (
	"errors"
	"fmt"
	"io"
	"os"
	"time"
)

// isShortRead reports whether err means the input ended before the requested
// bytes were available (truncation), as opposed to a real I/O failure.
func isShortRead(err error) bool {
	return errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, io.EOF)
}

// ReadArchive sequentially reads one 512-byte-block archive from r and returns
// the forensic report. Truncated archives are NOT returned as errors: the
// report contains every fully confirmed member and the separately listed
// unbound extensions. Hard framing violations on complete blocks are returned
// as an error wrapping ErrInvalidArchive.
//
// Each call has completely independent parser state; extensions observed in
// one call are never applied to another call's archive (the "another exhibit"
// isolation rule).
func ReadArchive(r io.Reader) (*Report, error) {
	return ReadExhibit("", r)
}

// ReadExhibit is ReadArchive with an explicit exhibit identifier echoed on the
// report and every member.
func ReadExhibit(exhibitID string, r io.Reader) (*Report, error) {
	s := &scanner{r: r}
	rep := &Report{ExhibitID: exhibitID}

	var globals []*ExtensionBlock
	var pendingLocals []*ExtensionBlock
	seq := 0
	memberIndex := 0

	for {
		hdrOff := s.pos
		var block [BlockSize]byte
		n, readErr := s.readFull(block[:])

		if readErr != nil {
			if readErr == io.EOF && n == 0 {
				// Clean end of input exactly at a block boundary.
				break
			}
			if readErr == io.ErrUnexpectedEOF || readErr == io.EOF {
				// A partial header block. If every available byte is NUL this
				// is the beginning of a truncated all-zero end marker: all
				// declared records before it are complete.
				if n > 0 && allZeroBytes(block[:n]) {
					rep.EndMarker = true
					break
				}
				var partialKind ExtensionKind
				if n > offTypeflag {
					switch block[offTypeflag] {
					case typeGlobalPAX:
						partialKind = ExtensionGlobal
					case typeLocalPAX:
						partialKind = ExtensionLocal
					}
				}
				rep.Truncated = true
				rep.Unbound = append(rep.Unbound, &UnboundExtension{
					Reason: ReasonTruncatedHeader,
					Offset: hdrOff,
					Kind:   partialKind,
					Detail: fmt.Sprintf("header block at offset %d truncated: %d of %d bytes available",
						hdrOff, n, BlockSize),
				})
				appendStrandedLocals(rep, &pendingLocals, ReasonTargetIncomplete,
					"local extension preceded by a truncated target header")
				rep.BytesRead = s.pos
				return rep, nil
			}
			return rep, fmt.Errorf("blockarc: reading header at offset %d: %w", hdrOff, readErr)
		}

		if isZeroBlock(block[:]) {
			rep.EndMarker = true
			break
		}

		h, err := decodeHeader(block[:], hdrOff)
		if err != nil {
			return rep, err
		}
		if !h.checksumOK {
			return rep, fmt.Errorf("%w: header checksum mismatch at offset %d (declared %o, computed %o)",
				ErrInvalidArchive, hdrOff, h.checksum, headerChecksum(block[:]))
		}

		switch h.typeflag {
		case typeGlobalPAX:
			seq++
			eb, trunc, err := s.readExtensionBlock(ExtensionGlobal, seq, h)
			if err != nil {
				return rep, err
			}
			if trunc {
				rep.Truncated = true
				rep.Unbound = append(rep.Unbound, &UnboundExtension{
					Reason: ReasonTruncatedPayload,
					Offset: hdrOff,
					Kind:   ExtensionGlobal,
					Block:  eb,
					Detail: fmt.Sprintf("global extension at offset %d declared %d payload bytes but input ended",
						hdrOff, h.size),
				})
				appendStrandedLocals(rep, &pendingLocals, ReasonMissingTarget,
					"local extension stranded by truncated global extension")
				rep.BytesRead = s.pos
				return rep, nil
			}
			globals = append(globals, eb)
			rep.GlobalExtensions = append(rep.GlobalExtensions, eb)

		case typeLocalPAX:
			seq++
			eb, trunc, err := s.readExtensionBlock(ExtensionLocal, seq, h)
			if err != nil {
				return rep, err
			}
			if trunc {
				rep.Truncated = true
				rep.Unbound = append(rep.Unbound, &UnboundExtension{
					Reason: ReasonTruncatedPayload,
					Offset: hdrOff,
					Kind:   ExtensionLocal,
					Block:  eb,
					Detail: fmt.Sprintf("local extension at offset %d declared %d payload bytes but input ended",
						hdrOff, h.size),
				})
				appendStrandedLocals(rep, &pendingLocals, ReasonMissingTarget,
					"previous local extension stranded by truncated extension")
				rep.BytesRead = s.pos
				return rep, nil
			}
			pendingLocals = append(pendingLocals, eb)

		case typeRegular0, typeRegularNUL:
			contentStart := s.pos
			if err := s.discardExact(h.size); err != nil {
				if !isShortRead(err) {
					return rep, fmt.Errorf("blockarc: reading member content at offset %d: %w", contentStart, err)
				}
				rep.Truncated = true
				rep.Unbound = append(rep.Unbound, &UnboundExtension{
					Reason: ReasonTruncatedPayload,
					Offset: hdrOff,
					Kind:   "",
					Detail: fmt.Sprintf("normal member header at offset %d declares %d content bytes but content is truncated",
						hdrOff, h.size),
				})
				appendStrandedLocals(rep, &pendingLocals, ReasonTargetIncomplete,
					fmt.Sprintf("local extension awaited member %q whose content is incomplete", h.fullName()))
				rep.BytesRead = s.pos
				return rep, nil
			}
			contentEnd := s.pos
			pad := blockPadding(h.size)
			if err := s.discardExact(pad); err != nil {
				if !isShortRead(err) {
					return rep, fmt.Errorf("blockarc: reading member padding at offset %d: %w", contentEnd, err)
				}
				rep.Truncated = true
				rep.Unbound = append(rep.Unbound, &UnboundExtension{
					Reason: ReasonTruncatedPayload,
					Offset: hdrOff,
					Kind:   "",
					Detail: fmt.Sprintf("normal member at offset %d missing %d padding bytes after %d content bytes",
						hdrOff, pad, h.size),
				})
				appendStrandedLocals(rep, &pendingLocals, ReasonTargetIncomplete,
					fmt.Sprintf("local extension awaited member %q whose block padding is incomplete", h.fullName()))
				rep.BytesRead = s.pos
				return rep, nil
			}
			recordEnd := s.pos

			m := &Member{
				Index:            memberIndex,
				ExhibitID:        exhibitID,
				HeaderOffset:     hdrOff,
				HeaderRange:      Range{Start: hdrOff, End: hdrOff + BlockSize},
				HeaderName:       h.fullName(),
				HeaderSize:       h.size,
				HeaderModTime:    time.Unix(h.mtime, 0).UTC(),
				HeaderChecksumOK: h.checksumOK,
				ContentRange:     Range{Start: contentStart, End: contentEnd},
				RecordRange:      Range{Start: hdrOff, End: recordEnd},
				GlobalExtensions: append([]*ExtensionBlock(nil), globals...),
				LocalExtensions:  append([]*ExtensionBlock(nil), pendingLocals...),
			}
			if err := applyMerged(m, h, globals, pendingLocals); err != nil {
				return rep, err
			}
			rep.Members = append(rep.Members, m)
			for _, g := range m.GlobalExtensions {
				g.AppliedMemberCount++
			}
			for _, l := range pendingLocals {
				l.BindMemberIndex = m.Index
			}
			pendingLocals = nil
			memberIndex++

		default:
			// Unknown typeflag: keep the sequential scan aligned by skipping
			// the declared payload and padding, and record an observation.
			rep.Warnings = append(rep.Warnings, fmt.Sprintf(
				"skipping unsupported typeflag %q (0x%02x) at header offset %d",
				string(h.typeflag), h.typeflag, hdrOff))
			if err := s.discardExact(h.size); err != nil {
				if !isShortRead(err) {
					return rep, fmt.Errorf("blockarc: skipping unsupported record payload at offset %d: %w", hdrOff+BlockSize, err)
				}
				rep.Truncated = true
				rep.BytesRead = s.pos
				return rep, nil
			}
			if err := s.discardExact(blockPadding(h.size)); err != nil {
				if !isShortRead(err) {
					return rep, fmt.Errorf("blockarc: skipping unsupported record padding at offset %d: %w", s.pos, err)
				}
				rep.Truncated = true
				rep.BytesRead = s.pos
				return rep, nil
			}
		}
	}

	// End of input at a block boundary (no zero end marker was seen).
	if len(pendingLocals) > 0 {
		rep.Truncated = true
		appendStrandedLocals(rep, &pendingLocals, ReasonMissingTarget,
			"end of archive reached before the next normal member")
	}
	for _, g := range globals {
		if g.AppliedMemberCount == 0 {
			rep.Truncated = true
			rep.Unbound = append(rep.Unbound, &UnboundExtension{
				Reason: ReasonGlobalUnapplied,
				Offset: g.HeaderOffset,
				Kind:   ExtensionGlobal,
				Block:  g,
				Detail: "global extension was followed by no confirmed normal member",
			})
		}
	}
	if !rep.EndMarker && !rep.Truncated {
		rep.Warnings = append(rep.Warnings, "archive ended at a block boundary without an all-zero end marker")
	}
	rep.BytesRead = s.pos
	return rep, nil
}

// ReadFile reads a local archive file. The report's ExhibitID is the path
// argument. The file is closed before the report is returned.
func ReadFile(path string) (*Report, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, fmt.Errorf("blockarc: open %s: %w", path, err)
	}
	defer f.Close()
	return ReadExhibit(path, f)
}

// scanner tracks the absolute byte position while reading from an io.Reader.
type scanner struct {
	r   io.Reader
	pos int64
}

// readFull fills buf exactly via io.ReadFull and advances pos by the number of
// bytes actually read.
func (s *scanner) readFull(buf []byte) (int, error) {
	n, err := io.ReadFull(s.r, buf)
	s.pos += int64(n)
	return n, err
}

// discardExact consumes exactly n bytes without retaining them, advancing pos.
// A short read is reported as io.ErrUnexpectedEOF so callers can classify
// truncation uniformly.
func (s *scanner) discardExact(n int64) error {
	var buf [32 * 1024]byte
	remaining := n
	for remaining > 0 {
		want := int64(len(buf))
		if want > remaining {
			want = remaining
		}
		nn, err := s.r.Read(buf[:want])
		s.pos += int64(nn)
		remaining -= int64(nn)
		if err != nil {
			if err == io.EOF && remaining > 0 {
				return io.ErrUnexpectedEOF
			}
			return err
		}
		if nn == 0 {
			return io.ErrUnexpectedEOF
		}
	}
	return nil
}

// readExtensionBlock reads and parses an extension record's payload and
// padding. The returned block is always non-nil. trunc is true when the
// payload itself was cut by end of input; in that case entries are parsed
// best-effort from the available prefix and the padding is not consumed.
func (s *scanner) readExtensionBlock(kind ExtensionKind, seq int, h *headerInfo) (*ExtensionBlock, bool, error) {
	payloadStart := s.pos
	eb := &ExtensionBlock{
		Kind:            kind,
		Sequence:        seq,
		HeaderOffset:    h.offset,
		HeaderRange:     Range{Start: h.offset, End: h.offset + BlockSize},
		PayloadOffset:   payloadStart,
		PayloadSize:     h.size,
		PayloadRange:    Range{Start: payloadStart, End: payloadStart + h.size},
		BindMemberIndex: -1,
	}

	if h.size > maxExtensionPayload {
		return nil, false, fmt.Errorf("%w: extension at offset %d declares payload %d bytes exceeding guard %d",
			ErrInvalidArchive, h.offset, h.size, maxExtensionPayload)
	}

	payload := make([]byte, h.size)
	n, readErr := s.readFull(payload)
	payload = payload[:n]
	if readErr != nil && readErr != io.ErrUnexpectedEOF && readErr != io.EOF {
		return eb, false, fmt.Errorf("blockarc: reading extension payload at offset %d: %w", payloadStart, readErr)
	}
	truncated := readErr == io.ErrUnexpectedEOF || (readErr == io.EOF && n < int(h.size))

	entries, framingComplete, perr := parsePaxEntries(payload, payloadStart)
	if perr != nil {
		return eb, false, perr
	}
	eb.Entries = entries
	if truncated {
		eb.Truncated = true
		eb.Complete = false
		eb.PaddedEnd = s.pos
		return eb, true, nil
	}
	if !framingComplete {
		return eb, false, fmt.Errorf("%w: extension payload at offset %d has a record declared beyond its %d payload bytes",
			ErrInvalidArchive, payloadStart, h.size)
	}

	pad := blockPadding(h.size)
	if err := s.discardExact(pad); err != nil {
		eb.Truncated = true
		eb.Complete = false
		eb.PaddedEnd = s.pos
		return eb, true, nil
	}
	eb.Complete = true
	eb.PaddedEnd = s.pos
	return eb, false, nil
}

// appendStrandedLocals moves fully-read pending local blocks into the report's
// unbound list with the given reason and detail. The caller's slice header is
// reset by the caller assigning the returned slice (the parameter is passed by
// pointer to keep that explicit).
func appendStrandedLocals(rep *Report, pending *[]*ExtensionBlock, reason, detail string) {
	for _, l := range *pending {
		rep.Unbound = append(rep.Unbound, &UnboundExtension{
			Reason: reason,
			Offset: l.HeaderOffset,
			Kind:   ExtensionLocal,
			Block:  l,
			Detail: detail,
		})
	}
	*pending = nil
}

func allZeroBytes(b []byte) bool {
	for _, x := range b {
		if x != 0 {
			return false
		}
	}
	return true
}
