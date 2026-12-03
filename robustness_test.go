package badsector_test

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"sync"
	"testing"

	"badsector"
)

// validImagePath creates a small valid image and returns its path and geometry.
func validImagePath(t *testing.T, factory []badsector.Phys) (string, badsector.Geometry) {
	t.Helper()
	g := badsector.Geometry{Tracks: 1, DataPerTrack: 2, SparePerTrack: 1, SectorSize: 16}
	path := filepath.Join(t.TempDir(), "img.bin")
	d, err := badsector.Create(path, g, factory)
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	mustWrite(t, d, 0, patternFor(0, g.SectorSize))
	mustWrite(t, d, 1, patternFor(1, g.SectorSize))
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	return path, g
}

// TestOpenRejectsCorruptImages exercises the defensive parser paths: every
// tampered/truncated image must be reported as ErrInvalidImage rather than
// panicking or returning a usable disk.
func TestOpenRejectsCorruptImages(t *testing.T) {
	path, g := validImagePath(t, nil)
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	metaOffset := int64(128 + g.DataBytes())
	size := int64(len(raw))

	cases := []struct {
		name   string
		mutate func(b []byte) []byte
	}{
		{
			name:   "truncated header",
			mutate: func(b []byte) []byte { return b[:40] },
		},
		{
			name:   "bad magic",
			mutate: func(b []byte) []byte { b[0] = 'X'; return b },
		},
		{
			name: "unsupported version",
			mutate: func(b []byte) []byte {
				b[8], b[9], b[10], b[11] = 0, 0, 0, 99
				return b
			},
		},
		{
			name: "geometry mismatch",
			mutate: func(b []byte) []byte {
				b[12], b[13], b[14], b[15] = 0, 0, 0, 9
				return b
			},
		},
		{
			name: "meta offset mismatch",
			mutate: func(b []byte) []byte {
				for i := 36; i < 44; i++ {
					b[i] = 0
				}
				b[43] = 0xAB
				return b
			},
		},
		{
			name: "bad trailer magic",
			mutate: func(b []byte) []byte {
				copy(b[size-8:size], "XXXXXXXX")
				return b
			},
		},
		{
			name: "metadata length too large",
			mutate: func(b []byte) []byte {
				b[size-12] = 0xff
				b[size-11] = 0xff
				b[size-10] = 0xff
				b[size-9] = 0xff
				return b
			},
		},
		{
			name: "garbled metadata json",
			mutate: func(b []byte) []byte {
				b[metaOffset] = 'X' // first metadata byte is '{'
				return b
			},
		},
		{
			name:   "truncated metadata payload",
			mutate: func(b []byte) []byte { return b[:metaOffset+5] },
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			target := filepath.Join(dir, "corrupt.bin")
			if err := os.WriteFile(target, tc.mutate(append([]byte(nil), raw...)), 0o644); err != nil {
				t.Fatal(err)
			}
			d, err := badsector.Open(target)
			if err == nil {
				_ = d.Close()
				t.Fatalf("Open corrupt image succeeded; want ErrInvalidImage")
			}
			if !errors.Is(err, badsector.ErrInvalidImage) {
				t.Fatalf("Open error = %v, want ErrInvalidImage", err)
			}
		})
	}
}

// TestConcurrentLogicalAccess exercises the mutex under the race detector:
// distinct LBAs are written and read back concurrently; after reopen all
// values must be intact.
func TestConcurrentLogicalAccess(t *testing.T) {
	g := badsector.Geometry{Tracks: 4, DataPerTrack: 8, SparePerTrack: 2, SectorSize: 32}
	d, path := newTestDisk(t, g, nil)

	const goroutines = 16
	var wg sync.WaitGroup
	errCh := make(chan error, goroutines)
	for k := 0; k < goroutines; k++ {
		wg.Add(1)
		go func(k int) {
			defer wg.Done()
			lba := k % g.LBACount()
			data := patternFor(lba+1000, g.SectorSize)
			if err := d.Write(lba, data); err != nil {
				errCh <- err
				return
			}
			got, err := d.Read(lba)
			if err != nil {
				errCh <- err
				return
			}
			if !bytes.Equal(got, data) {
				errCh <- errors.New("concurrent read/write mismatch")
			}
		}(k)
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		if err != nil {
			t.Fatal(err)
		}
	}

	// Each LBA was written by at least one goroutine (k%LBACount with 16
	// goroutines and 32 LBAs covers the first 16 LBAs); verify persistence of
	// the last writer's deterministic pattern for those LBAs.
	if err := d.Close(); err != nil {
		t.Fatal(err)
	}
	d2 := reopenDisk(t, path)
	for k := 0; k < goroutines; k++ {
		lba := k % g.LBACount()
		got, err := d2.Read(lba)
		if err != nil {
			t.Fatalf("reopen read lba %d: %v", lba, err)
		}
		if !bytes.Equal(got, patternFor(lba+1000, g.SectorSize)) {
			t.Fatalf("lba %d persisted value mismatch", lba)
		}
	}
}
