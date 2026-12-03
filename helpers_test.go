package badsector_test

import (
	"bytes"
	"testing"

	"badsector"
)

// newTestDisk creates a disk in a fresh temp directory and registers cleanup.
func newTestDisk(t *testing.T, g badsector.Geometry, factory []badsector.Phys) (*badsector.Disk, string) {
	t.Helper()
	dir := t.TempDir()
	path := dir + "/disk.img"
	d, err := badsector.Create(path, g, factory)
	if err != nil {
		t.Fatalf("Create(%+v, %v): %v", g, factory, err)
	}
	t.Cleanup(func() { _ = d.Close() })
	return d, path
}

// reopenDisk opens path and registers close cleanup.
func reopenDisk(t *testing.T, path string) *badsector.Disk {
	t.Helper()
	d, err := badsector.Open(path)
	if err != nil {
		t.Fatalf("Open(%s): %v", path, err)
	}
	t.Cleanup(func() { _ = d.Close() })
	return d
}

func p(track, slot int) badsector.Phys { return badsector.Phys{Track: track, Slot: slot} }

// patternFor builds a deterministic sector of size bytes derived from lba.
func patternFor(lba, size int) []byte {
	b := make([]byte, size)
	for i := range b {
		b[i] = byte((lba*37 + i*13 + 0x21) & 0xff)
	}
	return b
}

func mustWrite(t *testing.T, d *badsector.Disk, lba int, data []byte) {
	t.Helper()
	if err := d.Write(lba, data); err != nil {
		t.Fatalf("Write(lba=%d, %d bytes): %v", lba, len(data), err)
	}
}

func mustRead(t *testing.T, d *badsector.Disk, lba int) []byte {
	t.Helper()
	b, err := d.Read(lba)
	if err != nil {
		t.Fatalf("Read(lba=%d): %v", lba, err)
	}
	return b
}

func mustInject(t *testing.T, d *badsector.Disk, phys badsector.Phys, recovered []byte) *badsector.FaultResult {
	t.Helper()
	res, err := d.InjectFault(phys, recovered)
	if err != nil {
		t.Fatalf("InjectFault(%s): %v", phys, err)
	}
	return res
}

func assertBytes(t *testing.T, got, want []byte, what string) {
	t.Helper()
	if !bytes.Equal(got, want) {
		t.Fatalf("%s mismatch:\n got=%v\nwant=%v (len got=%d want=%d)", what, got, want, len(got), len(want))
	}
}

func assertPhys(t *testing.T, got *badsector.Phys, want badsector.Phys, what string) {
	t.Helper()
	if got == nil {
		t.Fatalf("%s: expected %s, got nil", what, want)
	}
	if *got != want {
		t.Fatalf("%s: got %s want %s", what, *got, want)
	}
}

func assertPhysSlice(t *testing.T, got, want []badsector.Phys, what string) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("%s: got %v want %v", what, got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("%s at %d: got %s want %s (full got=%v want=%v)", what, i, got[i], want[i], got, want)
		}
	}
}
