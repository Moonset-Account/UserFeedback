package badsector_test

import (
	"fmt"
	"os"
	"path/filepath"

	"badsector"
)

// ExampleDisk walks through creating a disk with a factory defect, writing a
// sector, injecting a runtime fault with salvaged data and locating the
// remapped sector in both directions.
func ExampleDisk() {
	dir, err := os.MkdirTemp("", "badsector-example")
	if err != nil {
		panic(err)
	}
	defer os.RemoveAll(dir)

	g := badsector.Geometry{Tracks: 1, DataPerTrack: 2, SparePerTrack: 2, SectorSize: 8}
	// Data slot 1 is factory-bad; LBA1 is filled from the first spare slot 2;
	// spare slot 3 stays free for a runtime remap.
	d, err := badsector.Create(filepath.Join(dir, "disk.img"), g, []badsector.Phys{{Track: 0, Slot: 1}})
	if err != nil {
		panic(err)
	}

	if err := d.Write(0, []byte("HELLO-01")); err != nil {
		panic(err)
	}
	if err := d.Write(1, []byte("WORLD-02")); err != nil {
		panic(err)
	}

	// Runtime failure of the data slot backing LBA0 (slot 0). The upper
	// layer supplies salvaged bytes (here the sector content read before the
	// notification).
	salvaged, err := d.Read(0)
	if err != nil {
		panic(err)
	}
	res, err := d.InjectFault(badsector.Phys{Track: 0, Slot: 0}, salvaged)
	if err != nil {
		panic(err)
	}
	fmt.Printf("affected LBA=%d remapped=%s recovered=%v\n", res.AffectedLBA, *res.RemappedTo, res.Recovered)

	got, err := d.Read(0)
	if err != nil {
		panic(err)
	}
	fmt.Printf("LBA0=%s\n", string(got))

	// Bidirectional location.
	backing, ok := d.LocateLBA(0)
	fmt.Printf("LBA0 -> %s readable=%v\n", backing, ok)
	lba, ok := d.LocatePhysical(*res.RemappedTo)
	fmt.Printf("%s -> LBA%d mapped=%v\n", *res.RemappedTo, lba, ok)

	if err := d.Close(); err != nil {
		panic(err)
	}

	// Reopen: mapping and data persist.
	d2, err := badsector.Open(filepath.Join(dir, "disk.img"))
	if err != nil {
		panic(err)
	}
	defer d2.Close()
	got2, err := d2.Read(0)
	if err != nil {
		panic(err)
	}
	fmt.Printf("after reopen LBA0=%s\n", string(got2))
	// Output:
	// affected LBA=0 remapped=0:3 recovered=true
	// LBA0=HELLO-01
	// LBA0 -> 0:3 readable=true
	// 0:3 -> LBA0 mapped=true
	// after reopen LBA0=HELLO-01
}
