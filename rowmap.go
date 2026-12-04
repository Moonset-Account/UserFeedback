// Package rowmap implements position mappings used by a vectorized execution
// engine to track where each output row came from after filters, expansions
// (unnest/explode) and outer joins rewrote row numbers.
//
// A mapping is an immutable sequence of result positions.  Each position either
// points at a source row (the physical row in the original column) or is a
// padding position (an outer-join "null row") that has no physical row.
//
// Mappings can be chained with Compose/ComposeAll, read in global-position
// windows with Read/At, and scattered back onto physical rows with
// ScatterWindow/ScatterUpdates.  Adjacent identity ranges are stored as
// compressed runs, so a billion-row identity mapping stays a handful of chunks
// and a windowed Read only materializes the entries that were requested.
package rowmap

import (
	"errors"
	"fmt"
	"math"
	"sort"
)

// ChunkKind identifies how a run of mapping positions is stored.
type ChunkKind uint8

const (
	// ChunkIdentity is a dense run: position k has source Src+k.
	ChunkIdentity ChunkKind = iota + 1
	// ChunkIndirect stores explicit source indices; duplicates are allowed.
	ChunkIndirect
	// ChunkPadding is a run of padding positions with no source row.
	ChunkPadding
)

// Errors reported by this package.  All errors are wrapped with one of these
// sentinels, so callers can use errors.Is.
var (
	ErrInvalidChunk    = errors.New("rowmap: invalid chunk")
	ErrLengthOverflow  = errors.New("rowmap: mapping length overflow")
	ErrIndirectLength  = errors.New("rowmap: indirect chunk length mismatch")
	ErrRange           = errors.New("rowmap: position range out of bounds")
	ErrComposeSource   = errors.New("rowmap: compose source out of bounds")
	ErrNilMapping      = errors.New("rowmap: nil mapping")
	ErrNoMappings      = errors.New("rowmap: no mappings to compose")
	ErrValuesLength    = errors.New("rowmap: scatter values length mismatch")
	ErrDuplicateUpdate = errors.New("rowmap: duplicate update position")
	ErrTooLarge        = errors.New("rowmap: requested entry count too large")
)

// Chunk is one compressed run inside a Mapping.
//
// For ChunkIdentity, Src is the source of the first position and Len is the
// number of positions.  For ChunkIndirect, Indices holds exactly Len source
// indices.  For ChunkPadding, only Len is meaningful; entries have no source.
type Chunk struct {
	Kind    ChunkKind
	Len     uint64
	Src     uint64
	Indices []uint64
}

// IdentityRun returns an identity chunk: Len positions starting at source Src.
func IdentityRun(src, length uint64) Chunk {
	return Chunk{Kind: ChunkIdentity, Len: length, Src: src}
}

// IndirectRun returns a chunk over a copy of srcs.  Duplicate indices are kept.
func IndirectRun(srcs []uint64) Chunk {
	return Chunk{Kind: ChunkIndirect, Len: uint64(len(srcs)), Indices: append([]uint64(nil), srcs...)}
}

// PaddingRun returns a chunk of length positions that have no source row.
func PaddingRun(length uint64) Chunk {
	return Chunk{Kind: ChunkPadding, Len: length}
}

// Entry is one resolved mapping position.
type Entry struct {
	// Pos is the global result position.
	Pos uint64
	// Src is the physical source row.  It is meaningless when Padding is true.
	Src uint64
	// Padding reports that this result position is a padding (null) row.
	Padding bool
}

// Mapping is an immutable sequence of compressed chunks.
type Mapping struct {
	chunks []Chunk
	starts []uint64 // global start position of each chunk
	length uint64
}

// New builds a mapping from chunks.  Zero-length chunks are ignored.  Chunk
// data is validated and copied, so later mutation of the caller's slices does
// not affect the mapping.
func New(chunks ...Chunk) (*Mapping, error) {
	m := &Mapping{}
	for _, c := range chunks {
		if c.Len == 0 {
			continue
		}
		switch c.Kind {
		case ChunkIdentity:
			// The last source is Src+Len-1 and must fit in uint64.
			if c.Len > math.MaxUint64-c.Src {
				return nil, fmt.Errorf("%w: identity source range exceeds uint64", ErrInvalidChunk)
			}
		case ChunkIndirect:
			if uint64(len(c.Indices)) != c.Len {
				return nil, fmt.Errorf("%w: chunk length %d, indices %d", ErrIndirectLength, c.Len, len(c.Indices))
			}
			c.Indices = append([]uint64(nil), c.Indices...)
		case ChunkPadding:
			// no payload
		default:
			return nil, fmt.Errorf("%w: unknown kind %d", ErrInvalidChunk, c.Kind)
		}
		m.chunks = appendChunk(m.chunks, c)
	}
	for _, c := range m.chunks {
		if c.Len > math.MaxUint64-m.length {
			return nil, fmt.Errorf("%w: total length exceeds uint64", ErrLengthOverflow)
		}
		m.length += c.Len
	}
	m.starts = make([]uint64, len(m.chunks))
	var off uint64
	for i := range m.chunks {
		m.starts[i] = off
		off += m.chunks[i].Len
	}
	return m, nil
}

func cloneChunk(c Chunk) Chunk {
	if c.Indices != nil {
		c.Indices = append([]uint64(nil), c.Indices...)
	}
	return c
}

// Len returns the number of result positions in the mapping.
func (m *Mapping) Len() uint64 {
	if m == nil {
		return 0
	}
	return m.length
}

// NumChunks returns the number of compressed chunks.
func (m *Mapping) NumChunks() int {
	if m == nil {
		return 0
	}
	return len(m.chunks)
}

// Chunks returns a deep copy of the mapping's chunks.
func (m *Mapping) Chunks() []Chunk {
	if m == nil {
		return nil
	}
	out := make([]Chunk, len(m.chunks))
	for i, c := range m.chunks {
		out[i] = cloneChunk(c)
	}
	return out
}

// locate returns the index of the chunk that contains global position pos.
// The caller must pass pos < m.length.  Chunks with Len >= 1 have strictly
// increasing starts.
func (m *Mapping) locate(pos uint64) int {
	return sort.Search(len(m.starts), func(i int) bool { return m.starts[i] > pos }) - 1
}

// entryAt resolves pos without checking bounds.
func (m *Mapping) entryAt(pos uint64) Entry {
	idx := m.locate(pos)
	c := m.chunks[idx]
	off := pos - m.starts[idx]
	switch c.Kind {
	case ChunkIdentity:
		return Entry{Pos: pos, Src: c.Src + off}
	case ChunkIndirect:
		return Entry{Pos: pos, Src: c.Indices[off]}
	default:
		return Entry{Pos: pos, Padding: true}
	}
}

// each visits entries in [start, start+count).  It expands only the chunks that
// intersect the window, so a small window over a huge identity run is cheap.
func (m *Mapping) each(start, count uint64, fn func(Entry)) {
	if count == 0 {
		return
	}
	idx := m.locate(start)
	pos := start
	end := start + count // count <= length-start, so this cannot overflow
	for pos < end {
		c := m.chunks[idx]
		off := pos - m.starts[idx]
		n := c.Len - off
		if rem := end - pos; rem < n {
			n = rem
		}
		switch c.Kind {
		case ChunkIdentity:
			src := c.Src + off
			for k := uint64(0); k < n; k++ {
				fn(Entry{Pos: pos + k, Src: src + k})
			}
		case ChunkIndirect:
			base := m.starts[idx]
			for k := uint64(0); k < n; k++ {
				fn(Entry{Pos: pos + k, Src: c.Indices[pos-base+k]})
			}
		default:
			for k := uint64(0); k < n; k++ {
				fn(Entry{Pos: pos + k, Padding: true})
			}
		}
		pos += n
		idx++
	}
}

// At returns the entry at global position pos.
func (m *Mapping) At(pos uint64) (Entry, error) {
	if m == nil {
		return Entry{}, fmt.Errorf("%w: nil mapping", ErrRange)
	}
	if pos >= m.length {
		return Entry{}, fmt.Errorf("%w: position %d outside mapping of length %d", ErrRange, pos, m.length)
	}
	return m.entryAt(pos), nil
}

// Read returns entries for the global window [start, start+count).  Windows use
// global result positions, never positions local to a slice.
func (m *Mapping) Read(start, count uint64) ([]Entry, error) {
	if m == nil {
		return nil, fmt.Errorf("%w: nil mapping", ErrRange)
	}
	if start > m.length || count > m.length-start {
		return nil, fmt.Errorf("%w: window [%d,%d) outside mapping of length %d", ErrRange, start, start, m.length)
	}
	maxInt := uint64(math.MaxInt)
	if count > maxInt {
		return nil, fmt.Errorf("%w: %d entries", ErrTooLarge, count)
	}
	out := make([]Entry, 0, int(count))
	m.each(start, count, func(e Entry) { out = append(out, e) })
	return out, nil
}

// appendChunk appends c to dst, merging with the previous chunk when the merge
// preserves the same mapping.  It only merges chunks whose index storage is
// owned by this package, never a caller's or source mapping's slice.
func appendChunk(dst []Chunk, c Chunk) []Chunk {
	if c.Len == 0 {
		return dst
	}
	if len(dst) == 0 {
		return append(dst, c)
	}
	last := &dst[len(dst)-1]
	if last.Kind == c.Kind {
		switch c.Kind {
		case ChunkIdentity:
			if last.Src <= math.MaxUint64-last.Len && last.Src+last.Len == c.Src &&
				last.Len <= math.MaxUint64-c.Len {
				last.Len += c.Len
				return dst
			}
		case ChunkPadding:
			if last.Len <= math.MaxUint64-c.Len {
				last.Len += c.Len
				return dst
			}
		case ChunkIndirect:
			if last.Len <= math.MaxUint64-c.Len {
				last.Indices = append(last.Indices, c.Indices...)
				last.Len += c.Len
				return dst
			}
		}
	}
	return append(dst, c)
}

// crop returns compressed chunks for the entries in [start, start+count).
func (m *Mapping) crop(start, count uint64) ([]Chunk, error) {
	if start > m.length || count > m.length-start {
		return nil, fmt.Errorf("%w: crop [%d,%d) outside mapping of length %d", ErrRange, start, start, m.length)
	}
	if count == 0 {
		return nil, nil
	}
	out := make([]Chunk, 0, 2)
	idx := m.locate(start)
	pos := start
	end := start + count
	for pos < end {
		c := m.chunks[idx]
		off := pos - m.starts[idx]
		n := c.Len - off
		if rem := end - pos; rem < n {
			n = rem
		}
		switch c.Kind {
		case ChunkIdentity:
			out = appendChunk(out, Chunk{Kind: ChunkIdentity, Len: n, Src: c.Src + off})
		case ChunkIndirect:
			out = appendChunk(out, Chunk{
				Kind:    ChunkIndirect,
				Len:     n,
				Indices: append([]uint64(nil), c.Indices[off:off+n]...),
			})
		default:
			out = appendChunk(out, Chunk{Kind: ChunkPadding, Len: n})
		}
		pos += n
		idx++
	}
	return out, nil
}

// Compose chains two mappings.  The result maps each output position of a
// through next: result[i] = next[a[i]].  Padding in either mapping stays
// padding; a padding position is never used to index next.  Compose keeps runs
// compressed, so composing identity runs does not expand them.
func (a *Mapping) Compose(next *Mapping) (*Mapping, error) {
	if a == nil || next == nil {
		return nil, ErrNilMapping
	}
	out := make([]Chunk, 0, len(a.chunks))
	for i := range a.chunks {
		c := a.chunks[i]
		switch c.Kind {
		case ChunkPadding:
			out = appendChunk(out, Chunk{Kind: ChunkPadding, Len: c.Len})
		case ChunkIdentity:
			if c.Src > next.length || c.Len > next.length-c.Src {
				return nil, fmt.Errorf("%w: identity sources [%d,+%d) exceed mapping length %d",
					ErrComposeSource, c.Src, c.Len, next.length)
			}
			pieces, err := next.crop(c.Src, c.Len)
			if err != nil {
				return nil, err
			}
			for _, p := range pieces {
				out = appendChunk(out, p)
			}
		case ChunkIndirect:
			// Resolve each explicit index and regroup contiguous runs.  This
			// merges adjacent padding runs, but keeps duplicate indices intact.
			var pending []uint64
			var pad uint64
			flushPending := func() {
				if len(pending) > 0 {
					out = appendChunk(out, Chunk{Kind: ChunkIndirect, Len: uint64(len(pending)), Indices: pending})
					pending = nil
				}
			}
			flushPad := func() {
				if pad > 0 {
					out = appendChunk(out, Chunk{Kind: ChunkPadding, Len: pad})
					pad = 0
				}
			}
			for _, src := range c.Indices {
				if src >= next.length {
					return nil, fmt.Errorf("%w: source %d exceeds mapping length %d",
						ErrComposeSource, src, next.length)
				}
				e := next.entryAt(src)
				if e.Padding {
					flushPending()
					pad++
				} else {
					flushPad()
					pending = append(pending, e.Src)
				}
			}
			flushPending()
			flushPad()
		default:
			return nil, fmt.Errorf("%w: unknown kind %d", ErrInvalidChunk, c.Kind)
		}
	}
	return New(out...)
}

// ComposeAll chains mappings in order: entry i of the result is
// maps[len-1][...maps[0][i]...].  In other words maps[0] is applied first.
func ComposeAll(maps ...*Mapping) (*Mapping, error) {
	if len(maps) == 0 {
		return nil, ErrNoMappings
	}
	if maps[0] == nil {
		return nil, ErrNilMapping
	}
	acc := maps[0]
	for _, next := range maps[1:] {
		if next == nil {
			return nil, ErrNilMapping
		}
		composed, err := acc.Compose(next)
		if err != nil {
			return nil, err
		}
		acc = composed
	}
	return acc, nil
}

// Update is an explicit scatter instruction: write Value to the physical row
// reached from global result position Pos.
type Update[T any] struct {
	Pos   uint64
	Value T
}

// ScatterWrite is the final value written to one physical source row.  Pos is
// the winning global result position.
type ScatterWrite[T any] struct {
	Src   uint64
	Pos   uint64
	Value T
}

// Conflict describes all actual result positions that resolved to the same
// physical row, in ascending position order.  Winner is the last actual result
// position; padding positions never participate.
type Conflict struct {
	Src       uint64
	Positions []uint64
	Winner    uint64
}

// ScatterResult is the outcome of scattering a set of result rows back onto
// physical rows.
//
// Writes is sorted by Src.  Conflicts is sorted by Src, and each conflict's
// Positions are sorted ascending.  Dropped lists global positions that were
// padding and therefore had no physical row to receive the update.
type ScatterResult[T any] struct {
	Writes    []ScatterWrite[T]
	Conflicts []Conflict
	Dropped   []uint64
}

type scatterRec[T any] struct {
	pos       uint64
	val       T
	positions []uint64
}

func (r *scatterRec[T]) observe(pos uint64, val T) {
	r.positions = append(r.positions, pos)
	// Last actual result position wins.  Comparing explicitly keeps the rule
	// independent of iteration order.
	if pos > r.pos {
		r.pos = pos
		r.val = val
	}
}

func buildScatterResult[T any](recs map[uint64]*scatterRec[T], dropped []uint64) *ScatterResult[T] {
	res := &ScatterResult[T]{}
	srcs := make([]uint64, 0, len(recs))
	for src := range recs {
		srcs = append(srcs, src)
	}
	sort.Slice(srcs, func(i, j int) bool { return srcs[i] < srcs[j] })
	for _, src := range srcs {
		r := recs[src]
		winner := r.pos
		// Normalize the observed position list: ascending, deduplicated, and
		// consistent with the reported winner.
		var pos []uint64
		if len(r.positions) > 0 {
			pos = append([]uint64(nil), r.positions...)
			sort.Slice(pos, func(i, j int) bool { return pos[i] < pos[j] })
			dst := pos[:1]
			for i := 1; i < len(pos); i++ {
				if pos[i] != pos[i-1] {
					dst = append(dst, pos[i])
				}
			}
			pos = dst
			if last := pos[len(pos)-1]; last > winner {
				winner = last
			}
		}
		res.Writes = append(res.Writes, ScatterWrite[T]{Src: src, Pos: winner, Value: r.val})
		if len(pos) > 1 {
			res.Conflicts = append(res.Conflicts, Conflict{Src: src, Positions: pos, Winner: winner})
		}
	}
	if len(dropped) > 0 {
		sort.Slice(dropped, func(i, j int) bool { return dropped[i] < dropped[j] })
		res.Dropped = dropped
	}
	return res
}

// ScatterWindow applies values to the global window [start, start+count) and
// scatters the results back to physical rows.  values[k] belongs to global
// result position start+k.  Window semantics are always global: if a window is
// processed on its own, conflict resolution still compares global positions.
//
// Padding positions are dropped (they have no physical row).  When several
// actual positions reach the same row, the largest actual position wins; every
// such conflict is reported with all its positions.
func ScatterWindow[T any](m *Mapping, start, count uint64, values []T) (*ScatterResult[T], error) {
	if m == nil {
		return nil, fmt.Errorf("%w: nil mapping", ErrRange)
	}
	if start > m.length || count > m.length-start {
		return nil, fmt.Errorf("%w: window [%d,%d) outside mapping of length %d", ErrRange, start, start, m.length)
	}
	if uint64(len(values)) != count {
		return nil, fmt.Errorf("%w: got %d values for window of %d", ErrValuesLength, len(values), count)
	}
	recs := make(map[uint64]*scatterRec[T])
	var dropped []uint64
	m.each(start, count, func(e Entry) {
		if e.Padding {
			dropped = append(dropped, e.Pos)
			return
		}
		v := values[e.Pos-start]
		r := recs[e.Src]
		if r == nil {
			r = &scatterRec[T]{pos: e.Pos, val: v, positions: []uint64{e.Pos}}
			recs[e.Src] = r
			return
		}
		r.observe(e.Pos, v)
	})
	return buildScatterResult(recs, dropped), nil
}

// ScatterUpdates applies explicit global-position updates and scatters them
// back to physical rows.  Updates may arrive in any order; the winner is still
// the largest global actual position.  Duplicate update positions are rejected.
func ScatterUpdates[T any](m *Mapping, updates []Update[T]) (*ScatterResult[T], error) {
	if m == nil {
		return nil, fmt.Errorf("%w: nil mapping", ErrRange)
	}
	recs := make(map[uint64]*scatterRec[T])
	seen := make(map[uint64]struct{}, len(updates))
	var dropped []uint64
	for _, u := range updates {
		if u.Pos >= m.length {
			return nil, fmt.Errorf("%w: update position %d outside mapping of length %d", ErrRange, u.Pos, m.length)
		}
		if _, ok := seen[u.Pos]; ok {
			return nil, fmt.Errorf("%w: position %d", ErrDuplicateUpdate, u.Pos)
		}
		seen[u.Pos] = struct{}{}
		e := m.entryAt(u.Pos)
		if e.Padding {
			dropped = append(dropped, e.Pos)
			continue
		}
		r := recs[e.Src]
		if r == nil {
			r = &scatterRec[T]{pos: e.Pos, val: u.Value, positions: []uint64{e.Pos}}
			recs[e.Src] = r
			continue
		}
		r.observe(e.Pos, u.Value)
	}
	return buildScatterResult(recs, dropped), nil
}

// Merge combines scatter results that were produced independently over the
// same mapping (for example, two slices of a window executed in parallel).
// Global positions make the merge deterministic: for each physical row the
// largest global position across all results wins, and the conflict list
// aggregates every distinct observed position.
func Merge[T any](results ...*ScatterResult[T]) *ScatterResult[T] {
	recs := make(map[uint64]*scatterRec[T])
	var dropped []uint64
	droppedSeen := make(map[uint64]struct{})
	for _, res := range results {
		if res == nil {
			continue
		}
		for _, w := range res.Writes {
			r := recs[w.Src]
			if r == nil {
				r = &scatterRec[T]{pos: w.Pos, val: w.Value, positions: []uint64{w.Pos}}
				recs[w.Src] = r
			} else {
				r.observe(w.Pos, w.Value)
			}
		}
		// Conflicts carry the full position list for a row, even though the
		// result's own write value was already folded above.
		for _, c := range res.Conflicts {
			r := recs[c.Src]
			if r == nil {
				r = &scatterRec[T]{pos: c.Winner, positions: nil}
				recs[c.Src] = r
			}
			r.positions = append(r.positions, c.Positions...)
		}
		for _, p := range res.Dropped {
			if _, ok := droppedSeen[p]; ok {
				continue
			}
			droppedSeen[p] = struct{}{}
			dropped = append(dropped, p)
		}
	}
	// Deduplicate positions per row; the write value is already the winner.
	for _, r := range recs {
		if len(r.positions) <= 1 {
			continue
		}
		pos := append([]uint64(nil), r.positions...)
		sort.Slice(pos, func(i, j int) bool { return pos[i] < pos[j] })
		dst := pos[:0]
		for i, p := range pos {
			if i == 0 || p != pos[i-1] {
				dst = append(dst, p)
			}
		}
		r.positions = dst
	}
	return buildScatterResult(recs, dropped)
}
