package merklesigner_test

import (
	"os"
	"path/filepath"
	"testing"

	merk "offline-merkle-signer"
)

// File-backed media preserve the state machine across process-style restarts,
// and replacing the record file with an older copy is recovered via skipped
// leaves while the counter stays authoritative.
func TestFileMediaRoundTripAndStaleRecordFile(t *testing.T) {
	dir := t.TempDir()
	counterPath := filepath.Join(dir, "counter.json")
	recordPath := filepath.Join(dir, "records.json")

	leaf, err := merk.NewSampleLeafSigner(testSeed(), testLeafCount)
	if err != nil {
		t.Fatal(err)
	}
	keys := make([][]byte, testLeafCount)
	for i := range keys {
		keys[i], _ = leaf.LeafPublicKey(i)
	}
	tree, err := merk.NewTree(keys)
	if err != nil {
		t.Fatal(err)
	}

	counter, err := merk.NewFileCounter(counterPath)
	if err != nil {
		t.Fatalf("NewFileCounter: %v", err)
	}
	if _, err := merk.NewFileRecordStore(recordPath); err != nil {
		t.Fatalf("NewFileRecordStore: %v", err)
	}

	openSigner := func() *merk.Signer {
		t.Helper()
		c, err := merk.NewFileCounter(counterPath)
		if err != nil {
			t.Fatal(err)
		}
		r, err := merk.NewFileRecordStore(recordPath)
		if err != nil {
			t.Fatal(err)
		}
		s, err := merk.Open(merk.Config{
			Tree: tree, Signer: leaf, Verifier: merk.SampleLeafVerifier{},
			Counter: c, Records: r,
		})
		if err != nil {
			t.Fatalf("Open: %v", err)
		}
		return s
	}

	s := openSigner()
	r0, err := s.Sign("file-0", digestOf("fm0"))
	if err != nil {
		t.Fatalf("first sign: %v", err)
	}
	r1, err := s.Sign("file-1", digestOf("fm1"))
	if err != nil {
		t.Fatalf("second sign: %v", err)
	}

	// Back up the record area after two receipts.
	backup := filepath.Join(dir, "records.backup.json")
	raw, err := os.ReadFile(recordPath)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(backup, raw, 0o600); err != nil {
		t.Fatal(err)
	}

	// Two more seals and one dangling reservation, as in the memory test.
	if _, err := s.Sign("file-2", digestOf("fm2")); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Sign("file-3", digestOf("fm3")); err != nil {
		t.Fatal(err)
	}
	if _, err := counter.Add(1); err != nil {
		t.Fatal(err)
	}

	// "Restore" the older ordinary record area from backup.
	if err := os.WriteFile(recordPath, raw, 0o600); err != nil {
		t.Fatal(err)
	}

	s2 := openSigner()
	assertIntsEqual(t, "skipped from stale file", s2.SkippedLeaves(), []int{2, 3, 4})
	if s2.SealedCount() != 2 {
		t.Fatalf("sealed: got %d, want 2", s2.SealedCount())
	}
	v, err := merk.NewVerifier(tree.Root(), testLeafCount, merk.SampleLeafVerifier{})
	if err != nil {
		t.Fatal(err)
	}
	if err := v.Verify(r0); err != nil {
		t.Fatalf("r0: %v", err)
	}
	if err := v.Verify(r1); err != nil {
		t.Fatalf("r1: %v", err)
	}
	r4, err := s2.Sign("file-4", digestOf("fm4"))
	if err != nil {
		t.Fatalf("sign after stale-file recovery: %v", err)
	}
	if r4.LeafIndex != 5 {
		t.Fatalf("post-recovery leaf: got %d, want 5", r4.LeafIndex)
	}
	if err := v.Verify(r4); err != nil {
		t.Fatalf("r4 verify: %v", err)
	}

	// Restart again: everything persists with no drift.
	s3 := openSigner()
	if s3.SealedCount() != 3 {
		t.Fatalf("final sealed count: got %d", s3.SealedCount())
	}
	if s3.ReservedCount() != 6 {
		t.Fatalf("final counter: got %d, want 6", s3.ReservedCount())
	}
	assertIntsEqual(t, "final skipped", s3.SkippedLeaves(), []int{2, 3, 4})
	// Leaves 0,1,5 were signed exactly once; leaves 2,3 also have exactly
	// one recorded callback use even though their receipts were lost with the
	// newer record area (the key must never be reused), and leaf 4 was only
	// ever reserved so its callback count stays zero.
	for _, idx := range []int{0, 1, 2, 3, 5} {
		if leaf.CallCount(idx) != 1 {
			t.Fatalf("leaf %d call count: got %d, want 1", idx, leaf.CallCount(idx))
		}
	}
	if leaf.CallCount(4) != 0 {
		t.Fatalf("dangling reservation leaf 4 call count: got %d, want 0", leaf.CallCount(4))
	}
}

// A missing counter/record pair initializes cleanly as an empty signer.
func TestFileMediaFreshInitialization(t *testing.T) {
	dir := t.TempDir()
	c, err := merk.NewFileCounter(filepath.Join(dir, "c.json"))
	if err != nil {
		t.Fatal(err)
	}
	r, err := merk.NewFileRecordStore(filepath.Join(dir, "r.json"))
	if err != nil {
		t.Fatal(err)
	}
	leaf, _ := merk.NewSampleLeafSigner(testSeed(), testLeafCount)
	keys := make([][]byte, testLeafCount)
	for i := range keys {
		keys[i], _ = leaf.LeafPublicKey(i)
	}
	tree, _ := merk.NewTree(keys)
	s, err := merk.Open(merk.Config{
		Tree: tree, Signer: leaf, Verifier: merk.SampleLeafVerifier{},
		Counter: c, Records: r,
	})
	if err != nil {
		t.Fatalf("fresh Open: %v", err)
	}
	if s.ReservedCount() != 0 || s.SealedCount() != 0 || len(s.SkippedLeaves()) != 0 {
		t.Fatal("fresh media must initialize to empty state")
	}
}
