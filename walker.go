package bom

import "context"

// frame is one already-emitted path occurrence together with the index of the
// next outgoing edge to sweep. The same struct is the serializable cursor
// frame (Row carries all chain identity and accumulated quantity).
type frame struct {
	Row     Row `json:"row"`
	EdgeIdx int `json:"edgeIdx"`
}

// dfsWalker is the lazy depth-first engine. Its stack contains the active
// ancestor occurrences; the top frame is the deepest node currently being
// expanded.
type dfsWalker struct {
	RootReturned bool    `json:"rootReturned"`
	Stack        []frame `json:"stack"`
	Emitted      int64   `json:"emitted"`
}

func newDFS(root Row) *dfsWalker {
	return &dfsWalker{
		RootReturned: false,
		Stack:        []frame{{Row: root, EdgeIdx: 0}},
	}
}

// next returns the next DFS row and advances the engine state to the
// position immediately after that row.
func (w *dfsWalker) next(v *Version) (Row, bool) {
	if !w.RootReturned {
		w.RootReturned = true
		r := w.Stack[0].Row
		r.RowSeq = w.Emitted
		w.Emitted++
		return r, true
	}

	for len(w.Stack) > 0 {
		top := len(w.Stack) - 1
		f := &w.Stack[top]
		edgeIndices := v.adj[f.Row.NodeID]
		if f.EdgeIdx >= len(edgeIndices) {
			// This occurrence is fully swept; backtrack to its parent.
			w.Stack = w.Stack[:top]
			continue
		}

		edgeIndex := edgeIndices[f.EdgeIdx]
		f.EdgeIdx++
		e := v.edges[edgeIndex]

		path := appendNodePath(f.Row.Path, e.Child)
		cum := f.Row.CumQty * e.Qty
		pathID := f.Row.PathID + "/" + e.ID
		seq := w.Emitted
		w.Emitted++

		if containsNode(f.Row.Path, e.Child) {
			// Cycle: emit one cycle row and do NOT push the repeated
			// ancestor, so this branch stops here.
			r := buildRow(v, seq, pathID, f.Row.Depth+1, e.Child,
				e.Parent, &e, path, cum, true, e.Child)
			return r, true
		}

		r := buildRow(v, seq, pathID, f.Row.Depth+1, e.Child,
			e.Parent, &e, path, cum, false, "")
		w.Stack = append(w.Stack, frame{Row: r, EdgeIdx: 0})
		return r, true
	}
	return Row{}, false
}

// hasNext reports whether the checkpointed state still has an unswept edge.
// It is a read-only predicate used by the pager to set HasMore without
// consuming an extra row.
func (w *dfsWalker) hasNext(v *Version) bool {
	if !w.RootReturned {
		return true
	}
	for i := range w.Stack {
		f := &w.Stack[i]
		if f.EdgeIdx < len(v.adj[f.Row.NodeID]) {
			return true
		}
	}
	return false
}

// bfsWalker is the lazy breadth-first engine. Queue holds emitted
// occurrences in FIFO level order; Head is the frame currently sweeping its
// outgoing edges. Children are appended at the tail, so all rows of a level
// are emitted before any deeper level.
type bfsWalker struct {
	RootReturned bool    `json:"rootReturned"`
	Queue        []frame `json:"queue"`
	Head         int     `json:"head"`
	Emitted      int64   `json:"emitted"`
}

func newBFS(root Row) *bfsWalker {
	return &bfsWalker{
		RootReturned: false,
		Queue:        []frame{{Row: root, EdgeIdx: 0}},
		Head:         0,
	}
}

func (w *bfsWalker) next(v *Version) (Row, bool) {
	if !w.RootReturned {
		w.RootReturned = true
		r := w.Queue[0].Row
		r.RowSeq = w.Emitted
		w.Emitted++
		return r, true
	}

	for w.Head < len(w.Queue) {
		f := &w.Queue[w.Head]
		edgeIndices := v.adj[f.Row.NodeID]
		if f.EdgeIdx >= len(edgeIndices) {
			w.Head++
			continue
		}

		edgeIndex := edgeIndices[f.EdgeIdx]
		w.Queue[w.Head].EdgeIdx++
		e := v.edges[edgeIndex]

		path := appendNodePath(f.Row.Path, e.Child)
		cum := f.Row.CumQty * e.Qty
		pathID := f.Row.PathID + "/" + e.ID
		seq := w.Emitted
		w.Emitted++

		if containsNode(f.Row.Path, e.Child) {
			// Cycle row; the repeated ancestor is never enqueued, so the
			// cyclic branch stops while the queue continues with siblings.
			r := buildRow(v, seq, pathID, f.Row.Depth+1, e.Child,
				e.Parent, &e, path, cum, true, e.Child)
			return r, true
		}

		r := buildRow(v, seq, pathID, f.Row.Depth+1, e.Child,
			e.Parent, &e, path, cum, false, "")
		w.Queue = append(w.Queue, frame{Row: r, EdgeIdx: 0})
		return r, true
	}
	return Row{}, false
}

func (w *bfsWalker) hasNext(v *Version) bool {
	for i := w.Head; i < len(w.Queue); i++ {
		f := &w.Queue[i]
		if f.EdgeIdx < len(v.adj[f.Row.NodeID]) {
			return true
		}
	}
	return false
}

// Scanner pulls rows from one (Version, Root, Order) traversal. A Scanner is
// not safe for concurrent use; create one per scan/page.
type Scanner struct {
	ctx   context.Context
	v     *Version
	root  NodeID
	order Order

	dfs *dfsWalker
	bfs *bfsWalker

	err error
}

func newScanner(ctx context.Context, v *Version, root NodeID, order Order, cp *cursorData) (*Scanner, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	s := &Scanner{ctx: ctx, v: v, root: root, order: order}

	if cp != nil {
		if cp.Order != order.tokenValue() {
			return nil, ErrCursorOrder
		}
		if order == OrderDFS {
			if cp.DFS == nil {
				return nil, fmtCursor("missing DFS checkpoint")
			}
			s.dfs = &dfsWalker{
				RootReturned: cp.DFS.RootReturned,
				Stack:        cp.DFS.Stack,
				Emitted:      cp.Emitted,
			}
		} else {
			if cp.BFS == nil {
				return nil, fmtCursor("missing BFS checkpoint")
			}
			s.bfs = &bfsWalker{
				RootReturned: cp.BFS.RootReturned,
				Queue:        cp.BFS.Queue,
				Head:         0,
				Emitted:      cp.Emitted,
			}
		}
		return s, nil
	}

	anchor := rootRow(v, root)
	if order == OrderDFS {
		s.dfs = newDFS(anchor)
	} else {
		s.bfs = newBFS(anchor)
	}
	return s, nil
}

// Next returns the next row. When the scan is exhausted it returns the zero
// Row and false; check Err for context or internal failures.
func (s *Scanner) Next() (Row, bool) {
	if s.err != nil {
		return Row{}, false
	}
	if err := s.ctx.Err(); err != nil {
		s.err = err
		return Row{}, false
	}
	if s.order == OrderDFS {
		return s.dfs.next(s.v)
	}
	return s.bfs.next(s.v)
}

// Err returns the terminal error (e.g. context cancellation), if any.
func (s *Scanner) Err() error { return s.err }

// HasNext reports whether at least one more row can be produced from the
// current checkpointed position without pulling it.
func (s *Scanner) HasNext() bool {
	if s.err != nil {
		return false
	}
	if s.order == OrderDFS {
		return s.dfs.hasNext(s.v)
	}
	return s.bfs.hasNext(s.v)
}

// Cursor serializes the exact continuation position after the last row
// returned by Next. The token is opaque and bound to the version fingerprint.
func (s *Scanner) Cursor() (string, error) {
	cp := &cursorData{
		Format:      cursorFormatVersion,
		VersionID:   s.v.ID(),
		Fingerprint: s.v.Fingerprint(),
		Root:        s.root,
		Order:       s.order.tokenValue(),
	}
	if s.order == OrderDFS {
		cp.Emitted = s.dfs.Emitted
		cp.DFS = &cursorDFS{
			RootReturned: s.dfs.RootReturned,
			Stack:        s.dfs.Stack,
		}
	} else {
		cp.Emitted = s.bfs.Emitted
		// Drop fully swept prefix frames: the cursor only needs the current
		// frame and the waiting FIFO tail (the BFS frontier).
		tail := s.bfs.Queue[s.bfs.Head:]
		cp.BFS = &cursorBFS{
			RootReturned: s.bfs.RootReturned,
			Queue:        tail,
		}
	}
	return encodeCursor(cp)
}
