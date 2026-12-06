package bodysig

// Canonicalization model
//
// The chunks are flattened first, so chunk boundaries never change the
// result. Bytes inside a line are kept as they are, except for relaxed mode,
// which folds every run of SP/TAB between two non-space characters into one
// SP and deletes the SP/TAB at the end of each line.
//
// End of body: the maximal trailing run of line endings after the last
// content byte is replaced by exactly one CRLF. "Content" is the last byte
// that is neither a line ending nor, in relaxed mode, deleted trailing
// whitespace, so whitespace-only lines do not hold a run open. A trailing
// lone CR or lone LF becomes CRLF that way. A body ending in content without
// a line ending gains none. Interior line endings are never rewritten.
//
// All-empty: a body with no content byte (zero bytes, or only CR/LF bytes,
// or in relaxed mode only whitespace and line endings) canonicalizes to one
// CRLF in strict mode and to the empty string in relaxed mode.
//
// The collapsed tail keeps its first line ending as the CRLF's source; the
// further line endings of the run are deleted. This keeps coverage precise:
// the canonical line ending traces back to the first source ending, while the
// removed empty lines are reported as deleted bytes.

const (
	kindVerbatim uint8 = iota
	kindFold
	kindDeleted
	kindEOL
)

type piece struct {
	kind uint8
	// canon is the canonical output; empty for kindDeleted.
	canon []byte
	// hasSrc reports whether src is meaningful.
	hasSrc bool
	// src is the absolute source span in the flattened input.
	src Span
	// sourceBytes is the number of source bytes consumed. It can exceed
	// len(canon) for a folded run.
	sourceBytes int
	// synthesized marks a canonical CRLF with no source bytes at all.
	synthesized bool
}

func isEOL(b byte) bool { return b == '\r' || b == '\n' }

func isWSP(b byte) bool { return b == ' ' || b == '\t' }

func normalize(chunks [][]byte, mode Mode) ([]byte, []Segment) {
	data := flatten(chunks)
	pieces := scan(data, mode)
	pieces = collapse(pieces, mode, len(data) == 0)
	var canon []byte
	for _, p := range pieces {
		canon = append(canon, p.canon...)
	}
	return canon, segments(pieces)
}

// scan emits content pieces and one kindEOL piece per line ending.
func scan(data []byte, mode Mode) []piece {
	var pieces []piece
	for i := 0; i < len(data); {
		if isEOL(data[i]) {
			n := 1
			if data[i] == '\r' && i+1 < len(data) && data[i+1] == '\n' {
				n = 2
			}
			pieces = append(pieces, piece{
				kind:        kindEOL,
				canon:       data[i : i+n],
				hasSrc:      true,
				src:         Span{i, i + n},
				sourceBytes: n,
			})
			i += n
			continue
		}
		j := i
		for j < len(data) && !isEOL(data[j]) {
			j++
		}
		if mode == Strict {
			pieces = append(pieces, piece{
				kind:        kindVerbatim,
				canon:       data[i:j],
				hasSrc:      true,
				src:         Span{i, j},
				sourceBytes: j - i,
			})
		} else {
			pieces = append(pieces, relaxedRun(data, i, j)...)
		}
		i = j
	}
	return pieces
}

// relaxedRun turns the non-EOL byte run [from,to) into pieces.
func relaxedRun(data []byte, from, to int) []piece {
	var out []piece
	p := from
	for p < to {
		if isWSP(data[p]) {
			q := p
			for q < to && isWSP(data[q]) {
				q++
			}
			if q == to {
				// Whitespace at the end of a line or of the body: deleted,
				// the whole run as its source.
				out = append(out, piece{
					kind:        kindDeleted,
					hasSrc:      true,
					src:         Span{p, q},
					sourceBytes: q - p,
				})
			} else {
				// Interior run: folded into one SP. The segment keeps the
				// complete run as its source.
				out = append(out, piece{
					kind:        kindFold,
					canon:       []byte(" "),
					hasSrc:      true,
					src:         Span{p, q},
					sourceBytes: q - p,
				})
			}
			p = q
			continue
		}
		q := p
		for q < to && !isWSP(data[q]) {
			q++
		}
		out = append(out, piece{
			kind:        kindVerbatim,
			canon:       data[p:q],
			hasSrc:      true,
			src:         Span{p, q},
			sourceBytes: q - p,
		})
		p = q
	}
	return out
}

// collapse applies the end-of-body rules.
func collapse(pieces []piece, mode Mode, zeroBytes bool) []piece {
	content := lastContent(pieces)

	if content < 0 {
		if mode == Relaxed {
			// All-empty relaxed: empty string, every line ending deleted.
			for i := range pieces {
				if pieces[i].kind == kindEOL {
					pieces[i].kind = kindDeleted
					pieces[i].canon = nil
				}
			}
			return pieces
		}
		// All-empty strict: one CRLF. A zero-byte body synthesizes it; a
		// body of only line endings keeps its first ending as the source.
		if zeroBytes {
			return []piece{{
				kind:        kindEOL,
				canon:       []byte("\r\n"),
				synthesized: true,
			}}
		}
		kept := false
		for i := range pieces {
			if pieces[i].kind != kindEOL {
				continue
			}
			if !kept {
				kept = true
				pieces[i].canon = []byte("\r\n")
				continue
			}
			pieces[i].kind = kindDeleted
			pieces[i].canon = nil
		}
		return pieces
	}

	// Keep the first line ending after the last content as CRLF; delete the
	// other line endings of the trailing run. Deleted whitespace pieces are
	// not line endings and stay untouched.
	kept := false
	for i := content + 1; i < len(pieces); i++ {
		if pieces[i].kind != kindEOL {
			continue
		}
		if !kept {
			kept = true
			pieces[i].canon = []byte("\r\n")
			continue
		}
		pieces[i].kind = kindDeleted
		pieces[i].canon = nil
	}
	return pieces
}

// lastContent returns the index of the last piece carrying content.
// Whitespace deleted by relaxed mode carries none; a folded SP always sits
// between non-space characters, so it is content.
func lastContent(pieces []piece) int {
	last := -1
	for i := range pieces {
		switch pieces[i].kind {
		case kindVerbatim, kindFold:
			if len(pieces[i].canon) > 0 {
				last = i
			}
		}
	}
	return last
}

func flatten(chunks [][]byte) []byte {
	n := 0
	for _, c := range chunks {
		n += len(c)
	}
	data := make([]byte, 0, n)
	for _, c := range chunks {
		data = append(data, c...)
	}
	return data
}

func segments(pieces []piece) []Segment {
	segs := make([]Segment, 0, len(pieces))
	for _, p := range pieces {
		s := Segment{
			Canon:       p.canon,
			Folded:      p.kind == kindFold,
			Deleted:     p.kind == kindDeleted,
			Synthesized: p.synthesized,
			SourceBytes: p.sourceBytes,
		}
		if p.hasSrc {
			s.Source = []Span{p.src}
		}
		segs = append(segs, s)
	}
	return segs
}
