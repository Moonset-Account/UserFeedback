package bodysig

// Coverage maps canonical positions back to the preserved original bytes.

// splittable reports whether a segment is a byte-for-byte copy of one
// contiguous source span, so a partially covered prefix maps one source byte
// for one canonical byte. This holds for copied text and for a real CRLF; a
// folded run, a rewritten bare LF, a collapsed tail and a synthesized line
// ending are atomic.
func (s Segment) splittable() bool {
	if s.Synthesized || s.Folded || s.Deleted {
		return false
	}
	if len(s.Source) != 1 {
		return false
	}
	if s.Source[0].Len() != len(s.Canon) {
		return false
	}
	return s.SourceBytes == len(s.Canon)
}

// coverage returns the source spans behind the first n canonical bytes.
func coverage(segs []Segment, n int) []Span {
	var raw []Span
	pos := 0
	for _, s := range segs {
		if pos >= n {
			break
		}
		if len(s.Canon) == 0 || len(s.Source) == 0 {
			continue
		}
		if s.splittable() {
			take := n - pos
			if take > len(s.Canon) {
				take = len(s.Canon)
			}
			raw = append(raw, Span{s.Source[0].Start, s.Source[0].Start + take})
		} else {
			// Atomic piece: covering any canonical byte covers all its source
			// bytes. For a folded run this is exactly the requirement that a
			// folded whitespace run be traceable to all of its sources.
			raw = append(raw, s.Source...)
		}
		pos += len(s.Canon)
	}
	return merge(raw)
}

// merge coalesces overlapping or adjacent spans, keeping ascending order.
func merge(spans []Span) []Span {
	if len(spans) == 0 {
		return nil
	}
	for i := 1; i < len(spans); i++ {
		for j := i; j > 0 && spans[j].Start < spans[j-1].Start; j-- {
			spans[j], spans[j-1] = spans[j-1], spans[j]
		}
	}
	out := spans[:1]
	for _, s := range spans[1:] {
		last := &out[len(out)-1]
		if s.Start <= last.End {
			if s.End > last.End {
				last.End = s.End
			}
			continue
		}
		out = append(out, s)
	}
	return out
}
