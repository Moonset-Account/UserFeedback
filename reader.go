package pagemap

import (
	"errors"
	"fmt"
	"io"
	"math"
	"sync"
	"sync/atomic"
)

// Reader is a pinned, immutable read view of one root version. A Reader keeps
// the version alive for reclaim purposes: physical pages referenced by this
// version cannot be returned to the allocator while the Reader is open.
//
// Readers are safe for concurrent use by multiple goroutines. Each Reader must
// be closed exactly once; use defer r.Close().
type Reader struct {
	store *Store
	root  *Root

	closeOnce sync.Once
	closed    atomic.Bool
}

// Version returns the pinned root version id.
func (r *Reader) Version() VersionID { return r.root.id }

// PageSize returns the page size of the mapping.
func (r *Reader) PageSize() uint64 { return r.root.pageSize }

// ObjectSize returns the unchanged logical length of obj. The length is the
// original input length and is not reduced by holes.
func (r *Reader) ObjectSize(obj ObjectID) (uint64, bool) {
	return r.root.ObjectSize(obj)
}

// ObjectIDs lists all objects in this version.
func (r *Reader) ObjectIDs() []ObjectID { return r.root.ObjectIDs() }

// Extents returns the surviving (non-hole) extents of obj in logical order.
func (r *Reader) Extents(obj ObjectID) []Extent { return r.root.Extents(obj) }

// Read copies len(p) logical bytes of obj starting at logical offset off into
// p. Bytes covered by holes are zero; mapped bytes come from the physical
// page intervals. It returns the number of bytes written and io.EOF when the
// request reaches past the object's logical end (the returned slice length is
// then capped to the object size, matching io.ReaderAt semantics).
func (r *Reader) Read(obj ObjectID, off uint64, p []byte) (int, error) {
	if r.closed.Load() {
		return 0, ErrReaderClosed
	}
	if p == nil {
		return 0, nil
	}
	size, ok := r.root.sizes[obj]
	if !ok {
		return 0, fmt.Errorf("%w: object %d", ErrUnknownObject, obj)
	}
	if off >= size {
		return 0, io.EOF
	}
	n := uint64(len(p))
	capped := false
	if off+n > size {
		n = size - off
		capped = true
	}
	buf := p[:n]
	for i := range buf {
		buf[i] = 0 // every logical byte defaults to zero -> holes read as zero
	}

	pageCache := make(map[PageID][]byte)
	copySegment := func(page PageID, physOff, length uint64, dst []byte) error {
		data, ok := pageCache[page]
		if !ok {
			// A pin held by this Reader guarantees its pages were not reclaimed
			// while it is open; this guard mainly covers readers acquired after
			// the pages were already returned.
			if r.store.pageReleased(page) {
				return fmt.Errorf("%w: page %d", ErrPageReclaimed, page)
			}
			d, err := r.store.pages.ReadPage(page)
			if err != nil {
				return err
			}
			if uint64(len(d)) != r.root.pageSize {
				return fmt.Errorf("%w: page %d has %d bytes, want %d",
					ErrMappingCorrupt, page, len(d), r.root.pageSize)
			}
			pageCache[page] = d
			data = d
		}
		if physOff > uint64(len(data)) || length > uint64(len(data))-physOff {
			return fmt.Errorf("%w: page %d interval [%d,+%d)", ErrMappingCorrupt, page, physOff, length)
		}
		copy(dst, data[physOff:physOff+length])
		return nil
	}

	end := off + n
	for _, e := range r.root.extents {
		if e.Object != obj {
			continue
		}
		if e.LogEnd() <= off {
			continue
		}
		if e.LogStart >= end {
			break
		}
		lo := maxU64(e.LogStart, off)
		hi := minU64(e.LogEnd(), end)
		if lo < hi {
			delta := lo - e.LogStart
			dst := buf[lo-off : hi-off]
			if err := copySegment(e.Page, e.PhysOff+delta, hi-lo, dst); err != nil {
				return 0, err
			}
		}
	}

	if capped {
		return int(n), io.EOF
	}
	return int(n), nil
}

// ReadFull returns exactly length logical bytes starting at off, synthesizing
// zeros for holes. It returns an error if the interval extends past the
// object's fixed logical size.
func (r *Reader) ReadFull(obj ObjectID, off, length uint64) ([]byte, error) {
	if length > math.MaxInt32 {
		return nil, fmt.Errorf("pagemap: read length %d too large", length)
	}
	buf := make([]byte, int(length))
	n, err := r.Read(obj, off, buf)
	if err != nil && !errors.Is(err, io.EOF) {
		return nil, err
	}
	if n != len(buf) {
		return buf[:n], io.ErrUnexpectedEOF
	}
	return buf, nil
}

// Object returns an io.ReaderAt view of one object in this version.
func (r *Reader) Object(obj ObjectID) (*ObjectView, error) {
	size, ok := r.root.ObjectSize(obj)
	if !ok {
		return nil, fmt.Errorf("%w: object %d", ErrUnknownObject, obj)
	}
	return &ObjectView{reader: r, obj: obj, size: size}, nil
}

// Close releases the version pin. When this was the last pin on a version
// that blocks reclaim, the library may return its exclusively referenced
// pages to the allocator. Closing an already-closed Reader is a no-op.
func (r *Reader) Close() error {
	var closeErr error
	r.closeOnce.Do(func() {
		r.closed.Store(true)
		closeErr = r.store.releaseReader(r)
	})
	return closeErr
}

// ObjectView is an io.ReaderAt over one object of a pinned version.
type ObjectView struct {
	reader *Reader
	obj    ObjectID
	size   uint64
}

// Size returns the object's fixed logical length.
func (v *ObjectView) Size() uint64 { return v.size }

// ReadAt implements io.ReaderAt. Offsets are int64 as in the standard
// interface; holes read as zero.
func (v *ObjectView) ReadAt(p []byte, off int64) (int, error) {
	if off < 0 {
		return 0, fmt.Errorf("pagemap: negative offset %d", off)
	}
	return v.reader.Read(v.obj, uint64(off), p)
}
