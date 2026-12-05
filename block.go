package refmix

import "fmt"

// BlockRenderer is a stateful, chunked reference-track renderer.
//
// It processes the common sample clock in blocks. Per-source sample history is
// retained across blocks and addressed by absolute capture index, so integer
// delays keep reading older samples after a block boundary (the "few beats
// left in the filter" tail). The active connection set may be replaced at
// any block boundary via Process/ProcessBlock; the permission schedule stays
// time-segmented and is evaluated at both capture and playback times.
//
// For a fixed edge set, concatenating the blocks produced by a BlockRenderer
// is exactly equal to Render for the same Spec and total length.
type BlockRenderer struct {
	c         *compiled
	blockSize int
	length    int // Spec.Length; zero means auto horizon
	cursor    int

	// history[source] is the contiguous prefix of that source stream consumed
	// so far; history[source][c] is the sample at absolute capture index c.
	history map[string][]int64

	// Active compiled graph (replaced when edges switch at a boundary).
	taps    map[string][]tap
	horizon map[string]int
}

// NewBlockRenderer creates a block renderer with the given fixed block size.
// The initial active connection set is spec.Edges.
func NewBlockRenderer(spec Spec, blockSize int) (*BlockRenderer, error) {
	if blockSize <= 0 {
		return nil, fmt.Errorf("%w: blockSize must be positive, got %d", ErrInvalidSpec, blockSize)
	}
	c, err := compileBase(spec)
	if err != nil {
		return nil, err
	}
	gc, err := c.compileGraph(spec.Edges)
	if err != nil {
		return nil, err
	}
	history := make(map[string][]int64, len(c.sources))
	for id := range c.sources {
		history[id] = nil
	}
	return &BlockRenderer{
		c:         c,
		blockSize: blockSize,
		length:    spec.Length,
		cursor:    0,
		history:   history,
		taps:      gc.taps,
		horizon:   gc.horizon,
	}, nil
}

// BlockSize returns the configured fixed block size.
func (e *BlockRenderer) BlockSize() int { return e.blockSize }

// Cursor returns the number of output samples already rendered (the global
// index of the next sample).
func (e *BlockRenderer) Cursor() int { return e.cursor }

// Process renders n consecutive output samples starting at the current
// cursor and advances the cursor by n.
//
// If edges is non-nil it replaces the active connection set at this boundary
// and is validated/compiled before any sample is produced. A nil edges keeps
// the currently active set (initially Spec.Edges, then the last switched
// set). Source chunks for the aligned capture window [cursor, cursor+n) are
// appended to persistent per-source history before evaluation.
//
// The returned map has one slice of length n per destination in Spec.Access.
func (e *BlockRenderer) Process(n int, edges []Edge) (map[string][]int64, error) {
	if n <= 0 {
		return nil, fmt.Errorf("%w: Process requires n > 0, got %d", ErrInvalidSpec, n)
	}
	if edges != nil {
		gc, err := e.c.compileGraph(edges)
		if err != nil {
			return nil, err
		}
		e.taps = gc.taps
		e.horizon = gc.horizon
	}

	t0 := e.cursor
	t1 := t0 + n

	// Feed the aligned source chunk into persistent history. Because calls
	// are contiguous on the global clock, history index equals the absolute
	// capture index.
	for id, samples := range e.c.sources {
		if t0 >= len(samples) {
			continue
		}
		end := t1
		if end > len(samples) {
			end = len(samples)
		}
		e.history[id] = append(e.history[id], samples[t0:end]...)
	}

	out := make(map[string][]int64, len(e.c.access))
	for dest := range e.c.access {
		taps := e.taps[dest]
		grants := e.c.access[dest]
		history := e.history
		out[dest] = evalRange(taps, grants, n, t0,
			func(source string, captureIndex int) (int64, bool) {
				h := history[source]
				if captureIndex >= 0 && captureIndex < len(h) {
					return h[captureIndex], true
				}
				return 0, false
			})
	}

	e.cursor = t1
	return out, nil
}

// ProcessBlock renders exactly BlockSize samples. If edges is non-nil the
// connection set switches at this block boundary.
func (e *BlockRenderer) ProcessBlock(edges []Edge) (map[string][]int64, error) {
	return e.Process(e.blockSize, edges)
}

// ProcessBlocks renders count fixed-size blocks. edgesPerBlock[k], when
// provided and non-nil at index k, switches the routing at the start of
// block k; nil entries keep the active set. The per-destination block slices
// are concatenated in order and returned.
func (e *BlockRenderer) ProcessBlocks(count int, edgesPerBlock [][]Edge) (map[string][]int64, error) {
	if count < 0 {
		return nil, fmt.Errorf("%w: count must be >= 0, got %d", ErrInvalidSpec, count)
	}
	if len(edgesPerBlock) > count {
		return nil, fmt.Errorf("%w: edgesPerBlock has %d entries but count is %d",
			ErrInvalidSpec, len(edgesPerBlock), count)
	}
	blocks := make([]map[string][]int64, 0, count)
	for k := 0; k < count; k++ {
		var edges []Edge
		if k < len(edgesPerBlock) {
			edges = edgesPerBlock[k]
		}
		block, err := e.ProcessBlock(edges)
		if err != nil {
			return nil, fmt.Errorf("block %d: %w", k, err)
		}
		blocks = append(blocks, block)
	}
	return ConcatBlocks(blocks), nil
}

// ProcessAll renders until Spec.Length samples have been produced, using
// block-sized chunks and one final shorter chunk when Length is not a
// multiple of BlockSize. When Spec.Length is zero it targets the maximum
// automatic horizon of the initial graph. Concatenated tracks are returned.
func (e *BlockRenderer) ProcessAll() (map[string][]int64, error) {
	target := e.length
	if target == 0 {
		target = 0
		for _, h := range e.horizon {
			if h > target {
				target = h
			}
		}
	}
	blocks := make([]map[string][]int64, 0)
	for e.cursor < target {
		n := e.blockSize
		if rem := target - e.cursor; rem < n {
			n = rem
		}
		block, err := e.Process(n, nil)
		if err != nil {
			return nil, err
		}
		blocks = append(blocks, block)
	}
	return ConcatBlocks(blocks), nil
}

// ConcatBlocks concatenates per-destination sample slices from a sequence of
// consecutive blocks. Every block map must contain the same destination set.
func ConcatBlocks(blocks []map[string][]int64) map[string][]int64 {
	out := make(map[string][]int64)
	if len(blocks) == 0 {
		return out
	}
	for dest, first := range blocks[0] {
		total := len(first)
		for _, b := range blocks[1:] {
			total += len(b[dest])
		}
		track := make([]int64, 0, total)
		for _, b := range blocks {
			track = append(track, b[dest]...)
		}
		out[dest] = track
	}
	return out
}
