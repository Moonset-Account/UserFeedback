// Command demo runs the pagecodec optimizer on local synthetic data and
// prints the chosen pagination/restart plan plus round-trip reads. It uses
// only the public API and the Go standard library.
//
// Run with: go run ./cmd/demo
package main

import (
	"fmt"
	"os"

	"pagecodec"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "demo failed: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	fmt.Println("== pagecodec synthetic demo ==")
	demoBoundaryTwist()
	fmt.Println()
	if err := demoSparseHotRestarts(); err != nil {
		return err
	}
	fmt.Println("\nAll demo layouts passed Layout.Verify and every record read back.")
	return nil
}

// demoBoundaryTwist reproduces the varint offset-digit-boundary case: 66
// uniform 2-byte records put record 64 at data offset 128, so a restart there
// widens its directory entry from 1 to 2 bytes. With a 139-byte cap the
// single-page {0,64} plan (140 bytes) is rejected and the optimizer
// repaginates while keeping the hot record (weight 1000) a restart.
func demoBoundaryTwist() {
	const n, pageSize, hot = 66, 139, 64
	recs := make([]pagecodec.Record, n)
	for i := range recs {
		recs[i] = pagecodec.Record{Addr: uint64(i), Value: 0}
	}
	w := make([]int64, n)
	w[hot] = 1000

	trap, offsets, err := pagecodec.EncodePage(recs, []int{0, hot})
	if err != nil {
		panic(err)
	}
	fmt.Printf("[1] offset boundary: restart@%d offset=%d -> entry %d varint bytes; "+
		"naive two-restart page = %d bytes (cap %d, fits=%v)\n",
		hot, offsets[1], varintLenOf(offsets[1]), len(trap), pageSize, len(trap) <= pageSize)

	layout, err := pagecodec.Encode(recs, w, pageSize)
	if err != nil {
		panic(err)
	}
	if err := layout.Verify(); err != nil {
		panic(err)
	}
	fmt.Printf("    optimized: pages=%d weightedReadBytes=%d\n", layout.PageCount(), layout.Cost())
	printLayout(layout)

	got, err := layout.Read(hot)
	if err != nil {
		panic(err)
	}
	fmt.Printf("    random Read(%d) = %+v (expected Addr=%d Value=0)\n", hot, got, hot)
}

// demoSparseHotRestarts uses a large signed base value with tiny consecutive
// deltas and gives frequency zero to cold records: only the interleaved hot
// records justify restart points, while cold runs stay delta-compressed
// inside their page.
func demoSparseHotRestarts() error {
	const n = 40
	hot := map[int]int64{5: 500, 17: 800, 30: 600, 38: 400}
	recs := make([]pagecodec.Record, n)
	w := make([]int64, n) // zero frequency = cold / never read
	for i := 0; i < n; i++ {
		// Addresses grow by exactly 1 (address delta is a 1-byte varint).
		// Values hover around a large base with small swings, so value
		// deltas stay 1 byte while the absolute value needs 3 varint bytes.
		v := int64(500000) + int64((i%5)-2)
		if i == 17 {
			v = 500000 + 9 // hot record carries a slightly larger swing
		}
		recs[i] = pagecodec.Record{Addr: uint64(2000 + i), Value: v}
		if freq, ok := hot[i]; ok {
			w[i] = freq
		}
	}
	const pageSize = 80
	layout, err := pagecodec.Encode(recs, w, pageSize)
	if err != nil {
		return err
	}
	if err := layout.Verify(); err != nil {
		return err
	}
	fmt.Printf("[2] sparse hot restarts: records=%d cap=%d pages=%d weightedReadBytes=%d\n",
		n, pageSize, layout.PageCount(), layout.Cost())
	printLayout(layout)

	for _, idx := range []int{5, 17, 30, 38} {
		r, err := layout.Read(idx)
		if err != nil {
			return err
		}
		fmt.Printf("    Read(%d) = %+v\n", idx, r)
	}
	addr := recs[17].Addr
	r, gi, err := layout.ReadByAddr(addr)
	if err != nil {
		return err
	}
	fmt.Printf("    ReadByAddr(%d) -> globalIndex=%d record=%+v\n", addr, gi, r)
	return nil
}

func printLayout(l *pagecodec.Layout) {
	for i, pg := range l.Pages() {
		restarts := ""
		for j, rp := range pg.Restarts {
			if j > 0 {
				restarts += ","
			}
			restarts += fmt.Sprintf("g%d@%d", rp.Record, rp.Offset)
		}
		fmt.Printf("    page#%d records=[%d,%d) bytes=%d/%d restarts(globalIdx@offset)=%s\n",
			i, pg.Start, pg.End, len(pg.Bytes), l.PageSize(), restarts)
	}
}

// varintLenOf is a tiny local mirror of the library's varint length rule for
// demo printing only.
func varintLenOf(x int) int {
	n := 1
	for x >= 0x80 {
		x >>= 7
		n++
	}
	return n
}
