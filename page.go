package pagemap

import (
	"sync"
)

// PageSpace is the boundary to the raw physical page device / page cache.
// The mapping library reads mapped bytes through it; hole synthesis and
// mapping metadata live in the library. Implementations must be safe for
// concurrent reads.
type PageSpace interface {
	// ReadPage returns the exactly PageSize bytes of physical page id. The
	// returned slice must not be mutated by the caller.
	ReadPage(id PageID) ([]byte, error)
}

// MemPageSpace is an in-memory PageSpace used by synthetic/offline tests and
// small local programs. It is safe for concurrent use.
type MemPageSpace struct {
	mu       sync.RWMutex
	pageSize uint64
	pages    map[PageID][]byte
}

// NewMemPageSpace creates an empty in-memory page space with the given page
// size. A page size of zero defaults to DefaultPageSize.
func NewMemPageSpace(pageSize uint64) *MemPageSpace {
	if pageSize == 0 {
		pageSize = DefaultPageSize
	}
	return &MemPageSpace{pageSize: pageSize, pages: make(map[PageID][]byte)}
}

// PageSize returns the configured physical page size.
func (m *MemPageSpace) PageSize() uint64 {
	return m.pageSize
}

// Load stores a full page. data must have exactly PageSize bytes; the slice is
// copied so later caller mutations do not affect the space.
func (m *MemPageSpace) Load(id PageID, data []byte) error {
	if uint64(len(data)) != m.pageSize {
		return ErrMappingCorrupt
	}
	cp := make([]byte, len(data))
	copy(cp, data)
	m.mu.Lock()
	m.pages[id] = cp
	m.mu.Unlock()
	return nil
}

// LoadInterval writes length bytes of data at offset into page id, allocating a
// zero-filled page when absent. It is a test/seed helper for packing several
// object fragments into one page.
func (m *MemPageSpace) LoadInterval(id PageID, offset uint64, data []byte) error {
	if offset > m.pageSize || uint64(len(data)) > m.pageSize-offset {
		return ErrMappingCorrupt
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	p, ok := m.pages[id]
	if !ok {
		p = make([]byte, m.pageSize)
		m.pages[id] = p
	}
	copy(p[offset:], data)
	return nil
}

// ReadPage implements PageSpace. It returns a copy so callers cannot mutate
// stored page bytes.
func (m *MemPageSpace) ReadPage(id PageID) ([]byte, error) {
	m.mu.RLock()
	p, ok := m.pages[id]
	m.mu.RUnlock()
	if !ok {
		return nil, ErrPageNotLoaded
	}
	cp := make([]byte, len(p))
	copy(cp, p)
	return cp, nil
}

// PageBytes returns a copy of the raw page bytes for test assertions.
func (m *MemPageSpace) PageBytes(id PageID) ([]byte, error) {
	return m.ReadPage(id)
}
