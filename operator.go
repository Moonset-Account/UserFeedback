package bom

import (
	"context"
	"fmt"
)

// Operator is the recursive BOM expansion query operator. It is stateless and
// safe for concurrent use; each Scan/Page call owns its traversal state.
type Operator struct{}

// NewOperator creates an Operator.
func NewOperator() *Operator { return &Operator{} }

// Scan starts a lazy streaming scan of (v, root, order). The returned
// Scanner pulls rows on demand; nothing beyond the traversal frontier is
// expanded ahead of time.
func (op *Operator) Scan(ctx context.Context, v *Version, root NodeID, order Order) (*Scanner, error) {
	if v == nil {
		return nil, fmt.Errorf("%w: nil version", ErrInvalidInput)
	}
	if root == "" {
		return nil, fmt.Errorf("%w: empty root", ErrInvalidInput)
	}
	if !order.valid() {
		return nil, fmt.Errorf("%w: order must be OrderDFS or OrderBFS", ErrInvalidInput)
	}
	if !v.HasNode(root) {
		return nil, fmt.Errorf("%w: %q", ErrRootNotFound, root)
	}
	return newScanner(ctx, v, root, order, nil)
}

// All runs a complete scan and returns every row in traversal order. It is a
// convenience for callers that want the full result; pagination should use
// Page so that no full expansion is needed.
func (op *Operator) All(ctx context.Context, v *Version, root NodeID, order Order) ([]Row, error) {
	sc, err := op.Scan(ctx, v, root, order)
	if err != nil {
		return nil, err
	}
	var rows []Row
	for {
		r, ok := sc.Next()
		if !ok {
			if err := sc.Err(); err != nil {
				return nil, err
			}
			return rows, nil
		}
		rows = append(rows, r)
	}
}

// PageRequest is one paginated query.
//
// For the first page set Version, Root, Order and PageSize and leave After
// empty. For continuation pass the NextCursor returned by the previous Page
// as After; the cursor is bound to the same Version and carries Root/Order,
// so Root/Order may be left zero, but if Order is set it must match the
// cursor.
type PageRequest struct {
	Version  *Version
	Root     NodeID
	Order    Order
	PageSize int
	After    string
}

// Page is one page of rows. NextCursor is empty when HasMore is false.
type Page struct {
	Rows       []Row
	NextCursor string
	HasMore    bool
}

// Page executes one page without pre-expanding the remaining paths. The
// returned cursor is the exact continuation position after the last row of
// this page; feeding it back as PageRequest.After reproduces the suffix in
// the same order as a single uninterrupted Scan.
func (op *Operator) Page(ctx context.Context, req PageRequest) (*Page, error) {
	if req.Version == nil {
		return nil, fmt.Errorf("%w: nil version", ErrInvalidInput)
	}
	if req.PageSize <= 0 {
		return nil, ErrPageSize
	}

	order := req.Order
	root := req.Root
	var cp *cursorData

	if req.After != "" {
		decoded, err := decodeCursor(req.After)
		if err != nil {
			return nil, err
		}
		if decoded.VersionID != req.Version.ID() ||
			decoded.Fingerprint != req.Version.Fingerprint() {
			return nil, ErrVersionMismatch
		}
		if root != "" && decoded.Root != root {
			return nil, fmt.Errorf("%w: cursor root %q != request root %q",
				ErrVersionMismatch, decoded.Root, root)
		}
		root = decoded.Root

		cursorOrder, ok := orderFromToken(decoded.Order)
		if !ok {
			return nil, fmt.Errorf("%w: unknown order in cursor", ErrInvalidCursor)
		}
		if order == OrderUnknown {
			order = cursorOrder
		} else if order != cursorOrder {
			return nil, fmt.Errorf("%w: request %s vs cursor %s",
				ErrCursorOrder, order.tokenValue(), decoded.Order)
		}
		cp = decoded
	} else {
		if root == "" {
			return nil, fmt.Errorf("%w: empty root", ErrInvalidInput)
		}
		if !order.valid() {
			return nil, fmt.Errorf("%w: order must be OrderDFS or OrderBFS", ErrInvalidInput)
		}
		if !req.Version.HasNode(root) {
			return nil, fmt.Errorf("%w: %q", ErrRootNotFound, root)
		}
	}

	if err := ctx.Err(); err != nil {
		return nil, err
	}

	sc, err := newScanner(ctx, req.Version, root, order, cp)
	if err != nil {
		return nil, err
	}

	page := &Page{Rows: make([]Row, 0, req.PageSize)}
	for len(page.Rows) < req.PageSize {
		r, ok := sc.Next()
		if !ok {
			if err := sc.Err(); err != nil {
				return nil, err
			}
			break
		}
		page.Rows = append(page.Rows, r)
	}
	if err := sc.Err(); err != nil {
		return nil, err
	}

	// Probe the read-only state predicate so a page that ends exactly at
	// the last row reports HasMore=false and no trailing empty page.
	if sc.HasNext() {
		page.HasMore = true
		token, err := sc.Cursor()
		if err != nil {
			return nil, err
		}
		page.NextCursor = token
	}
	return page, nil
}
