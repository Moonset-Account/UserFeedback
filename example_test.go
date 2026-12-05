package pagemap_test

import (
	"bytes"
	"context"
	"fmt"
	"os"

	"pagemap"
)

// ExampleStore_punchHoleAndReclaim walks the full public workflow on synthetic
// data: a page owned exclusively by object 1 and a page packed with objects 2
// and 3. It is executed by `go test` and its output is asserted.
func ExampleStore_punchHoleAndReclaim() {
	dir, err := os.MkdirTemp("", "pagemap-example-*")
	if err != nil {
		panic(err)
	}
	defer os.RemoveAll(dir)

	space := pagemap.NewMemPageSpace(128)
	alloc := pagemap.NewMemAllocator([]pagemap.PageID{900})

	exts := []pagemap.Extent{
		// Object 1 (size 16) lives alone on physical page 100.
		{Object: 1, LogStart: 0, Length: 16, Page: 100, PhysOff: 0},
		// Objects 2 and 3 are small tails packed into shared page 200.
		{Object: 2, LogStart: 0, Length: 8, Page: 200, PhysOff: 0},
		{Object: 3, LogStart: 0, Length: 8, Page: 200, PhysOff: 64},
	}
	for _, e := range exts {
		data := bytes.Repeat([]byte{byte(e.Object)}, int(e.Length))
		if err := space.LoadInterval(e.Page, e.PhysOff, data); err != nil {
			panic(err)
		}
	}

	s, err := pagemap.Open(context.Background(), pagemap.Options{
		Dir:       dir,
		PageSize:  128,
		Pages:     space,
		Allocator: alloc,
		Initial: &pagemap.InitialState{
			Sizes:   map[pagemap.ObjectID]uint64{1: 16, 2: 8, 3: 8},
			Extents: exts,
		},
	})
	if err != nil {
		panic(err)
	}
	defer s.Close()

	// A reader pins the old V1 version before the hole is published.
	oldReader, err := s.CurrentReader()
	if err != nil {
		panic(err)
	}

	res, err := s.PunchHoles(context.Background(), []pagemap.Hole{
		{Object: 1, Start: 0, End: 16}, // punch the whole exclusive object
	})
	if err != nil {
		panic(err)
	}
	entry := res.Reclaim[0]
	fmt.Printf("new version=%d reclaim page=%d state=%s blocked=%v\n",
		res.Version, entry.Page, entry.State, entry.BlockingVersions)

	newReader, err := s.CurrentReader()
	if err != nil {
		panic(err)
	}
	holeBytes, err := newReader.ReadFull(1, 0, 16)
	if err != nil {
		panic(err)
	}
	fmt.Printf("new version hole reads zero=%v logical size=%d\n",
		bytes.Equal(holeBytes, make([]byte, 16)), mustSize(newReader, 1))

	oldBytes, err := oldReader.ReadFull(1, 0, 16)
	if err != nil {
		panic(err)
	}
	fmt.Printf("pinned old version keeps byte=%d\n", oldBytes[0])
	fmt.Printf("page100 returned while old reader open=%v\n", alloc.IsFree(100))

	// Last old reader exits -> its exclusively referenced page is returned.
	if err := oldReader.Close(); err != nil {
		panic(err)
	}
	if err := newReader.Close(); err != nil {
		panic(err)
	}
	fmt.Printf("page100 returned after last old reader exit=%v\n", alloc.IsFree(100))
	fmt.Printf("shared page200 returned while objects 2,3 remain=%v\n", alloc.IsFree(200))

	// Punch every object packed in the shared page in one atomic batch.
	if _, err := s.PunchHoles(context.Background(), []pagemap.Hole{
		{Object: 2, Start: 0, End: 8},
		{Object: 3, Start: 0, End: 8},
	}); err != nil {
		panic(err)
	}
	fmt.Printf("shared page200 returned after all users holed=%v\n", alloc.IsFree(200))

	// Output:
	// new version=2 reclaim page=100 state=blocked blocked=[1]
	// new version hole reads zero=true logical size=16
	// pinned old version keeps byte=1
	// page100 returned while old reader open=false
	// page100 returned after last old reader exit=true
	// shared page200 returned while objects 2,3 remain=false
	// shared page200 returned after all users holed=true
}

func mustSize(r *pagemap.Reader, obj pagemap.ObjectID) uint64 {
	size, ok := r.ObjectSize(obj)
	if !ok {
		panic("object missing")
	}
	return size
}
