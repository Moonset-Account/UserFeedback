package pagemap_test

import (
	"context"
	"testing"

	"pagemap"
)

// Synthetic packed-page layout, page size 128 bytes:
//
//	PAGE 100 (object A full first fragment):
//	  A logical [0,64)   -> P100 phys [0,64)
//	PAGE 200 (shared tail page, three small objects packed):
//	  A logical [64,100) len36 -> P200 phys [0,36)
//	  B logical [0,48)   len48 -> P200 phys [64,112)
//	  C logical [0,8)    len8  -> P200 phys [120,128)
//	PAGE 300: D logical [0,16) -> P300 phys [0,16)   (exclusive)
//	PAGE 301: E logical [0,32) -> P301 phys [8,40)   (exclusive, offset)
//	Allocator initial free pool: pages 900, 901 (the "available empty pages").
const testPageSize uint64 = 128

const (
	objA pagemap.ObjectID = 1
	objB pagemap.ObjectID = 2
	objC pagemap.ObjectID = 3
	objD pagemap.ObjectID = 4
	objE pagemap.ObjectID = 5

	pageFullA  pagemap.PageID = 100
	pageShared pagemap.PageID = 200
	pageD      pagemap.PageID = 300
	pageE      pagemap.PageID = 301
	pageFree1  pagemap.PageID = 900
	pageFree2  pagemap.PageID = 901
)

func layoutSizes() map[pagemap.ObjectID]uint64 {
	return map[pagemap.ObjectID]uint64{
		objA: 100,
		objB: 48,
		objC: 8,
		objD: 16,
		objE: 32,
	}
}

func layoutExtents() []pagemap.Extent {
	return []pagemap.Extent{
		{Object: objA, LogStart: 0, Length: 64, Page: pageFullA, PhysOff: 0},
		{Object: objA, LogStart: 64, Length: 36, Page: pageShared, PhysOff: 0},
		{Object: objB, LogStart: 0, Length: 48, Page: pageShared, PhysOff: 64},
		{Object: objC, LogStart: 0, Length: 8, Page: pageShared, PhysOff: 120},
		{Object: objD, LogStart: 0, Length: 16, Page: pageD, PhysOff: 0},
		{Object: objE, LogStart: 0, Length: 32, Page: pageE, PhysOff: 8},
	}
}

// patternByte is the deterministic synthetic content of logical offset off of
// an object. Every mapped logical byte is seeded with this value at its
// physical location, so reads can be checked exactly.
func patternByte(obj pagemap.ObjectID, off uint64) byte {
	return byte((uint64(obj)*1009 + off*31 + 0x5A) & 0xff)
}

func expectedPattern(obj pagemap.ObjectID, off, n uint64) []byte {
	b := make([]byte, n)
	for i := range b {
		b[i] = patternByte(obj, off+uint64(i))
	}
	return b
}

// seedLayout writes deterministic bytes into every physical interval of the
// layout. Intervals are disjoint by construction.
func seedLayout(t *testing.T, space *pagemap.MemPageSpace, exts []pagemap.Extent) {
	t.Helper()
	for _, e := range exts {
		data := make([]byte, e.Length)
		for i := range data {
			data[i] = patternByte(e.Object, e.LogStart+uint64(i))
		}
		if err := space.LoadInterval(e.Page, e.PhysOff, data); err != nil {
			t.Fatalf("seed page %d off %d: %v", e.Page, e.PhysOff, err)
		}
	}
}

// env bundles the durable directory, synthetic page space and allocator.
type env struct {
	dir     string
	space   *pagemap.MemPageSpace
	alloc   *pagemap.MemAllocator
	sizes   map[pagemap.ObjectID]uint64
	extents []pagemap.Extent
}

func newEnv(t *testing.T) *env {
	t.Helper()
	e := &env{
		dir:     t.TempDir(),
		space:   pagemap.NewMemPageSpace(testPageSize),
		alloc:   pagemap.NewMemAllocator([]pagemap.PageID{pageFree1, pageFree2}),
		sizes:   layoutSizes(),
		extents: layoutExtents(),
	}
	seedLayout(t, e.space, e.extents)
	return e
}

// openStore opens the store on e.dir, bootstrapping from the layout on first
// use. The store is closed via t.Cleanup.
func (e *env) openStore(t *testing.T, fault pagemap.FaultHook) *pagemap.Store {
	t.Helper()
	s, err := pagemap.Open(context.Background(), pagemap.Options{
		Dir:       e.dir,
		PageSize:  testPageSize,
		Pages:     e.space,
		Allocator: e.alloc,
		Initial:   &pagemap.InitialState{Sizes: e.sizes, Extents: e.extents},
		Fault:     fault,
	})
	if err != nil {
		t.Fatalf("pagemap.Open: %v", err)
	}
	t.Cleanup(func() { _ = s.Close() })
	return s
}

// reopenStore opens a fresh Store on the same directory, simulating process
// restart after abandoning the previous instance.
func (e *env) reopenStore(t *testing.T, fault pagemap.FaultHook) *pagemap.Store {
	t.Helper()
	return e.openStore(t, fault)
}

// mustCurrent pins the current version and registers Close with the test.
func mustCurrent(t *testing.T, s *pagemap.Store) *pagemap.Reader {
	t.Helper()
	r, err := s.CurrentReader()
	if err != nil {
		t.Fatalf("CurrentReader: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	return r
}

// mustReader pins a specific version and registers Close with the test.
func mustReader(t *testing.T, s *pagemap.Store, v pagemap.VersionID) *pagemap.Reader {
	t.Helper()
	r, err := s.Reader(v)
	if err != nil {
		t.Fatalf("Reader(%d): %v", v, err)
	}
	t.Cleanup(func() { _ = r.Close() })
	return r
}

// readFullOrFail reads exactly n bytes at off through r.
func readFullOrFail(t *testing.T, r *pagemap.Reader, obj pagemap.ObjectID, off, n uint64) []byte {
	t.Helper()
	b, err := r.ReadFull(obj, off, n)
	if err != nil {
		t.Fatalf("ReadFull object %d off %d n %d: %v", obj, off, n, err)
	}
	return b
}

// findEntry returns the reclaim entry for p or fails the test.
func findEntry(t *testing.T, s *pagemap.Store, p pagemap.PageID) pagemap.ReclaimEntry {
	t.Helper()
	for _, e := range s.ReclaimList() {
		if e.Page == p {
			return e
		}
	}
	t.Fatalf("reclaim list has no entry for page %d: %+v", p, s.ReclaimList())
	return pagemap.ReclaimEntry{}
}

func ctxBG() context.Context { return context.Background() }
