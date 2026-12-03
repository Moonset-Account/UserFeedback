// Package skiplist implements an ordered skip-list index for an in-memory
// database.
//
// Ordering. Keys may repeat. Rows with equal keys are ordered by their unique
// row number (ascending), so the total order is the composite (Key, RowID).
//
// Fixed heights. Every row carries its own fixed tower height (its "level",
// in [1, MaxLevel]) supplied with the row. The index never randomizes or
// reassigns heights; a row of level h appears on tower layers 1..h.
//
// Span convention. For an edge src -> dst on tower layer L (0-based index
// L-1), Span is the number of layer-1 (bottom) edges covered by the edge,
// i.e. the rank distance between src and dst in the bottom order (the head
// sentinel is at rank 0 and the first row has rank 1). Every layer-1 edge has
// Span == 1.
//
// Structural operations. SplitAt cuts the list at a global 1-based count
// rank and returns two independent lists; Merge splices one list after
// another when their composite boundaries are compatible. A failed merge
// mutates neither side. Snapshot returns an immutable point-in-time view
// that is unaffected by later split/merge/insert on the source list.
//
// The type is not safe for concurrent use. Only the Go standard library is
// used.
package skiplist

import (
	"errors"
	"fmt"
)

// DefaultMaxLevel is the default upper bound for a row's fixed level.
const DefaultMaxLevel = 32

// Sentinel errors. Callers should use errors.Is to test for them.
var (
	// ErrInvalidLevel is returned when a row level or tower layer is outside
	// the configured [1, MaxLevel] range.
	ErrInvalidLevel = errors.New("skiplist: level out of range")
	// ErrInvalidRank is returned when a rank/split position is outside the
	// list's current size.
	ErrInvalidRank = errors.New("skiplist: rank out of range")
	// ErrDuplicateRow is returned when a row id already exists (insert or
	// merge across two lists that share a row id).
	ErrDuplicateRow = errors.New("skiplist: duplicate row id")
	// ErrBoundary is returned by Merge when the last composite pair of the
	// receiver is not <= the first composite pair of the argument, so the
	// concatenation would not remain sorted.
	ErrBoundary = errors.New("skiplist: merge boundary incompatible")
	// ErrSameList is returned when Merge is called with the same list as both
	// receiver and argument.
	ErrSameList = errors.New("skiplist: cannot merge a list with itself")
)

// Compare orders keys. It returns a negative value when a < b, zero when
// a == b and a positive value when a > b. strings.Compare is a typical
// comparator for string keys.
type Compare[K any] func(a, b K) int

// Row is one indexed database row. RowID is the unique row number that breaks
// ties between equal keys. Level is the fixed tower height of the row.
type Row[K any] struct {
	Key   K
	RowID int64
	Level int
}

// TowerEdge describes one edge of a single tower layer. Span is the number
// of bottom-layer edges covered by the edge (rank distance between its
// endpoints). FromRowID == 0 marks the head sentinel.
type TowerEdge struct {
	FromRowID int64
	ToRowID   int64
	Span      int
}

// Reader is the read-only surface implemented by both *List and *Snapshot.
type Reader[K any] interface {
	// Len returns the number of rows visible in the view.
	Len() int
	// GetByRank returns the row at the 1-based global rank.
	GetByRank(rank int) (Row[K], bool)
	// RankOfRow returns the current 1-based rank of the given row id.
	RankOfRow(rowID int64) (int, bool)
	// RowsByKey returns all rows with exactly the given key, in
	// (Key, RowID) order.
	RowsByKey(key K) []Row[K]
	// RangeKeys returns all rows whose key is in the inclusive [lo, hi]
	// range, in (Key, RowID) order.
	RangeKeys(lo, hi K) []Row[K]
	// TowerEdges lists every edge traversed on tower layer level (1-based),
	// including the head -> first-node edge, with its bottom span.
	TowerEdges(level int) ([]TowerEdge, error)
	// TowerRowIDs lists the row ids visited on tower layer level (1-based).
	TowerRowIDs(level int) ([]int64, error)
	// LevelRows returns the rows visited on tower layer level (1-based).
	LevelRows(level int) ([]Row[K], error)
}

var _ Reader[string] = (*List[string])(nil)
var _ Reader[string] = (*Snapshot[string])(nil)

// Option configures a List at construction.
type Option[K any] func(*config[K])

type config[K any] struct {
	maxLevel int
}

// WithMaxLevel sets the maximum allowed fixed tower height. The value must
// be >= 1; invalid values panic at New time (a constructor programming error).
func WithMaxLevel[K any](n int) Option[K] {
	return func(c *config[K]) { c.maxLevel = n }
}

// List is an ordered skip-list index with duplicate-key support.
type List[K any] struct {
	cmp      Compare[K]
	maxLevel int
	head     *node[K]
	length   int
	byID     map[int64]*node[K]
}

// node is one skip-list node. For a row node len(next) == len(span) == level.
// The head sentinel has slices of length maxLevel and its rowID stays zero.
type node[K any] struct {
	key   K
	rowID int64
	level int
	next  []*node[K] // next[i] is the successor on layer i+1 (index i)
	span  []int      // span[i] is the bottom-edge distance of edge next[i]
}

func newHead[K any](maxLevel int) *node[K] {
	return &node[K]{
		level: maxLevel,
		next:  make([]*node[K], maxLevel),
		span:  make([]int, maxLevel),
	}
}

// New creates an empty index ordered by cmp.
func New[K any](cmp Compare[K], opts ...Option[K]) *List[K] {
	if cmp == nil {
		panic("skiplist: comparator must not be nil")
	}
	cfg := config[K]{maxLevel: DefaultMaxLevel}
	for _, opt := range opts {
		opt(&cfg)
	}
	if cfg.maxLevel < 1 {
		panic(fmt.Sprintf("skiplist: max level must be >= 1, got %d", cfg.maxLevel))
	}
	return &List[K]{
		cmp:      cmp,
		maxLevel: cfg.maxLevel,
		head:     newHead[K](cfg.maxLevel),
		byID:     make(map[int64]*node[K]),
	}
}

// MaxLevel returns the configured maximum tower height.
func (l *List[K]) MaxLevel() int { return l.maxLevel }

// Len returns the number of rows currently in the list.
func (l *List[K]) Len() int { return l.length }

func (n *node[K]) asRow() Row[K] {
	return Row[K]{Key: n.key, RowID: n.rowID, Level: n.level}
}

// lessPair reports whether node n precedes the composite (key, rowID).
func (l *List[K]) lessPair(n *node[K], key K, rowID int64) bool {
	if c := l.cmp(n.key, key); c != 0 {
		return c < 0
	}
	return n.rowID < rowID
}

// pairLE reports whether (ka, idA) <= (kb, idB).
func (l *List[K]) pairLE(ka K, idA int64, kb K, idB int64) bool {
	if c := l.cmp(ka, kb); c != 0 {
		return c < 0
	}
	return idA <= idB
}

// Insert adds one row. The row's Level is the fixed tower height and must be
// within [1, MaxLevel]. RowID must be unique within the list. It returns
// ErrInvalidLevel or ErrDuplicateRow without modifying the list on failure.
//
// Insertion runs the standard span-maintaining skip-list descent in
// O(MaxLevel + visited tower edges); with the caller-supplied fixed levels
// the topology is fully deterministic.
func (l *List[K]) Insert(r Row[K]) error {
	if r.Level < 1 || r.Level > l.maxLevel {
		return fmt.Errorf("%w: row %d level %d not in [1,%d]",
			ErrInvalidLevel, r.RowID, r.Level, l.maxLevel)
	}
	if _, exists := l.byID[r.RowID]; exists {
		return fmt.Errorf("%w: row id %d", ErrDuplicateRow, r.RowID)
	}

	update := make([]*node[K], l.maxLevel)
	prePos := make([]int, l.maxLevel)

	x := l.head
	dist := 0 // bottom-edge position of x (head is at 0)
	for i := l.maxLevel - 1; i >= 0; i-- {
		for x.next[i] != nil && l.lessPair(x.next[i], r.Key, r.RowID) {
			dist += x.span[i]
			x = x.next[i]
		}
		update[i] = x
		prePos[i] = dist
	}
	p0 := prePos[0] // number of rows before the insertion slot

	nn := &node[K]{
		key:   r.Key,
		rowID: r.RowID,
		level: r.Level,
		next:  make([]*node[K], r.Level),
		span:  make([]int, r.Level),
	}

	for i := 0; i < r.Level; i++ {
		u := update[i]
		old := u.next[i]
		oldSpan := u.span[i]

		nn.next[i] = old
		if old != nil {
			// nn -> old new span = old absolute position - nn new position.
			nn.span[i] = prePos[i] + oldSpan - p0
		}
		// u -> nn new span = nn new position - u position.
		u.next[i] = nn
		u.span[i] = p0 + 1 - prePos[i]
	}

	// The new node has no tower at layers above its height; the existing
	// crossing edge at those layers now covers one extra bottom row.
	for i := r.Level; i < l.maxLevel; i++ {
		if update[i].next[i] != nil {
			update[i].span[i]++
		}
	}

	l.length++
	l.byID[r.RowID] = nn
	return nil
}

// GetByRank returns the row at the 1-based global rank. Rank 1 is the first
// row in (Key, RowID) order. It returns false for ranks outside [1, Len].
func (l *List[K]) GetByRank(rank int) (Row[K], bool) {
	if rank < 1 || rank > l.length {
		return Row[K]{}, false
	}
	x := l.head
	acc := 0 // bottom-edge position of x
	for i := l.maxLevel - 1; i >= 0; i-- {
		for x.next[i] != nil && acc+x.span[i] <= rank {
			acc += x.span[i]
			x = x.next[i]
		}
	}
	if x == l.head || acc != rank {
		// Defensive invariant guard; a well-formed list always resolves.
		return Row[K]{}, false
	}
	return x.asRow(), true
}

// RankOfRow returns the current 1-based rank of the row with the given id in
// this list. It returns false if the id is not present. The rank is derived
// from the maintained spans, so split/merge renumbering is reflected
// automatically.
func (l *List[K]) RankOfRow(rowID int64) (int, bool) {
	n, ok := l.byID[rowID]
	if !ok {
		return 0, false
	}
	x := l.head
	acc := 0
	for i := l.maxLevel - 1; i >= 0; i-- {
		for x.next[i] != nil && l.lessPair(x.next[i], n.key, n.rowID) {
			acc += x.span[i]
			x = x.next[i]
		}
	}
	// x is the immediate bottom predecessor of n; n's rank is acc + 1.
	return acc + 1, true
}

// firstKeyAtLeast returns the first bottom-chain node whose key is >= lo,
// or nil if none.
func (l *List[K]) firstKeyAtLeast(lo K) *node[K] {
	x := l.head
	for i := l.maxLevel - 1; i >= 0; i-- {
		for x.next[i] != nil && l.cmp(x.next[i].key, lo) < 0 {
			x = x.next[i]
		}
	}
	return x.next[0]
}

// RowsByKey returns all rows whose key equals key, ordered by RowID within
// the equal-key run.
func (l *List[K]) RowsByKey(key K) []Row[K] {
	start := l.firstKeyAtLeast(key)
	out := make([]Row[K], 0)
	for n := start; n != nil && l.cmp(n.key, key) == 0; n = n.next[0] {
		out = append(out, n.asRow())
	}
	return out
}

// RangeKeys returns all rows with lo <= key <= hi, in (Key, RowID) order.
// An inverted range (lo > hi) yields an empty slice.
func (l *List[K]) RangeKeys(lo, hi K) []Row[K] {
	if l.cmp(lo, hi) > 0 {
		return []Row[K]{}
	}
	start := l.firstKeyAtLeast(lo)
	out := make([]Row[K], 0)
	for n := start; n != nil && l.cmp(n.key, hi) <= 0; n = n.next[0] {
		out = append(out, n.asRow())
	}
	return out
}

// TowerEdges returns the edges traversed on tower layer level (1-based),
// starting at the head sentinel. The first edge's FromRowID is 0. Each
// Span is the edge's bottom-layer span. An out-of-range level returns
// ErrInvalidLevel.
func (l *List[K]) TowerEdges(level int) ([]TowerEdge, error) {
	if level < 1 || level > l.maxLevel {
		return nil, fmt.Errorf("%w: layer %d not in [1,%d]",
			ErrInvalidLevel, level, l.maxLevel)
	}
	i := level - 1
	edges := make([]TowerEdge, 0)
	src := l.head
	for dst := src.next[i]; dst != nil; dst = src.next[i] {
		edges = append(edges, TowerEdge{
			FromRowID: src.rowID,
			ToRowID:   dst.rowID,
			Span:      src.span[i],
		})
		src = dst
	}
	return edges, nil
}

// TowerRowIDs returns the row ids visited on tower layer level (1-based),
// in traversal order.
func (l *List[K]) TowerRowIDs(level int) ([]int64, error) {
	edges, err := l.TowerEdges(level)
	if err != nil {
		return nil, err
	}
	ids := make([]int64, len(edges))
	for i, e := range edges {
		ids[i] = e.ToRowID
	}
	return ids, nil
}

// LevelRows returns the rows visited on tower layer level (1-based).
func (l *List[K]) LevelRows(level int) ([]Row[K], error) {
	if level < 1 || level > l.maxLevel {
		return nil, fmt.Errorf("%w: layer %d not in [1,%d]",
			ErrInvalidLevel, level, l.maxLevel)
	}
	i := level - 1
	out := make([]Row[K], 0)
	for x := l.head.next[i]; x != nil; x = x.next[i] {
		out = append(out, x.asRow())
	}
	return out, nil
}

// cutInfo records the crossing edge of one tower layer at a split position.
type cutInfo[K any] struct {
	src     *node[K] // last layer-i node at or before the cut (head if none)
	srcPos  int      // bottom-edge position of src
	dst     *node[K] // first layer-i node after the cut (nil if none)
	dstSpan int      // original span of src -> dst
}

func newListLike[K any](l *List[K]) *List[K] {
	return &List[K]{
		cmp:      l.cmp,
		maxLevel: l.maxLevel,
		head:     newHead[K](l.maxLevel),
		byID:     make(map[int64]*node[K]),
	}
}

// reset replaces all structural state with an empty list while keeping the
// comparator and max level. It is used by SplitAt on the receiver and by
// Merge on the consumed argument.
func (l *List[K]) reset() {
	l.head = newHead[K](l.maxLevel)
	l.byID = make(map[int64]*node[K])
	l.length = 0
}

// SplitAt splits l into two independent lists at global count rank r:
// left holds the first r rows (ranks 1..r) and right holds the remaining
// rows (ranks r+1..Len). r may be 0 or Len, producing one empty side. The
// cut may fall inside a run of equal keys; the (Key, RowID) order decides
// the exact boundary.
//
// Node objects and all tower edges not crossing the cut are reused in place;
// only the O(MaxLevel) edges crossing the cut are rewired and two new head
// sentinels are allocated. After a successful call the receiver l is an
// empty, still usable list; the returned lists own the partitioned nodes.
// An out-of-range r returns ErrInvalidRank and leaves l unchanged.
func (l *List[K]) SplitAt(rank int) (left, right *List[K], err error) {
	if rank < 0 || rank > l.length {
		return nil, nil, fmt.Errorf("%w: split rank %d outside [0,%d]",
			ErrInvalidRank, rank, l.length)
	}

	// Discover every layer's cut edge before mutating anything.
	cuts := make([]cutInfo[K], l.maxLevel)
	for i := 0; i < l.maxLevel; i++ {
		x := l.head
		pos := 0
		for x.next[i] != nil {
			s := x.span[i]
			if pos+s > rank {
				break // candidate endpoint lies strictly after the cut
			}
			pos += s
			x = x.next[i]
		}
		cuts[i] = cutInfo[K]{
			src:     x,
			srcPos:  pos,
			dst:     x.next[i],
			dstSpan: x.span[i],
		}
	}

	left = newListLike(l)
	right = newListLike(l)

	for i := 0; i < l.maxLevel; i++ {
		c := cuts[i]

		if c.src != l.head {
			// The left side has at least one node on this layer. The new
			// left head reuses the original first edge; its span is
			// unchanged because the left prefix keeps its original ranks.
			left.head.next[i] = l.head.next[i]
			left.head.span[i] = l.head.span[i]

			// Sever the crossing edge on the left tail node.
			if c.dst != nil {
				c.src.next[i] = nil
				c.src.span[i] = 0
			}
		}

		if c.dst != nil {
			// The right head points at the first right node on this layer;
			// its local span subtracts the r rows of the left prefix.
			right.head.next[i] = c.dst
			right.head.span[i] = c.srcPos + c.dstSpan - rank
		}
	}

	// Rebuild id indexes and counts by walking the now-severed bottom chains.
	left.length = 0
	left.byID = make(map[int64]*node[K], rank)
	for n := left.head.next[0]; n != nil; n = n.next[0] {
		left.byID[n.rowID] = n
		left.length++
	}

	right.length = 0
	right.byID = make(map[int64]*node[K], l.length-rank)
	for n := right.head.next[0]; n != nil; n = n.next[0] {
		right.byID[n.rowID] = n
		right.length++
	}

	l.reset()
	return left, right, nil
}

func (l *List[K]) lastBottom() *node[K] {
	x := l.head
	for x.next[0] != nil {
		x = x.next[0]
	}
	return x
}

type mergePlan[K any] struct {
	layer int
	src   *node[K] // tail of a's layer chain (a.head if no node)
	dst   *node[K] // first node of b's layer chain
	span  int
}

// Merge concatenates b after l in place when the boundaries are compatible:
// the last composite pair of l must be <= the first composite pair of b
// under the same (Key, RowID) ordering. It also rejects shared row ids and
// merging a list with itself.
//
// On success all nodes of b are transferred into l (only O(MaxLevel)
// boundary edges are rewired; all other tower segments are reused) and b is
// reset to an empty usable list. On any validation failure Merge returns an
// error and neither list is modified, so both sides remain fully readable.
func (l *List[K]) Merge(b *List[K]) error {
	if l == b {
		return fmt.Errorf("%w: receiver and argument are the same list", ErrSameList)
	}

	// Boundary compatibility (non-mutating check).
	if l.length > 0 && b.length > 0 {
		last := l.lastBottom()
		first := b.head.next[0]
		if !l.pairLE(last.key, last.rowID, first.key, first.rowID) {
			return fmt.Errorf("%w: left boundary (%v,%d) > right boundary (%v,%d)",
				ErrBoundary, last.key, last.rowID, first.key, first.rowID)
		}
	}

	// Row-id uniqueness across the two sides (non-mutating check).
	for id := range b.byID {
		if _, ok := l.byID[id]; ok {
			return fmt.Errorf("%w: row id %d present on both sides", ErrDuplicateRow, id)
		}
	}

	// A taller argument may introduce layers the receiver head lacks.
	ml := l.maxLevel
	if b.maxLevel > ml {
		diff := b.maxLevel - ml
		l.head.next = append(l.head.next, make([]*node[K], diff)...)
		l.head.span = append(l.head.span, make([]int, diff)...)
		l.maxLevel = b.maxLevel
		ml = b.maxLevel
	}

	// Compute every new boundary edge and its span before applying any
	// pointer change, so an unexpected invariant problem cannot leave a
	// half-merged list.
	plans := make([]mergePlan[K], 0, ml)
	for i := 0; i < ml; i++ {
		src := l.head
		posA := 0 // bottom position of src inside l
		for src.next[i] != nil {
			posA += src.span[i]
			src = src.next[i]
		}

		var dst *node[K]
		posB := 0 // bottom position of dst inside b
		if i < b.maxLevel {
			dst = b.head.next[i]
			if dst != nil {
				posB = b.head.span[i]
			}
		}
		if dst == nil {
			continue // b has no node on this layer; l's chain already terminates
		}

		// In the concatenated order dst sits after all l.length rows and
		// posB bottom edges from b's head.
		span := l.length + posB - posA
		if span < 1 {
			return fmt.Errorf("skiplist: internal merge span invalid on layer %d: %d", i+1, span)
		}
		plans = append(plans, mergePlan[K]{layer: i, src: src, dst: dst, span: span})
	}

	for _, p := range plans {
		p.src.next[p.layer] = p.dst
		p.src.span[p.layer] = p.span
	}

	for id, n := range b.byID {
		l.byID[id] = n
	}
	l.length += b.length

	b.reset()
	return nil
}
