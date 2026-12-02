package merklesigner_test

import (
	"errors"
	"testing"

	merk "offline-merkle-signer"
)

// A single-leaf tree has an empty authentication path and still verifies.
func TestSingleLeafTree(t *testing.T) {
	leaf, err := merk.NewSampleLeafSigner(testSeed(), 1)
	if err != nil {
		t.Fatal(err)
	}
	key, err := leaf.LeafPublicKey(0)
	if err != nil {
		t.Fatal(err)
	}
	tree, err := merk.NewTree([][]byte{key})
	if err != nil {
		t.Fatalf("NewTree single leaf: %v", err)
	}
	if len(tree.Root()) != merk.DigestSize {
		t.Fatal("root digest length wrong")
	}
	path, err := tree.AuthPath(0)
	if err != nil {
		t.Fatalf("AuthPath: %v", err)
	}
	if len(path) != 0 {
		t.Fatalf("single leaf path must be empty, got %d", len(path))
	}
	counter := merk.NewMemCounter()
	records := merk.NewMemRecords()
	s, err := merk.Open(merk.Config{
		Tree: tree, Signer: leaf, Verifier: merk.SampleLeafVerifier{},
		Counter: counter, Records: records,
	})
	if err != nil {
		t.Fatalf("Open: %v", err)
	}
	r, err := s.Sign("only", digestOf("solo"))
	if err != nil {
		t.Fatalf("Sign: %v", err)
	}
	v, err := merk.NewVerifier(tree.Root(), 1, merk.SampleLeafVerifier{})
	if err != nil {
		t.Fatal(err)
	}
	if err := v.Verify(r); err != nil {
		t.Fatalf("verify single-leaf receipt: %v", err)
	}
	if _, err := s.Sign("more", digestOf("x")); !errors.Is(err, merk.ErrTreeExhausted) {
		t.Fatalf("exhaustion: got %v", err)
	}
}

// Tree construction rejects invalid shapes and key lengths.
func TestTreeConstructionValidation(t *testing.T) {
	good := make([]byte, merk.DigestSize)
	if _, err := merk.NewTree(nil); err == nil {
		t.Fatal("empty tree must fail")
	}
	if _, err := merk.NewTree([][]byte{good, good, good}); err == nil {
		t.Fatal("non-power-of-two leaf count must fail")
	}
	badKey := make([][]byte, 4)
	for i := range badKey {
		badKey[i] = make([]byte, merk.DigestSize)
	}
	badKey[2] = make([]byte, 31)
	if _, err := merk.NewTree(badKey); err == nil {
		t.Fatal("wrong key length must fail")
	}

	leaf, _ := merk.NewSampleLeafSigner(testSeed(), 4)
	keys := make([][]byte, 4)
	for i := range keys {
		keys[i], _ = leaf.LeafPublicKey(i)
	}
	tree, err := merk.NewTree(keys)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tree.AuthPath(-1); err == nil {
		t.Fatal("negative index must fail")
	}
	if _, err := tree.AuthPath(4); err == nil {
		t.Fatal("out-of-range index must fail")
	}
	if _, err := tree.LeafDigest(4); err == nil {
		t.Fatal("LeafDigest out of range must fail")
	}
	if _, err := tree.LeafPublicKey(-1); err == nil {
		t.Fatal("LeafPublicKey out of range must fail")
	}
}

// Repeated interleaved crash windows produce a complete, sorted skipped list,
// and every later leaf still gets exactly one callback invocation.
func TestMultipleInterleavedCrashes(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)

	// Seal leaf 0.
	if _, err := s.Sign("q0", digestOf("q0")); err != nil {
		t.Fatal(err)
	}
	// Crash window: leaf 1 reserved, never sealed.
	if _, err := h.counter.Add(1); err != nil {
		t.Fatal(err)
	}
	s = h.open(t)
	assertIntsEqual(t, "after crash 1", s.SkippedLeaves(), []int{1})

	// Seal leaf 2, then lose leaf 3 as well.
	if _, err := s.Sign("q2", digestOf("q2")); err != nil {
		t.Fatal(err)
	}
	if _, err := h.counter.Add(1); err != nil {
		t.Fatal(err)
	}
	s = h.open(t)
	assertIntsEqual(t, "after crash 2", s.SkippedLeaves(), []int{1, 3})

	// Two consecutive dangling reservations.
	if _, err := h.counter.Add(1); err != nil {
		t.Fatal(err)
	}
	if _, err := h.counter.Add(1); err != nil {
		t.Fatal(err)
	}
	s = h.open(t)
	assertIntsEqual(t, "after crash 3", s.SkippedLeaves(), []int{1, 3, 4, 5})
	if s.ReservedCount() != 6 {
		t.Fatalf("reserved: got %d, want 6", s.ReservedCount())
	}

	// Service resumes at leaf 6 and verifies.
	r, err := s.Sign("q6", digestOf("q6"))
	if err != nil {
		t.Fatalf("resume: %v", err)
	}
	if r.LeafIndex != 6 {
		t.Fatalf("resumed leaf: got %d, want 6", r.LeafIndex)
	}
	if err := h.rootVerifier(t).Verify(r); err != nil {
		t.Fatalf("verify: %v", err)
	}
	for _, idx := range []int{0, 2, 6} {
		if h.leaf.CallCount(idx) != 1 {
			t.Fatalf("sealed leaf %d call count: got %d", idx, h.leaf.CallCount(idx))
		}
	}
	for _, idx := range []int{1, 3, 4, 5} {
		if h.leaf.CallCount(idx) != 0 {
			t.Fatalf("skipped leaf %d call count: got %d", idx, h.leaf.CallCount(idx))
		}
	}
}

// The sample signer itself enforces the at-most-once rule.
func TestSampleSignerRejectsLeafReuse(t *testing.T) {
	leaf, err := merk.NewSampleLeafSigner(testSeed(), 2)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := leaf.SignLeaf(0, digestOf("a")); err != nil {
		t.Fatal(err)
	}
	if _, err := leaf.SignLeaf(0, digestOf("b")); !errors.Is(err, merk.ErrLeafAlreadyUsed) {
		t.Fatalf("leaf reuse: got %v", err)
	}
	// A different leaf remains usable.
	if _, err := leaf.SignLeaf(1, digestOf("c")); err != nil {
		t.Fatalf("fresh leaf: %v", err)
	}
	usage := leaf.Usage()
	assertIntsEqual(t, "usage", usage, []int{0, 1})
}
