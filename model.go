// Package bom implements a lazy, cursor-paginable recursive expansion of a
// material (BOM) edge table into assembly detail rows.
//
// The expansion is a streaming query operator: every row is produced on
// demand by a deterministic depth-first or breadth-first traversal. A page
// cursor serializes only the traversal frontier, so pagination never
// pre-expands the whole path forest.
package bom

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
)

// NodeID identifies a material / part.
type NodeID string

// Order selects the traversal order of the expansion operator.
type Order int

const (
	// OrderUnknown is the zero value and is rejected for a first page.
	OrderUnknown Order = 0
	// OrderDFS emits rows in pre-order depth-first order. Sibling edges are
	// visited in ascending Seq (then stable input order).
	OrderDFS Order = 1
	// OrderBFS emits rows level by level. Sibling edges are visited in
	// ascending Seq (then stable input order).
	OrderBFS Order = 2
)

func (o Order) valid() bool { return o == OrderDFS || o == OrderBFS }

func (o Order) tokenValue() string {
	switch o {
	case OrderDFS:
		return "dfs"
	case OrderBFS:
		return "bfs"
	default:
		return "unknown"
	}
}

func orderFromToken(s string) (Order, bool) {
	switch s {
	case "dfs":
		return OrderDFS, true
	case "bfs":
		return OrderBFS, true
	default:
		return OrderUnknown, false
	}
}

// Sentinel errors. Callers can use errors.Is to classify failures.
var (
	// ErrInvalidInput is returned when a Version or request is malformed.
	ErrInvalidInput = errors.New("bom: invalid input")
	// ErrRootNotFound is returned when the requested root is not part of
	// the immutable version.
	ErrRootNotFound = errors.New("bom: root node not found in version")
	// ErrVersionMismatch is returned when a cursor is presented to a
	// Version whose identity/fingerprint differs from the one the cursor was
	// bound to.
	ErrVersionMismatch = errors.New("bom: cursor is bound to a different immutable input version")
	// ErrInvalidCursor is returned when a cursor token cannot be decoded or
	// fails its integrity check.
	ErrInvalidCursor = errors.New("bom: invalid cursor token")
	// ErrCursorOrder is returned when a request explicitly asks for an order
	// that differs from the order recorded in the continuation cursor.
	ErrCursorOrder = errors.New("bom: cursor order conflicts with request order")
	// ErrPageSize is returned for non-positive page sizes.
	ErrPageSize = errors.New("bom: page size must be positive")
)

// Edge is one material-table line: Qty units of Child are required per unit
// of Parent. Seq gives the fixed sibling ordering key (smaller first).
//
// ID is optional. When empty, NewVersion assigns a stable unique edge key
// derived from Child/Seq/input position. The assigned key is what Row.PathID
// is built from, so path identifiers stay stable across pages and scans.
type Edge struct {
	ID     string  `json:"id,omitempty"`
	Parent NodeID  `json:"parent"`
	Child  NodeID  `json:"child"`
	Seq    int     `json:"seq"`
	Qty    float64 `json:"qty"`
}

// Node is a material record. A Name is optional; rows fall back to the ID.
type Node struct {
	ID   NodeID `json:"id"`
	Name string `json:"name,omitempty"`
}

// Version is an immutable snapshot of the material table. Every cursor token
// is bound to Version.ID and Version.Fingerprint.
//
// A Version is safe for concurrent use by multiple Operators/Scanners after
// construction. The input slices passed to NewVersion are copied, and
// accessors return copies, so later caller mutation cannot affect a version.
type Version struct {
	id          string
	fingerprint string
	nodes       map[NodeID]Node
	edges       []Edge // normalized, length equals the input edge slice
	// adj[parent] lists indices into edges, sorted by (Seq, input index).
	adj map[NodeID][]int
}

// NewVersion builds an immutable version from nodes and edges.
//
// Edge endpoints that are absent from nodes are automatically registered as
// anonymous nodes, so an edge-only fixture is valid. It rejects empty
// endpoints, non-finite or negative quantities, duplicate node IDs and
// duplicate explicit edge IDs.
func NewVersion(id string, nodes []Node, edges []Edge) (*Version, error) {
	v := &Version{
		nodes: make(map[NodeID]Node, len(nodes)+len(edges)),
		edges: make([]Edge, len(edges)),
		adj:   make(map[NodeID][]int),
	}

	for _, n := range nodes {
		if n.ID == "" {
			return nil, fmt.Errorf("%w: node with empty ID", ErrInvalidInput)
		}
		if _, exists := v.nodes[n.ID]; exists {
			return nil, fmt.Errorf("%w: duplicate node ID %q", ErrInvalidInput, n.ID)
		}
		v.nodes[n.ID] = n
	}

	seenKey := make(map[string]int, len(edges))
	for i := range edges {
		e := edges[i]
		if e.Parent == "" || e.Child == "" {
			return nil, fmt.Errorf("%w: edge #%d has empty parent or child", ErrInvalidInput, i)
		}
		if math.IsNaN(e.Qty) || math.IsInf(e.Qty, 0) || e.Qty < 0 {
			return nil, fmt.Errorf("%w: edge #%d (%s->%s) has invalid qty %v",
				ErrInvalidInput, i, e.Parent, e.Child, e.Qty)
		}
		if e.ID != "" {
			if prev, dup := seenKey[e.ID]; dup {
				return nil, fmt.Errorf("%w: duplicate edge ID %q (edges #%d and #%d)",
					ErrInvalidInput, e.ID, prev, i)
			}
			seenKey[e.ID] = i
		} else {
			// Assign a stable unique key. Natural key is child@seq; if it
			// collides with another auto/explicit key, suffix the input index.
			key := fmt.Sprintf("%s@%d", e.Child, e.Seq)
			if _, collision := seenKey[key]; collision {
				key = fmt.Sprintf("%s#%d", key, i)
			}
			e.ID = key
			seenKey[key] = i
		}

		v.edges[i] = e
		// Ensure every endpoint has a node record (anonymous if necessary).
		if _, ok := v.nodes[e.Parent]; !ok {
			v.nodes[e.Parent] = Node{ID: e.Parent}
		}
		if _, ok := v.nodes[e.Child]; !ok {
			v.nodes[e.Child] = Node{ID: e.Child}
		}
	}

	// Build per-parent adjacency with the deterministic sibling order:
	// ascending Seq first, then the original input position (stable).
	for i, e := range v.edges {
		v.adj[e.Parent] = append(v.adj[e.Parent], i)
	}
	for _, idx := range v.adj {
		sort.SliceStable(idx, func(a, b int) bool {
			ea := v.edges[idx[a]]
			eb := v.edges[idx[b]]
			if ea.Seq != eb.Seq {
				return ea.Seq < eb.Seq
			}
			return idx[a] < idx[b]
		})
	}

	v.fingerprint = computeFingerprint(v)
	if strings.TrimSpace(id) == "" {
		v.id = "v-" + v.fingerprint[:12]
	} else {
		v.id = id
	}
	return v, nil
}

// ID returns the immutable version identifier (explicit ID or content-derived).
func (v *Version) ID() string { return v.id }

// Fingerprint returns the SHA-256 hex fingerprint of the normalized input.
func (v *Version) Fingerprint() string { return v.fingerprint }

// Node returns the material record for id.
func (v *Version) Node(id NodeID) (Node, bool) {
	n, ok := v.nodes[id]
	return n, ok
}

// HasNode reports whether id is known to the version.
func (v *Version) HasNode(id NodeID) bool {
	_, ok := v.nodes[id]
	return ok
}

// Edges returns a defensive copy of the normalized edge table in input order.
func (v *Version) Edges() []Edge {
	out := make([]Edge, len(v.edges))
	copy(out, v.edges)
	return out
}

func computeFingerprint(v *Version) string {
	h := sha256.New()
	writeLenString := func(s string) {
		var lenBuf [8]byte
		binary.BigEndian.PutUint64(lenBuf[:], uint64(len(s)))
		_, _ = h.Write(lenBuf[:])
		_, _ = h.Write([]byte(s))
	}

	nodeIDs := make([]NodeID, 0, len(v.nodes))
	for id := range v.nodes {
		nodeIDs = append(nodeIDs, id)
	}
	sort.Slice(nodeIDs, func(i, j int) bool { return nodeIDs[i] < nodeIDs[j] })
	for _, id := range nodeIDs {
		n := v.nodes[id]
		writeLenString(string(n.ID))
		writeLenString(n.Name)
	}

	for i, e := range v.edges {
		writeLenString(strconv.Itoa(i))
		writeLenString(e.ID)
		writeLenString(string(e.Parent))
		writeLenString(string(e.Child))
		writeLenString(strconv.FormatFloat(e.Qty, 'g', -1, 64))
		writeLenString(strconv.Itoa(e.Seq))
	}
	return hex.EncodeToString(h.Sum(nil))
}

// containsNode reports whether id is on the current path chain.
func containsNode(path []NodeID, id NodeID) bool {
	for _, n := range path {
		if n == id {
			return true
		}
	}
	return false
}

// appendNodePath returns a new slice containing path followed by id.
func appendNodePath(path []NodeID, id NodeID) []NodeID {
	out := make([]NodeID, 0, len(path)+1)
	out = append(out, path...)
	out = append(out, id)
	return out
}
