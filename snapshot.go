package skiplist

import (
	"fmt"
	"sort"
)

// Snapshot is an immutable, point-in-time read-only view of a List.
//
// A snapshot owns a sorted copy of the rows captured at Snapshot time plus a
// row-id -> rank index. Because it never shares mutable node structures with
// the source list, later Insert, SplitAt and Merge operations on the source
// (including repeated split/merge cycles) cannot change what the snapshot
// returns. All read methods of Reader are supported.
type Snapshot[K any] struct {
	cmp      Compare[K]
	maxLevel int
	rows     []Row[K] // sorted by (Key, RowID); never mutated after creation
	rank     map[int64]int
}

// Snapshot returns a consistent read-only snapshot of l's current contents.
// Taking a snapshot is O(n) in the number of rows and copies the Row values.
func (l *List[K]) Snapshot() *Snapshot[K] {
	rows := make([]Row[K], 0, l.length)
	for x := l.head.next[0]; x != nil; x = x.next[0] {
		rows = append(rows, x.asRow())
	}
	rank := make(map[int64]int, len(rows))
	for i := range rows {
		rank[rows[i].RowID] = i + 1
	}
	return &Snapshot[K]{
		cmp:      l.cmp,
		maxLevel: l.maxLevel,
		rows:     rows,
		rank:     rank,
	}
}

// Len returns the number of rows captured in the snapshot.
func (s *Snapshot[K]) Len() int { return len(s.rows) }

// MaxLevel returns the maximum tower height configured on the source list.
func (s *Snapshot[K]) MaxLevel() int { return s.maxLevel }

// Rows returns a defensive copy of all captured rows in (Key, RowID) order.
func (s *Snapshot[K]) Rows() []Row[K] {
	out := make([]Row[K], len(s.rows))
	copy(out, s.rows)
	return out
}

// GetByRank returns the row at the 1-based rank captured by the snapshot.
func (s *Snapshot[K]) GetByRank(rank int) (Row[K], bool) {
	if rank < 1 || rank > len(s.rows) {
		return Row[K]{}, false
	}
	return s.rows[rank-1], true
}

// RankOfRow returns the captured 1-based rank of the given row id.
func (s *Snapshot[K]) RankOfRow(rowID int64) (int, bool) {
	r, ok := s.rank[rowID]
	return r, ok
}

// lowerBound returns the first index i with rows[i].Key >= key.
func (s *Snapshot[K]) lowerBound(key K) int {
	return sort.Search(len(s.rows), func(i int) bool {
		return s.cmp(s.rows[i].Key, key) >= 0
	})
}

// RowsByKey returns all captured rows with exactly the given key.
func (s *Snapshot[K]) RowsByKey(key K) []Row[K] {
	i := s.lowerBound(key)
	out := make([]Row[K], 0)
	for ; i < len(s.rows) && s.cmp(s.rows[i].Key, key) == 0; i++ {
		out = append(out, s.rows[i])
	}
	return out
}

// RangeKeys returns all captured rows with lo <= key <= hi.
func (s *Snapshot[K]) RangeKeys(lo, hi K) []Row[K] {
	if s.cmp(lo, hi) > 0 {
		return []Row[K]{}
	}
	i := s.lowerBound(lo)
	out := make([]Row[K], 0)
	for ; i < len(s.rows) && s.cmp(s.rows[i].Key, hi) <= 0; i++ {
		out = append(out, s.rows[i])
	}
	return out
}

// TowerEdges recomputes the edges of tower layer level (1-based) directly
// from the captured bottom order. Span is the rank distance between
// consecutive rows whose fixed level reaches this layer; the first edge is
// measured from the head sentinel (FromRowID == 0).
func (s *Snapshot[K]) TowerEdges(level int) ([]TowerEdge, error) {
	if level < 1 || level > s.maxLevel {
		return nil, fmt.Errorf("%w: layer %d not in [1,%d]",
			ErrInvalidLevel, level, s.maxLevel)
	}
	edges := make([]TowerEdge, 0)
	prevRank := 0
	var prevID int64
	for i, r := range s.rows {
		if r.Level >= level {
			curRank := i + 1
			edges = append(edges, TowerEdge{
				FromRowID: prevID,
				ToRowID:   r.RowID,
				Span:      curRank - prevRank,
			})
			prevRank = curRank
			prevID = r.RowID
		}
	}
	return edges, nil
}

// TowerRowIDs returns the captured row ids visited on tower layer level.
func (s *Snapshot[K]) TowerRowIDs(level int) ([]int64, error) {
	edges, err := s.TowerEdges(level)
	if err != nil {
		return nil, err
	}
	ids := make([]int64, len(edges))
	for i, e := range edges {
		ids[i] = e.ToRowID
	}
	return ids, nil
}

// LevelRows returns the captured rows visited on tower layer level.
func (s *Snapshot[K]) LevelRows(level int) ([]Row[K], error) {
	if level < 1 || level > s.maxLevel {
		return nil, fmt.Errorf("%w: layer %d not in [1,%d]",
			ErrInvalidLevel, level, s.maxLevel)
	}
	out := make([]Row[K], 0)
	for _, r := range s.rows {
		if r.Level >= level {
			out = append(out, r)
		}
	}
	return out, nil
}
