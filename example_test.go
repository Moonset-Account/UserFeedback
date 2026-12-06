package cabinet_test

import (
	"fmt"

	"cabinet"
)

// Example demonstrates the complete local workflow: create a cabinet with a
// key set and an in-memory store, seal one synthetic recording as a version,
// read one plaintext byte range, and inspect the recorded physical reads.
//
// All key material and data here are synthetic constants used only inside the
// test process; the library never contacts any external service.
func Example() {
	keys, err := cabinet.NewKeySet(
		[]byte("0123456789abcdef0123456789abcdef"), // 32-byte directory HMAC key
		[]byte("abcdef0123456789abcdef0123456789"), // 32-byte root data key
	)
	if err != nil {
		panic(err)
	}

	store := cabinet.NewMemoryStore()
	log := cabinet.NewReadLog()

	c, err := cabinet.Create("demo-archive", keys, store,
		cabinet.WithSegmentSize(16),
		cabinet.WithReadTracker(log),
	)
	if err != nil {
		panic(err)
	}

	recording := []byte("the quick brown fox jumps over the lazy dog")
	info, err := c.SealVersion(recording)
	if err != nil {
		panic(err)
	}

	// The reader supplies only a plaintext byte range. [10,20) crosses the
	// boundary between segment 0 ([0,16)) and segment 1 ([16,32)).
	got, err := c.ReadRange(10, 20)
	if err != nil {
		panic(err)
	}

	segEvents := log.SegmentEvents()
	var segBytes int64
	for _, e := range segEvents {
		segBytes += e.Size
	}

	fmt.Printf("range=%q\n", got)
	fmt.Printf("sealed-version=%d segment-count=%d total=%d\n",
		info.Version, info.SegmentCount, info.TotalLength)
	fmt.Printf("segment-read-events=%d segment-frame-bytes=%d\n",
		len(segEvents), segBytes)

	// Output:
	// range="brown fox "
	// sealed-version=2 segment-count=3 total=43
	// segment-read-events=2 segment-frame-bytes=88
}
