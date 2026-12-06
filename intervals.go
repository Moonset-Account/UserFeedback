// Package blockdelta synthesizes a minimal left-clone to right-clone
// difference from a common sparse ancestor volume and two ordered clone
// mutation streams.
//
// The sparse address domain can be far larger than any materialized bitmap;
// all internal structures are interval based. A block address is a block
// index; BlockSize converts it to a byte offset.
package blockdelta

import (
	"errors"
	"sort"
)

// State classes for a block.
const (
	stateHole = iota // unallocated; reads back as zero
	stateZero        // physically allocated and filled with zero
	stateData        // physically allocated with explicit payload
)

// seg is a half-open interval [start, end) of consecutive block indices
// sharing one state. A data segment never owns a sub-slice of another
// segment: buf always holds the full backing payload of this segment's
// logical write, and the visible bytes are buf[off : off+(end-start)*bs].
// Splits share one backing buffer with distinct offsets; coalescing two
// data segments is therefore valid only when they share the same buffer.
type seg struct {
	start uint64
	end   uint64
	state int
	buf   []byte
	off   uint64
}

// payload returns the visible payload bytes of a data segment.
func (s seg) payload(blockSize uint64) []byte {
	length := (s.end - s.start) * blockSize
	return s.buf[s.off : s.off+length]
}

// intervalMap is a run-length encoded map over block indices. The whole
// address domain [0, domainEnd) is always covered; uncovered regions are
// implicitly holes.
type intervalMap struct {
	blockSize uint64
	domainEnd uint64
	segs      []seg
}

func newIntervalMap(blockSize, domainEnd uint64) *intervalMap {
	if blockSize == 0 {
		panic("blockdelta: block size must be non-zero")
	}
	if domainEnd == 0 {
		panic("blockdelta: domain end must be non-zero")
	}
	return &intervalMap{
		blockSize: blockSize,
		domainEnd: domainEnd,
		segs:      []seg{{start: 0, end: domainEnd, state: stateHole}},
	}
}

// insert overwrites the half-open interval [start, end). payload is only
// meaningful for stateData and must contain (end-start)*blockSize bytes.
func (m *intervalMap) insert(start, end uint64, state int, payload []byte) error {
	if start >= end {
		return errors.New("blockdelta: empty interval")
	}
	if end > m.domainEnd {
		return errors.New("blockdelta: interval exceeds address domain")
	}
	if state == stateData {
		need := (end - start) * m.blockSize
		if uint64(len(payload)) != need {
			return errors.New("blockdelta: payload size does not match interval")
		}
	}

	// Build a fresh tiling; never alias m.segs while constructing it.
	out := make([]seg, 0, len(m.segs)+2)
	replacement := seg{start: start, end: end, state: state}
	if state == stateData {
		// Copy so later mutation of the caller's buffer cannot change history.
		replacement.buf = append([]byte(nil), payload...)
	}

	for _, s := range m.segs {
		switch {
		case s.end <= start:
			// Entirely before the inserted interval.
			out = append(out, s)
		case s.start >= end:
			// Entirely after the inserted interval.
			out = append(out, s)
		case s.start < start && s.end > end:
			// The inserted interval sits inside s: split into prefix and
			// suffix, both windows of s's backing buffer. The replacement
			// itself is inserted once after the loop.
			out = append(out, seg{
				start: s.start,
				end:   start,
				state: s.state,
				buf:   s.buf,
				off:   s.off,
			})
			out = append(out, seg{
				start: end,
				end:   s.end,
				state: s.state,
				buf:   s.buf,
				off:   s.off + (end-s.start)*m.blockSize,
			})
		case s.start < start && s.end <= end:
			// Overlaps only on the left: keep s's prefix before start.
			out = append(out, seg{
				start: s.start,
				end:   start,
				state: s.state,
				buf:   s.buf,
				off:   s.off,
			})
		case s.start >= start && s.end > end:
			// Overlaps only on the right: keep s's suffix after end.
			out = append(out, seg{
				start: end,
				end:   s.end,
				state: s.state,
				buf:   s.buf,
				off:   s.off + (end-s.start)*m.blockSize,
			})
		default:
			// s is fully covered by [start, end): drop it.
		}
	}

	// Emit the replacement exactly once, immediately before the first segment
	// starting at or after end, or at the tail when none exists.
	pos := sort.Search(len(out), func(i int) bool {
		return out[i].start >= end
	})
	out = append(out, seg{})
	copy(out[pos+1:], out[pos:])
	out[pos] = replacement

	m.segs = out
	m.coalesce()
	return nil
}

// coalesce merges adjacent segments with identical state. Data segments
// join only when they describe two adjacent windows of one backing buffer,
// which is established via buffer identity plus offset arithmetic rather
// than pointer proximity heuristics.
func (m *intervalMap) coalesce() {
	if len(m.segs) < 2 {
		return
	}
	out := make([]seg, 0, len(m.segs))
	out = append(out, m.segs[0])
	for i := 1; i < len(m.segs); i++ {
		cur := m.segs[i]
		last := &out[len(out)-1]
		joinable := last.end == cur.start && last.state == cur.state
		if joinable && last.state == stateData {
			lastLen := (last.end - last.start) * m.blockSize
			joinable = sameBackingArray(last.buf, cur.buf) &&
				cur.off == last.off+lastLen
		}
		if joinable {
			last.end = cur.end
		} else {
			out = append(out, cur)
		}
	}
	m.segs = out
}

// sameBackingArray reports whether two slices share one underlying array.
func sameBackingArray(a, b []byte) bool {
	if len(a) == 0 || len(b) == 0 {
		return false
	}
	return cap(a) > 0 && cap(b) > 0 && &a[:1][0] == &b[:1][0]
}

// stateAt returns the segment containing addr. The caller must pass an
// address inside the domain.
func (m *intervalMap) stateAt(addr uint64) seg {
	idx := sort.Search(len(m.segs), func(i int) bool {
		return m.segs[i].start > addr
	})
	if idx == 0 {
		return m.segs[0]
	}
	return m.segs[idx-1]
}

// checkCoverage verifies the segments form one gap-free, non-overlapping
// tiling of [0, domainEnd). It is used by the test suite.
func (m *intervalMap) checkCoverage() error {
	if len(m.segs) == 0 {
		return errors.New("blockdelta: empty segment set")
	}
	if m.segs[0].start != 0 {
		return errors.New("blockdelta: coverage does not start at zero")
	}
	for i, s := range m.segs {
		if s.start >= s.end {
			return errors.New("blockdelta: empty or inverted segment")
		}
		if i > 0 && s.start != m.segs[i-1].end {
			return errors.New("blockdelta: gap or overlap between segments")
		}
		if s.state == stateData {
			length := (s.end - s.start) * m.blockSize
			if s.off+length > uint64(len(s.buf)) {
				return errors.New("blockdelta: data window exceeds backing buffer")
			}
		}
	}
	if m.segs[len(m.segs)-1].end != m.domainEnd {
		return errors.New("blockdelta: coverage does not reach domain end")
	}
	return nil
}
