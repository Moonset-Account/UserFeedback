package cabinet

import (
	"bytes"
	crand "crypto/rand"
	"errors"
	"fmt"
	mathrand "math/rand"
	"testing"
)

// ---- shared synthetic-test helpers ----

func mustKeySet(t *testing.T) *KeySet {
	t.Helper()
	keys, err := GenerateKeySet(crand.Reader)
	if err != nil {
		t.Fatalf("GenerateKeySet: %v", err)
	}
	return keys
}

// deterministicContent builds reproducible synthetic recording bytes. It uses
// a xorshift PRNG mixed with the position so that adjacent bytes are not
// trivially patterned while the content is fully deterministic.
func deterministicContent(n int, seed byte) []byte {
	b := make([]byte, n)
	state := uint32(0x9e3779b1) ^ (uint32(seed) << 24) | 0x1234567
	for i := range b {
		state ^= state << 13
		state ^= state >> 17
		state ^= state << 5
		if state == 0 {
			state = 1
		}
		b[i] = byte(state>>24) ^ byte(i&0xff) ^ seed
	}
	return b
}

// newTestCabinet creates a cabinet on a fresh MemoryStore with a ReadLog.
// The returned cabinet has already written its verifiable empty v1 directory.
func newTestCabinet(t *testing.T, id ArchiveID, keys *KeySet, segmentSize int64) (*Cabinet, *MemoryStore, *ReadLog) {
	t.Helper()
	store := NewMemoryStore()
	log := NewReadLog()
	c, err := Create(id, keys, store,
		WithSegmentSize(segmentSize),
		WithReadTracker(log),
	)
	if err != nil {
		t.Fatalf("Create(%q, seg=%d): %v", id, segmentSize, err)
	}
	return c, store, log
}

func mustSeal(t *testing.T, c *Cabinet, content []byte) VersionInfo {
	t.Helper()
	info, err := c.SealVersion(content)
	if err != nil {
		t.Fatalf("SealVersion(%d bytes): %v", len(content), err)
	}
	return info
}

func int64Slice(a, b int64) []int64 {
	out := make([]int64, 0, b-a)
	for i := a; i < b; i++ {
		out = append(out, i)
	}
	return out
}

// expectedSegmentSeqs returns the sequence numbers of segments overlapping
// [start,end) according to a committed layout. It is an independent
// re-implementation of the coverage math used by the read path.
func expectedSegmentSeqs(segments []SegmentLayout, start, end int64) []uint64 {
	var seqs []uint64
	var pos int64
	for _, s := range segments {
		segEnd := pos + s.PlainLen
		if start < segEnd && end > pos {
			seqs = append(seqs, s.Seq)
		}
		pos = segEnd
	}
	return seqs
}

func sameUint64Set(a, b []uint64) bool {
	if len(a) != len(b) {
		return false
	}
	m := make(map[uint64]int, len(a))
	for _, v := range a {
		m[v]++
	}
	for _, v := range b {
		m[v]--
		if m[v] < 0 {
			return false
		}
	}
	return true
}

// ---- empty archive: the directory exists and is verifiable ----

func TestEmptyArchiveHasVerifiableDirectory(t *testing.T) {
	keys := mustKeySet(t)
	c, store, log := newTestCabinet(t, "empty-archive", keys, 16)

	info, err := c.LatestInfo()
	if err != nil {
		t.Fatalf("LatestInfo: %v", err)
	}
	if info.Version != 1 {
		t.Errorf("empty archive version = %d, want 1", info.Version)
	}
	if info.TotalLength != 0 || info.SegmentCount != 0 {
		t.Errorf("empty directory commit = total %d segments %d, want 0/0",
			info.TotalLength, info.SegmentCount)
	}
	if info.DirectoryOff <= 0 || info.DirectoryLen <= 0 {
		t.Fatalf("directory location not committed: off=%d len=%d",
			info.DirectoryOff, info.DirectoryLen)
	}

	// Independently locate and verify the directory record from raw bytes.
	size, err := store.Size()
	if err != nil {
		t.Fatal(err)
	}
	trailerBytes := make([]byte, trailerSize)
	if _, err := store.ReadAt(trailerBytes, size-trailerSize); err != nil {
		t.Fatalf("raw trailer read: %v", err)
	}
	tr, err := decodeTrailer(trailerBytes)
	if err != nil {
		t.Fatalf("decode trailer: %v", err)
	}
	record := make([]byte, tr.DirLength)
	if _, err := store.ReadAt(record, tr.DirOffset); err != nil {
		t.Fatalf("raw directory read: %v", err)
	}
	dir, err := parseDirectoryRecord(record, keys.ManifestKey)
	if err != nil {
		t.Fatalf("directory HMAC verification failed for empty archive: %v", err)
	}
	dir.DirOffset = tr.DirOffset
	dir.DirLength = tr.DirLength
	if dir.TotalLength != 0 || len(dir.Segments) != 0 {
		t.Fatalf("parsed empty directory = total %d segs %d", dir.TotalLength, len(dir.Segments))
	}
	if err := dir.validateLayout(size, "empty-archive"); err != nil {
		t.Fatalf("empty directory layout invalid: %v", err)
	}

	// Empty range on an empty archive succeeds with an empty result.
	got, err := c.ReadRange(0, 0)
	if err != nil {
		t.Fatalf("ReadRange(0,0) on empty archive: %v", err)
	}
	if len(got) != 0 {
		t.Fatalf("empty read returned %d bytes", len(got))
	}
	if got == nil {
		t.Errorf("empty read returned nil slice; callers expect a non-nil empty result")
	}

	// Any non-empty range is out of bounds.
	if _, err := c.ReadRange(0, 1); !errors.Is(err, ErrRangeOutOfBounds) {
		t.Errorf("ReadRange(0,1) err = %v, want ErrRangeOutOfBounds", err)
	}
	if _, err := c.ReadRange(-1, 0); !errors.Is(err, ErrRangeOutOfBounds) {
		t.Errorf("ReadRange(-1,0) err = %v, want ErrRangeOutOfBounds", err)
	}
	if _, err := c.ReadRange(1, 0); !errors.Is(err, ErrRangeOutOfBounds) {
		t.Errorf("ReadRange(1,0) err = %v, want ErrRangeOutOfBounds", err)
	}

	// The read path verified trailer then directory before returning.
	events := log.Events()
	if len(events) < 2 || events[0].Kind != ReadKindTrailer || events[1].Kind != ReadKindDirectory {
		kinds := make([]ReadKind, 0, len(events))
		for _, e := range events {
			kinds = append(kinds, e.Kind)
		}
		t.Fatalf("expected trailer then directory events, got %v", kinds)
	}
}

// ---- single segment normal round trip ----

func TestSingleSegmentRoundTrip(t *testing.T) {
	keys := mustKeySet(t)
	c, _, _ := newTestCabinet(t, "single", keys, 1<<20)
	content := deterministicContent(12345, 42)
	info := mustSeal(t, c, content)
	if info.SegmentCount != 1 {
		t.Fatalf("segment count = %d, want 1", info.SegmentCount)
	}
	if info.TotalLength != int64(len(content)) {
		t.Fatalf("total = %d, want %d", info.TotalLength, len(content))
	}

	full, err := c.ReadRange(0, int64(len(content)))
	if err != nil {
		t.Fatalf("full read: %v", err)
	}
	if !bytes.Equal(full, content) {
		t.Fatal("full read mismatch")
	}
	for _, r := range [][2]int64{
		{0, 1}, {0, 100}, {100, 200}, {12344, 12345}, {5000, 5001},
	} {
		got, err := c.ReadRange(r[0], r[1])
		if err != nil {
			t.Fatalf("ReadRange(%d,%d): %v", r[0], r[1], err)
		}
		want := content[int(r[0]):int(r[1])]
		if !bytes.Equal(got, want) {
			t.Fatalf("ReadRange(%d,%d) mismatch", r[0], r[1])
		}
	}
}

// ---- boundary matrix: lengths around segment size and cut points ----

func TestRangeBoundariesAcrossSegmentSizes(t *testing.T) {
	const seg int64 = 7
	lengths := []int{0, 1, 2, 6, 7, 8, 13, 14, 15, 16, 100, 257}
	for _, n := range lengths {
		n := n
		t.Run(fmt.Sprintf("plainlen-%d", n), func(t *testing.T) {
			keys := mustKeySet(t)
			id := ArchiveID(fmt.Sprintf("boundary-%d", n))
			c, _, _ := newTestCabinet(t, id, keys, seg)
			content := deterministicContent(n, byte(n&0xff))
			info := mustSeal(t, c, content)
			if want := minInt64(seg, int64(n)); info.SegmentSize != want {
				t.Fatalf("info.SegmentSize = %d, want largest segment %d", info.SegmentSize, want)
			}

			check := func(start, end int64) {
				t.Helper()
				got, err := c.ReadRange(start, end)
				if err != nil {
					t.Fatalf("ReadRange [%d,%d): %v", start, end, err)
				}
				want := content[int(start):int(end)]
				if !bytes.Equal(got, want) {
					t.Fatalf("ReadRange [%d,%d) mismatch: got %d bytes want %d",
						start, end, len(got), len(want))
				}
				if int64(len(got)) != end-start {
					t.Fatalf("ReadRange [%d,%d) returned %d bytes", start, end, len(got))
				}
			}

			check(0, 0)
			check(0, int64(n))
			if n > 0 {
				check(0, 1)
				check(int64(n)-1, int64(n))
			}
			// Every segment-aligned cut and its immediate neighbours.
			for k := int64(0); k <= int64(n); k += seg {
				check(k, minInt64(k+seg, int64(n)))
				if k > 0 {
					check(k-1, minInt64(k+1, int64(n)))
					check(k, minInt64(k+1, int64(n)))
				}
			}
			// Deterministic pseudo-random interleaved ranges.
			rng := mathrand.New(mathrand.NewSource(int64(n)*1009 + 1))
			for i := 0; i < 300; i++ {
				a := rng.Int63n(int64(n) + 1)
				b := rng.Int63n(int64(n) + 1)
				if a > b {
					a, b = b, a
				}
				check(a, b)
			}
			// Coverage math must agree with the committed layout for a few
			// representative cuts.
			probeRanges := [][2]int64{
				{0, int64(n)},
				{0, minInt64(seg, int64(n))},
				{int64(n) / 2, int64(n)},
			}
			for _, r := range probeRanges {
				wantSeqs := expectedSegmentSeqs(info.Segments, r[0], r[1])
				if r[1] > r[0] && len(wantSeqs) == 0 {
					t.Fatalf("range [%d,%d) matched no segments", r[0], r[1])
				}
			}
		})
	}
}

func minInt64(a, b int64) int64 {
	if a < b {
		return a
	}
	return b
}
