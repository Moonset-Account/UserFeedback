package blockdelta

import (
	"bytes"
	"errors"
	"sort"
)

// Operation classes emitted in a synthesized difference. Their integer
// values define the ordering used when reporting classes.
const (
	// OpRelease punches a hole: the target block becomes unallocated and
	// reads back as zero.
	OpRelease uint8 = 1
	// OpZero writes explicit zero bytes and keeps the block physically
	// allocated.
	OpZero uint8 = 2
	// OpWrite writes explicit payload bytes and keeps the block physically
	// allocated.
	OpWrite uint8 = 3
)

// Segment is one minimal, address-ascending operation run of the synthesized
// difference. Adjacent segments always differ in operation class; equal-class
// neighbors have been joined.
type Segment struct {
	// Start and End are block indices, half-open [Start, End).
	Start uint64
	End   uint64
	// Op is one of OpRelease, OpZero, OpWrite.
	Op uint8
	// Payload holds (End-Start)*BlockSize bytes for OpWrite and is nil for
	// OpRelease and OpZero. It must not be modified by the caller.
	Payload []byte
}

// StartOffset is the byte offset of the segment's first block.
func (s Segment) StartOffset(blockSize uint64) uint64 {
	return s.Start * blockSize
}

// LengthBytes is the byte length of the covered interval.
func (s Segment) LengthBytes(blockSize uint64) uint64 {
	return (s.End - s.Start) * blockSize
}

// AncestorBlock describes one non-hole block of the ancestor's sparse block
// directory. Zero-filled allocated blocks are expressed with Data == nil;
// explicit payload blocks provide Data of exactly BlockSize bytes.
type AncestorBlock struct {
	Address uint64
	Data    []byte
}

// Volume is a sparse block volume: an ancestor plus optionally the state of
// one clone after its ordered mutation stream.
type Volume struct {
	blockSize uint64
	domainEnd uint64
	blocks    *intervalMap
}

// NewVolume builds the ancestor from its sparse block directory. Entries
// outside the domain, with bad payload lengths, or at duplicate addresses
// (the directory must be sparse) are rejected.
func NewVolume(blockSize, domainEnd uint64, blocks []AncestorBlock) (*Volume, error) {
	if blockSize == 0 {
		return nil, errors.New("blockdelta: block size must be non-zero")
	}
	if domainEnd == 0 {
		return nil, errors.New("blockdelta: domain end must be non-zero")
	}
	v := &Volume{
		blockSize: blockSize,
		domainEnd: domainEnd,
		blocks:    newIntervalMap(blockSize, domainEnd),
	}
	seen := make(map[uint64]struct{}, len(blocks))
	for _, b := range blocks {
		if b.Address >= domainEnd {
			return nil, errors.New("blockdelta: ancestor block outside domain")
		}
		if _, dup := seen[b.Address]; dup {
			return nil, errors.New("blockdelta: duplicate ancestor block")
		}
		seen[b.Address] = struct{}{}
		if b.Data == nil {
			if err := v.blocks.insert(b.Address, b.Address+1, stateZero, nil); err != nil {
				return nil, err
			}
			continue
		}
		if uint64(len(b.Data)) != blockSize {
			return nil, errors.New("blockdelta: ancestor block payload has wrong size")
		}
		if isAllZero(b.Data) {
			if err := v.blocks.insert(b.Address, b.Address+1, stateZero, nil); err != nil {
				return nil, err
			}
		} else {
			if err := v.blocks.insert(b.Address, b.Address+1, stateData, b.Data); err != nil {
				return nil, err
			}
		}
	}
	return v, nil
}

// BlockSize returns the volume's block size in bytes.
func (v *Volume) BlockSize() uint64 { return v.blockSize }

// DomainEnd returns the exclusive upper bound of the block address domain.
func (v *Volume) DomainEnd() uint64 { return v.domainEnd }

// Clone returns an independent copy of the volume to receive a mutation
// stream. The original volume is untouched.
func (v *Volume) Clone() *Volume {
	cp := &Volume{
		blockSize: v.blockSize,
		domainEnd: v.domainEnd,
		blocks: &intervalMap{
			blockSize: v.blockSize,
			domainEnd: v.domainEnd,
		},
	}
	cp.blocks.segs = make([]seg, len(v.blocks.segs))
	for i, s := range v.blocks.segs {
		cp.blocks.segs[i] = seg{
			start: s.start,
			end:   s.end,
			state: s.state,
			off:   s.off,
		}
		if s.buf != nil {
			cp.blocks.segs[i].buf = append([]byte(nil), s.buf...)
		}
	}
	return cp
}

// StreamOp is one ordered mutation of a clone stream. Half-open block
// interval [Start, End); Payload is required for StreamWrite with exactly
// (End-Start)*BlockSize bytes, and ignored otherwise.
type StreamOp struct {
	Op      uint8 // OpRelease, OpZero, OpWrite
	Start   uint64
	End     uint64
	Payload []byte
}

// Apply executes an ordered mutation stream against the volume. Operations
// are applied in order; later operations overwrite earlier ones on overlap.
func (v *Volume) Apply(ops []StreamOp) error {
	for _, op := range ops {
		if op.Start >= op.End {
			return errors.New("blockdelta: empty stream interval")
		}
		if op.End > v.domainEnd {
			return errors.New("blockdelta: stream interval exceeds domain")
		}
		switch op.Op {
		case OpRelease:
			if err := v.blocks.insert(op.Start, op.End, stateHole, nil); err != nil {
				return err
			}
		case OpZero:
			if err := v.blocks.insert(op.Start, op.End, stateZero, nil); err != nil {
				return err
			}
		case OpWrite:
			need := (op.End - op.Start) * v.blockSize
			if uint64(len(op.Payload)) != need {
				return errors.New("blockdelta: stream write payload has wrong size")
			}
			state := stateData
			if isAllZero(op.Payload) {
				// Explicit zero writes normalize to the allocated-zero state.
				state = stateZero
			}
			if err := v.blocks.insert(op.Start, op.End, state, op.Payload); err != nil {
				return err
			}
		default:
			return errors.New("blockdelta: unknown stream operation")
		}
	}
	return nil
}

// Synthesize computes the minimal address-ascending segment sequence that
// transforms left into right. Both volumes must share block size and domain.
// anchorAddrs are blocks that must be physically allocated in the result:
// a right-side hole at an anchor is emitted as OpZero instead of OpRelease.
func Synthesize(left, right *Volume, anchorAddrs []uint64) ([]Segment, error) {
	if left == nil || right == nil {
		return nil, errors.New("blockdelta: nil volume")
	}
	if left.blockSize != right.blockSize || left.domainEnd != right.domainEnd {
		return nil, errors.New("blockdelta: volume geometries differ")
	}
	anchors := append([]uint64(nil), anchorAddrs...)
	sort.Slice(anchors, func(i, j int) bool { return anchors[i] < anchors[j] })
	for _, a := range anchors {
		if a >= left.domainEnd {
			return nil, errors.New("blockdelta: anchor outside domain")
		}
	}
	if hasDup(anchors) {
		return nil, errors.New("blockdelta: duplicate anchor")
	}

	out := make([]Segment, 0)
	emit := func(start, end uint64, class uint8, payload []byte) {
		if start >= end || class == 0 {
			return
		}
		if class == OpWrite && uint64(len(payload)) != (end-start)*left.blockSize {
			panic("blockdelta: internal payload length mismatch")
		}
		if n := len(out); n > 0 &&
			out[n-1].End == start && out[n-1].Op == class {
			out[n-1].End = end
			if class == OpWrite {
				merged := make([]byte, len(out[n-1].Payload)+len(payload))
				copy(merged, out[n-1].Payload)
				copy(merged[len(out[n-1].Payload):], payload)
				out[n-1].Payload = merged
			}
			return
		}
		out = append(out, Segment{Start: start, End: end, Op: class, Payload: payload})
	}

	ai := 0
	pos := uint64(0)
	for pos < left.domainEnd {
		lSeg := left.blocks.stateAt(pos)
		rSeg := right.blocks.stateAt(pos)
		end := lSeg.end
		if rSeg.end < end {
			end = rSeg.end
		}
		if end <= pos {
			panic("blockdelta: non-advancing synthesis cursor")
		}

		// Next anchor at or after pos, if it lies inside [pos, end).
		for ai < len(anchors) && anchors[ai] < pos {
			ai++
		}

		classify := func(lo, hi uint64, anchored bool) uint8 {
			ls2 := left.blocks.stateAt(lo)
			rs2 := right.blocks.stateAt(lo)
			// Anchors must be physically allocated even when both sides are
			// holes: emit an explicit zero write rather than a no-op.
			if anchored && rs2.state == stateHole {
				return OpZero
			}
			if statesEqual(ls2, rs2, left.blockSize) {
				return 0
			}
			switch rs2.state {
			case stateHole:
				return OpRelease
			case stateZero:
				return OpZero
			default:
				if ls2.state == stateData && ls2.end > lo &&
					rs2.state == stateData && rs2.end > lo &&
					bytes.Equal(
						payloadFor(ls2, lo, lo+1, left.blockSize),
						payloadFor(rs2, lo, lo+1, left.blockSize)) {
					return 0
				}
				return OpWrite
			}
		}

		// Split [pos, end) at every anchor inside it. Each sub-range is
		// classified once; anchor addresses are processed as single-block
		// anchored ranges so they keep physical allocation.
		cursor := pos
		for ai < len(anchors) && anchors[ai] < end {
			anchor := anchors[ai]
			if anchor > cursor {
				class := classify(cursor, anchor, false)
				if class != 0 {
					var payload []byte
					if class == OpWrite {
						payload = payloadFor(right.blocks.stateAt(cursor), cursor, anchor, left.blockSize)
					}
					emit(cursor, anchor, class, payload)
				}
			}
			class := classify(anchor, anchor+1, true)
			if class != 0 {
				var payload []byte
				if class == OpWrite {
					payload = payloadFor(right.blocks.stateAt(anchor), anchor, anchor+1, left.blockSize)
				}
				emit(anchor, anchor+1, class, payload)
			}
			cursor = anchor + 1
			ai++
		}
		if cursor < end {
			class := classify(cursor, end, false)
			if class != 0 {
				var payload []byte
				if class == OpWrite {
					payload = payloadFor(right.blocks.stateAt(cursor), cursor, end, left.blockSize)
				}
				emit(cursor, end, class, payload)
			}
		}
		pos = end
	}
	return out, nil
}

// statesEqual reports whether two blocks carry identical allocation state
// and payload. blockSize is needed to read a data segment's window.
func statesEqual(a, b seg, blockSize uint64) bool {
	if a.state != b.state {
		return false
	}
	if a.state != stateData {
		return true
	}
	return bytes.Equal(a.payload(blockSize), b.payload(blockSize))
}

// payloadFor extracts the payload bytes covering [lo, hi) from a data
// segment known to span that interval.
func payloadFor(s seg, lo, hi, blockSize uint64) []byte {
	from := s.off + (lo-s.start)*blockSize
	to := from + (hi-lo)*blockSize
	return s.buf[from:to]
}

func isAllZero(b []byte) bool {
	for _, c := range b {
		if c != 0 {
			return false
		}
	}
	return true
}

func hasDup(sorted []uint64) bool {
	for i := 1; i < len(sorted); i++ {
		if sorted[i] == sorted[i-1] {
			return true
		}
	}
	return false
}
