package tscompress

import (
	"math/bits"
	"sort"
)

// Encoding format (written MSB-first into a byte stream):
//
//	restart point : the raw 64-bit value; the previous XOR window is cleared.
//	equal values  : a single 0 bit.
//	different,
//	reuse window  : "10" followed by the full previous window's worth of
//	                meaningful bits (leading/trailing zero bits omitted).
//	different,
//	new window    : "11", 6-bit leading-zero count L, 6-bit (S-1) where S is
//	                the number of meaningful bits, then those S bits.
//
// A window (L, S) covers an XOR value when all of its set bits lie inside
// the S middle bits, i.e. the value has at least L leading zeros and at
// least 64-L-S trailing zeros.
const (
	headerEqual    = 1 // "0"
	headerTag      = 2 // "10" reuse, "11" new window
	newWindowFixed = headerTag + 6 + 6
	rawValueBits   = 64
)

// Options configures an encoding.
type Options struct {
	// MaxReplay is the maximum number of adjacent differences that may be
	// replayed to reach any sample during random access. Every segment
	// therefore contains at most MaxReplay+1 samples.
	MaxReplay int
	// IndexBits is the fixed per-restart-point index cost, counted in bits
	// alongside the compressed stream when minimizing the total size.
	IndexBits int
}

// IndexEntry locates one restart point: sample number and its bit offset
// inside the compressed stream.
type IndexEntry struct {
	SampleNumber int
	BitOffset    int
}

// Archive is an encoded sample sequence plus its restart-point index.
type Archive struct {
	data      []byte
	index     []IndexEntry
	count     int
	dataBits  int
	indexBits int
	totalBits int
	maxReplay int
}

// Data returns the packed bit stream (trailing unused bits in the last
// byte, if any, are zero).
func (a *Archive) Data() []byte { return a.data }

// Index returns the restart-point index in sample-number order.
func (a *Archive) Index() []IndexEntry { return a.index }

// Count returns the number of encoded samples.
func (a *Archive) Count() int { return a.count }

// DataBits returns the length of the compressed stream in bits.
func (a *Archive) DataBits() int { return a.dataBits }

// IndexBits returns the total index cost in bits.
func (a *Archive) IndexBits() int { return a.indexBits }

// TotalBits returns DataBits + IndexBits: the minimized objective.
func (a *Archive) TotalBits() int { return a.totalBits }

// MaxReplay returns the configured replay bound K.
func (a *Archive) MaxReplay() int { return a.maxReplay }

// xorInfo describes the set-bit span of an XOR value.
type xorInfo struct {
	leading  int // number of leading zero bits
	trailing int // number of trailing zero bits
	sig      int // number of meaningful bits: 64 - leading - trailing
}

func describeXOR(x uint64) xorInfo {
	if x == 0 {
		return xorInfo{}
	}
	lz := bits.LeadingZeros64(x)
	tz := bits.TrailingZeros64(x)
	return xorInfo{leading: lz, trailing: tz, sig: rawValueBits - lz - tz}
}

// Window states are keyed as L*65 + S (S ranges 1..64). noWindow marks the
// cleared-window state at a restart point.
const noWindow = -1

func windowKey(L, S int) int { return L*65 + S }

func decodeWindowKey(k int) (L, S int) { return k / 65, k % 65 }

// contains reports whether window (L, S) can hold XOR descriptor d.
func contains(L, S int, d xorInfo) bool {
	return d.leading >= L && d.trailing >= rawValueBits-L-S
}

func relax(m map[int]int, k, v int) {
	if old, ok := m[k]; !ok || v < old {
		m[k] = v
	}
}

// segmentCostTable computes, for every legal end e of a segment whose
// restart point is sample s (s <= e <= min(n-1, s+K)), the minimum number
// of bits spent inside the segment after the raw restart value. The raw
// 64-bit value and the per-restart index fee are excluded and handled by
// the outer DP.
func segmentCostTable(xd []xorInfo, s, K, n int) []int {
	maxE := s + K
	if maxE > n-1 {
		maxE = n - 1
	}
	cost := make([]int, maxE+1)
	// At the restart point no difference has been emitted and no window
	// exists yet.
	cur := map[int]int{noWindow: 0}
	cost[s] = 0
	for j := s + 1; j <= maxE; j++ {
		d := xd[j-1] // XOR between sample j-1 and sample j
		next := make(map[int]int)
		for k, c := range cur {
			if d.sig == 0 {
				// Identical adjacent values: one 0 bit, window preserved.
				relax(next, k, c+headerEqual)
				continue
			}
			// Reuse the previous window when it can hold this XOR.
			if k != noWindow {
				L, S := decodeWindowKey(k)
				if contains(L, S, d) {
					relax(next, k, c+headerTag+S)
				}
			}
			// Always legal: open a fresh window.
			nk := windowKey(d.leading, d.sig)
			relax(next, nk, c+newWindowFixed+d.sig)
		}
		cur = next
		best := -1
		for _, c := range cur {
			if best < 0 || c < best {
				best = c
			}
		}
		cost[j] = best
	}
	return cost
}

const inf = int(^uint(0) >> 1)

// planSegments runs the outer DP over restart-point placement. It returns
// the ordered list of segment-start sample numbers of a globally
// minimum-bit legal encoding.
func planSegments(xd []xorInfo, n, K, F int) []int {
	dp := make([]int, n+1)
	prev := make([]int, n+1)
	for i := 1; i <= n; i++ {
		dp[i] = inf
	}
	cache := map[int][]int{}
	for i := 1; i <= n; i++ {
		// Segment [s, i-1] must satisfy (i-1)-s <= K.
		lo := i - 1 - K
		if lo < 0 {
			lo = 0
		}
		for s := lo; s <= i-1; s++ {
			if dp[s] == inf {
				continue
			}
			tab, ok := cache[s]
			if !ok {
				tab = segmentCostTable(xd, s, K, n)
				cache[s] = tab
			}
			e := i - 1
			if e >= len(tab) || tab[e] < 0 {
				continue
			}
			cand := dp[s] + rawValueBits + F + tab[e]
			if cand < dp[i] {
				dp[i] = cand
				prev[i] = s
			}
		}
	}
	// Reconstruct segment starts.
	var starts []int
	for i := n; i > 0; i = prev[i] {
		starts = append(starts, prev[i])
	}
	for a, b := 0, len(starts)-1; a < b; a, b = a+1, b-1 {
		starts[a], starts[b] = starts[b], starts[a]
	}
	return starts
}

// action identifies how one sample's difference was encoded.
type action int

const (
	actRestart action = iota
	actEqual
	actReuse
	actNew
)

type choice struct {
	act    action
	window int // destination window key (actReuse/actNew)
}

type dpNode struct {
	cost int
	prev int
	act  action
}

// buildSegment reconstructs the optimal per-sample choices for one segment
// [s, e] with a second inner DP that keeps predecessor information.
// Ties are broken deterministically (smaller predecessor/window key first).
func buildSegment(xd []xorInfo, s, e int) []choice {
	type layer = map[int]dpNode
	layers := make([]layer, e-s+1)
	layers[0] = layer{noWindow: {cost: 0, prev: noWindow, act: actRestart}}
	for j := s + 1; j <= e; j++ {
		prev := layers[j-1-s]
		keys := make([]int, 0, len(prev))
		for k := range prev {
			keys = append(keys, k)
		}
		sort.Ints(keys)
		cur := layer{}
		put := func(k int, nd dpNode) {
			if old, ok := cur[k]; !ok || nd.cost < old.cost {
				cur[k] = nd
			}
		}
		d := xd[j-1]
		for _, k := range keys {
			nd := prev[k]
			if d.sig == 0 {
				put(k, dpNode{cost: nd.cost + headerEqual, prev: k, act: actEqual})
				continue
			}
			if k != noWindow {
				L, S := decodeWindowKey(k)
				if contains(L, S, d) {
					put(k, dpNode{cost: nd.cost + headerTag + S, prev: k, act: actReuse})
				}
			}
			nk := windowKey(d.leading, d.sig)
			put(nk, dpNode{cost: nd.cost + newWindowFixed + d.sig, prev: k, act: actNew})
		}
		layers[j-s] = cur
	}
	// Best final state, smallest key on ties.
	endLayer := layers[e-s]
	endKeys := make([]int, 0, len(endLayer))
	for k := range endLayer {
		endKeys = append(endKeys, k)
	}
	sort.Ints(endKeys)
	bestKey := endKeys[0]
	for _, k := range endKeys[1:] {
		if endLayer[k].cost < endLayer[bestKey].cost {
			bestKey = k
		}
	}
	choices := make([]choice, e-s+1)
	choices[0] = choice{act: actRestart}
	key := bestKey
	for j := e; j >= s+1; j-- {
		nd := layers[j-s][key]
		choices[j-s] = choice{act: nd.act, window: key}
		key = nd.prev
	}
	return choices
}

// Encode produces the minimum-bit legal encoding of vals under opts.
// Values are treated as opaque 64-bit bit patterns.
func Encode(vals []uint64, opts Options) (*Archive, error) {
	if opts.MaxReplay < 0 || opts.IndexBits < 0 || opts.IndexBits > 64 {
		return nil, ErrInvalidOption
	}
	n := len(vals)
	if n == 0 {
		return &Archive{maxReplay: opts.MaxReplay}, nil
	}
	xd := make([]xorInfo, n-1)
	for i := 1; i < n; i++ {
		xd[i-1] = describeXOR(vals[i] ^ vals[i-1])
	}
	starts := planSegments(xd, n, opts.MaxReplay, opts.IndexBits)

	w := &bitsWriter{}
	index := make([]IndexEntry, 0, len(starts))
	for si, s := range starts {
		e := n - 1
		if si+1 < len(starts) {
			e = starts[si+1] - 1
		}
		index = append(index, IndexEntry{SampleNumber: s, BitOffset: w.lenBits()})
		// Restart point: raw 64 bits, window cleared.
		w.writeBits(vals[s], rawValueBits)
		if e > s {
			choices := buildSegment(xd, s, e)
			for j := s + 1; j <= e; j++ {
				ch := choices[j-s]
				x := vals[j] ^ vals[j-1]
				switch ch.act {
				case actEqual:
					w.writeBit(0)
				case actReuse:
					w.writeBits(0b10, 2)
					L, S := decodeWindowKey(ch.window)
					w.writeBits(x>>uint(rawValueBits-L-S), S)
				case actNew:
					L, S := decodeWindowKey(ch.window)
					w.writeBits(0b11, 2)
					w.writeBits(uint64(L), 6)
					w.writeBits(uint64(S-1), 6)
					w.writeBits(x>>uint(rawValueBits-L-S), S)
				default:
					return nil, ErrCorruptStream
				}
			}
		}
	}
	dataBits := w.lenBits()
	indexBits := len(starts) * opts.IndexBits
	return &Archive{
		data:      w.buf,
		index:     index,
		count:     n,
		dataBits:  dataBits,
		indexBits: indexBits,
		totalBits: dataBits + indexBits,
		maxReplay: opts.MaxReplay,
	}, nil
}

// segmentEndBit returns the logical bit offset just past segment idx.
func segmentEndBit(a *Archive, idx int) int {
	if idx+1 < len(a.index) {
		return a.index[idx+1].BitOffset
	}
	return a.dataBits
}

// decodeSegment decodes every value of the segment whose restart point is
// index entry idx.
func decodeSegment(a *Archive, idx int) ([]uint64, error) {
	start := a.index[idx].BitOffset
	r := &bitsReader{buf: a.data, pos: start}
	first, err := r.readBits(rawValueBits)
	if err != nil {
		return nil, err
	}
	endSample := a.count
	if idx+1 < len(a.index) {
		endSample = a.index[idx+1].SampleNumber
	}
	out := make([]uint64, 0, endSample-a.index[idx].SampleNumber)
	out = append(out, first)

	windowL, windowS := noWindow, 0
	prev := first
	limit := segmentEndBit(a, idx)
	for r.bitPosition() < limit {
		b, err := r.readBit()
		if err != nil {
			return nil, err
		}
		if b == 0 {
			// Equal adjacent value; the window stays in effect.
			out = append(out, prev)
			continue
		}
		tag, err := r.readBit()
		if err != nil {
			return nil, err
		}
		var L, S int
		if tag == 0 { // "10": reuse the previous window.
			if windowL == noWindow {
				return nil, ErrCorruptStream
			}
			L, S = windowL, windowS
		} else { // "11": open a new window.
			lzBits, err := r.readBits(6)
			if err != nil {
				return nil, err
			}
			sigM1, err := r.readBits(6)
			if err != nil {
				return nil, err
			}
			L = int(lzBits)
			S = int(sigM1) + 1
			if S < 1 || L+S > rawValueBits {
				return nil, ErrCorruptStream
			}
			windowL, windowS = L, S
		}
		middle, err := r.readBits(S)
		if err != nil {
			return nil, err
		}
		x := middle << uint(rawValueBits-L-S)
		prev ^= x
		out = append(out, prev)
	}
	return out, nil
}

// DecodeAll decodes every sample in archive order.
func DecodeAll(a *Archive) ([]uint64, error) {
	if a == nil {
		return nil, ErrCorruptStream
	}
	out := make([]uint64, 0, a.count)
	for idx := range a.index {
		seg, err := decodeSegment(a, idx)
		if err != nil {
			return nil, err
		}
		out = append(out, seg...)
	}
	if len(out) != a.count {
		return nil, ErrCorruptStream
	}
	return out, nil
}

// ReadAt decodes sample number i (0-based), replaying at most MaxReplay
// adjacent differences from the nearest preceding restart point.
func ReadAt(a *Archive, i int) (uint64, error) {
	if a == nil || i < 0 || i >= a.count {
		return 0, ErrOutOfRange
	}
	// Greatest index entry whose sample number is <= i.
	idx := sort.Search(len(a.index), func(k int) bool {
		return a.index[k].SampleNumber > i
	}) - 1
	if idx < 0 {
		return 0, ErrCorruptStream
	}
	seg, err := decodeSegment(a, idx)
	if err != nil {
		return 0, err
	}
	off := i - a.index[idx].SampleNumber
	if off >= len(seg) {
		return 0, ErrCorruptStream
	}
	return seg[off], nil
}
