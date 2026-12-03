// Package reassembly implements a bounded, overlap-aware frame reassembler
// for byte fragments arriving from several logical channels.
//
// Each fragment identifies a channel, a frame number and an offset. A frame's
// total length may remain unknown until a fragment marked Final arrives. Bytes
// covered by several fragments are stored once. A fragment whose bytes
// contradict bytes already stored for its frame causes only that frame to be
// discarded. Incomplete frames are evicted when the byte budget is exhausted;
// an evicted frame may only be rebuilt after an explicit restart (new
// generation) marker is supplied.
package reassembly

import (
	"errors"
	"sort"
	"sync"
)

const maxUint64 = ^uint64(0)

// ErrInvalidCapacity is returned by New for a non-positive byte budget.
var ErrInvalidCapacity = errors.New("reassembly: capacity must be positive")

// Fragment is one potentially out-of-order piece of a frame.
//
// Offset is the byte position of Data[0] inside the frame. Final reports that
// this fragment contains the last byte of the frame (or, with empty Data, that
// the frame ends at Offset); the frame total is then Offset + len(Data).
//
// Restart is an explicit new-generation marker. It is required to make a
// reclaimed frame usable again. It may also be used to deliberately abandon
// an active partial frame and start a new generation.
type Fragment struct {
	Channel uint32
	Frame   uint32
	Offset  uint64
	Data    []byte
	Final   bool
	Restart bool
}

// CompletedFrame is a fully reassembled frame. Data is owned by the caller.
type CompletedFrame struct {
	Channel uint32
	Frame   uint32
	Total   uint64
	Data    []byte
}

// ReclaimEvent reports an incomplete frame evicted under memory pressure.
// BytesFreed is the number of distinct payload bytes released.
type ReclaimEvent struct {
	Channel    uint32
	Frame      uint32
	BytesFreed int
}

// DiscardReason explains why a frame was discarded.
type DiscardReason string

const (
	// DiscardContradictoryOverlap means a fragment disagreed with bytes that
	// had already been stored for the same frame.
	DiscardContradictoryOverlap DiscardReason = "contradictory-overlap"
	// DiscardOutOfBounds means a fragment lay outside the already known frame
	// total.
	DiscardOutOfBounds DiscardReason = "out-of-bounds"
	// DiscardTotalConflict means a Final fragment declared a total different
	// from one already established for the frame.
	DiscardTotalConflict DiscardReason = "total-conflict"
	// DiscardEarlierOutOfBounds means that once a total became known, a
	// previously stored fragment was found to extend past it.
	DiscardEarlierOutOfBounds DiscardReason = "earlier-fragment-outside-total"
	// DiscardTotalExceedsCapacity means the declared frame total can never fit
	// in the configured byte budget.
	DiscardTotalExceedsCapacity DiscardReason = "total-exceeds-capacity"
	// DiscardCannotFit means adding the fragment would exceed the byte budget
	// even after every other incomplete frame was reclaimed.
	DiscardCannotFit DiscardReason = "cannot-fit-in-capacity"
	// DiscardRestarted means an active partial frame was abandoned because a
	// Restart fragment opened a new generation.
	DiscardRestarted DiscardReason = "restarted"
)

// DiscardEvent reports a frame dropped as a whole. BytesFreed is the number of
// payload bytes released by dropping it.
type DiscardEvent struct {
	Channel    uint32
	Frame      uint32
	BytesFreed int
	Reason     DiscardReason
}

// Result is the observable outcome of one Push.
type Result struct {
	Completed []CompletedFrame
	Reclaimed []ReclaimEvent
	Discarded []DiscardEvent
	// Ignored counts fragments that carried no information, or that targeted
	// a closed frame without a Restart marker.
	Ignored int
}

type frameKey struct {
	channel uint32
	frame   uint32
}

type piece struct {
	start uint64
	data  []byte
}

func (p piece) end() uint64 { return p.start + uint64(len(p.data)) }

type frameState struct {
	channel    uint32
	frame      uint32
	pieces     []piece // sorted, non-overlapping, each non-empty
	used       int
	total      uint64
	hasTotal   bool
	lastGrowth uint64 // receive tick of the last fragment that added new bytes
}

// Receiver reassembles fragments within a fixed payload-byte budget.
// It is safe for concurrent use.
type Receiver struct {
	mu       sync.Mutex
	capacity int
	tick     uint64
	frames   map[frameKey]*frameState
	closed   map[frameKey]struct{} // reclaimed/completed frames awaiting Restart
	used     int
	byChan   map[uint32]int
}

// New creates a Receiver whose pinned payload budget is capacity distinct
// bytes across all incomplete frames.
func New(capacity int) (*Receiver, error) {
	if capacity <= 0 {
		return nil, ErrInvalidCapacity
	}
	return &Receiver{
		capacity: capacity,
		frames:   make(map[frameKey]*frameState),
		closed:   make(map[frameKey]struct{}),
		byChan:   make(map[uint32]int),
	}, nil
}

// Capacity returns the configured payload byte budget.
func (r *Receiver) Capacity() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.capacity
}

// Usage returns the number of distinct payload bytes currently held for
// incomplete frames.
func (r *Receiver) Usage() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.used
}

// IncompleteFrames returns the number of tracked incomplete frames.
func (r *Receiver) IncompleteFrames() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return len(r.frames)
}

// ChannelUsage returns the distinct payload bytes currently held by incomplete
// frames on channel ch.
func (r *Receiver) ChannelUsage(ch uint32) int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.byChan[ch]
}

// Push feeds one fragment to the reassembler and returns everything that
// happened as a consequence: frames completed, frames reclaimed under memory
// pressure, and frames discarded.
func (r *Receiver) Push(f Fragment) Result {
	r.mu.Lock()
	defer r.mu.Unlock()

	r.tick++
	var res Result
	k := frameKey{channel: f.Channel, frame: f.Frame}

	// A fragment with no bytes and no end-of-frame information cannot convey
	// anything; do not let it create or refresh frame state. A restart marker
	// is still meaningful without payload.
	if len(f.Data) == 0 && !f.Final && !f.Restart {
		res.Ignored++
		return res
	}

	fs := r.frames[k]
	if f.Restart {
		// An explicit new-generation marker always abandons whatever the
		// previous generation left behind and reopens a closed frame.
		if fs != nil {
			oldBytes := fs.used
			r.removeFrame(fs)
			fs = nil
			res.Discarded = append(res.Discarded, DiscardEvent{
				Channel: f.Channel, Frame: f.Frame, BytesFreed: oldBytes, Reason: DiscardRestarted,
			})
		}
		delete(r.closed, k)
		if len(f.Data) == 0 && !f.Final {
			return res
		}
	}
	if fs == nil {
		if _, isClosed := r.closed[k]; isClosed {
			res.Ignored++
			return res
		}
		fs = &frameState{
			channel:    f.Channel,
			frame:      f.Frame,
			lastGrowth: r.tick,
		}
		r.frames[k] = fs
	}

	discard := func(reason DiscardReason, freed int) Result {
		r.removeFrame(fs)
		res.Discarded = append(res.Discarded, DiscardEvent{
			Channel: f.Channel, Frame: f.Frame, BytesFreed: freed, Reason: reason,
		})
		return res
	}

	end, ok := addEnd(f.Offset, len(f.Data))
	if !ok {
		return discard(DiscardOutOfBounds, fs.used)
	}

	// Validate positional information against any total already established.
	if fs.hasTotal {
		if f.Offset > fs.total || end > fs.total {
			return discard(DiscardOutOfBounds, fs.used)
		}
		if f.Final && end != fs.total {
			return discard(DiscardTotalConflict, fs.used)
		}
	}

	// A Final fragment establishes the total. Earlier fragments must now be
	// checked against it, including fragments stored before it arrived.
	if f.Final && !fs.hasTotal {
		if end > uint64(r.capacity) {
			return discard(DiscardTotalExceedsCapacity, fs.used)
		}
		for _, p := range fs.pieces {
			if p.end() > end {
				return discard(DiscardEarlierOutOfBounds, fs.used)
			}
		}
		fs.hasTotal = true
		fs.total = end
	}

	newBytes, conflict := fs.inspect(f.Offset, f.Data)
	if conflict {
		return discard(DiscardContradictoryOverlap, fs.used)
	}

	if newBytes > 0 {
		// A single frame cannot ever hold more than the whole budget, so there
		// is no point reclaiming other frames for it.
		if fs.used+newBytes > r.capacity {
			return discard(DiscardCannotFit, fs.used)
		}
		// Decide up front whether reclaiming can free enough. Evicting frames
		// for a fragment that still cannot fit would be wasted work, so emit
		// no reclaim events in that case.
		need := r.used + newBytes - r.capacity
		if need > r.used-fs.used {
			return discard(DiscardCannotFit, fs.used)
		}
		for r.used+newBytes > r.capacity {
			victim := r.pickVictim(fs)
			if victim == nil {
				break // unreachable given the check above
			}
			res.Reclaimed = append(res.Reclaimed, ReclaimEvent{
				Channel: victim.channel, Frame: victim.frame, BytesFreed: victim.used,
			})
			vk := frameKey{channel: victim.channel, frame: victim.frame}
			r.removeFrame(victim)
			r.closed[vk] = struct{}{}
		}
	}

	if added := fs.insert(f.Offset, f.Data); added != newBytes {
		// The two passes share identical geometry; a mismatch is an internal
		// invariant violation. Treat it as a contradiction rather than
		// corrupting accounting.
		return discard(DiscardContradictoryOverlap, fs.used)
	} else if added > 0 {
		fs.used += added
		r.used += added
		r.byChan[f.Channel] += added
		fs.lastGrowth = r.tick
	}

	if fs.hasTotal && fs.used == int(fs.total) {
		data := fs.assemble()
		res.Completed = append(res.Completed, CompletedFrame{
			Channel: f.Channel, Frame: f.Frame, Total: fs.total, Data: data,
		})
		r.removeFrame(fs)
		r.closed[k] = struct{}{}
	}

	return res
}

// addEnd computes offset+len and reports overflow.
func addEnd(offset uint64, n int) (uint64, bool) {
	if n < 0 || uint64(n) > maxUint64-offset {
		return 0, false
	}
	return offset + uint64(n), true
}

// inspect checks the overlap of [off, off+len(data)) with stored pieces.
// It returns the number of newly covered bytes and whether any overlapping
// byte disagrees with the stored value.
func (fs *frameState) inspect(off uint64, data []byte) (newBytes int, conflict bool) {
	end := off + uint64(len(data))
	cursor := off
	for _, p := range fs.pieces {
		ps, pe := p.start, p.end()
		if pe <= off {
			continue
		}
		if ps >= end {
			break
		}
		if ps > cursor {
			hi := ps
			if hi > end {
				hi = end
			}
			if hi > cursor {
				newBytes += int(hi - cursor)
			}
			cursor = hi
		}
		lo := off
		if ps > lo {
			lo = ps
		}
		hi := end
		if pe < hi {
			hi = pe
		}
		for i := uint64(0); i+lo < hi; i++ {
			if data[lo-off+i] != p.data[lo-ps+i] {
				return 0, true
			}
		}
		if pe > cursor {
			cursor = pe
		}
		if cursor >= end {
			break
		}
	}
	if cursor < end {
		newBytes += int(end - cursor)
	}
	return newBytes, false
}

// insert stores the portions of [off, off+len(data)) that are not already
// covered, copying the bytes. It returns the number inserted.
func (fs *frameState) insert(off uint64, data []byte) int {
	end := off + uint64(len(data))
	cursor := off
	var add []piece
	appendSpan := func(lo, hi uint64) {
		if lo >= hi {
			return
		}
		buf := make([]byte, int(hi-lo))
		copy(buf, data[lo-off:hi-off])
		add = append(add, piece{start: lo, data: buf})
	}
	for _, p := range fs.pieces {
		ps, pe := p.start, p.end()
		if pe <= off {
			continue
		}
		if ps >= end {
			break
		}
		if ps > cursor {
			hi := ps
			if hi > end {
				hi = end
			}
			appendSpan(cursor, hi)
		}
		if pe > cursor {
			cursor = pe
		}
		if cursor >= end {
			break
		}
	}
	if cursor < end {
		appendSpan(cursor, end)
	}
	if len(add) == 0 {
		return 0
	}
	n := 0
	for _, np := range add {
		n += len(np.data)
	}
	fs.pieces = append(fs.pieces, add...)
	sort.Slice(fs.pieces, func(i, j int) bool {
		return fs.pieces[i].start < fs.pieces[j].start
	})
	return n
}

func (fs *frameState) assemble() []byte {
	out := make([]byte, int(fs.total))
	for _, p := range fs.pieces {
		copy(out[p.start:], p.data)
	}
	return out
}

// pickVictim chooses an incomplete frame to reclaim under memory pressure.
// Channels are ranked by the distinct bytes they hold, most occupied first,
// with the smaller channel number breaking a usage tie. Within the winning
// channel the frame that has gone longest without adding new bytes is chosen,
// with the smaller frame number breaking a staleness tie. The frame currently
// being extended is never chosen as a victim; if it is the only frame on the
// most occupied channel, the next channel is considered instead.
func (r *Receiver) pickVictim(exclude *frameState) *frameState {
	usage := make(map[uint32]int)
	for _, fs := range r.frames {
		if fs.used == 0 {
			continue
		}
		usage[fs.channel] += fs.used
	}
	for len(usage) > 0 {
		var bestCh uint32
		var bestUse int
		first := true
		for ch, u := range usage {
			if first || u > bestUse || (u == bestUse && ch < bestCh) {
				bestCh, bestUse, first = ch, u, false
			}
		}
		var victim *frameState
		for _, fs := range r.frames {
			if fs == exclude || fs.used == 0 || fs.channel != bestCh {
				continue
			}
			if victim == nil ||
				fs.lastGrowth < victim.lastGrowth ||
				(fs.lastGrowth == victim.lastGrowth && fs.frame < victim.frame) {
				victim = fs
			}
		}
		if victim != nil {
			return victim
		}
		delete(usage, bestCh)
	}
	return nil
}

func (r *Receiver) removeFrame(fs *frameState) {
	k := frameKey{channel: fs.channel, frame: fs.frame}
	if _, ok := r.frames[k]; !ok || r.frames[k] != fs {
		return
	}
	delete(r.frames, k)
	r.used -= fs.used
	if fs.used > 0 {
		if u := r.byChan[fs.channel] - fs.used; u > 0 {
			r.byChan[fs.channel] = u
		} else {
			delete(r.byChan, fs.channel)
		}
	}
}
