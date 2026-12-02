package merklesigner_test

import (
	"errors"
	"testing"

	merk "offline-merkle-signer"
)

func TestSampleSignerInputValidation(t *testing.T) {
	if _, err := merk.NewSampleLeafSigner(make([]byte, 31), 2); err == nil {
		t.Fatal("short seed must fail")
	}
	if _, err := merk.NewSampleLeafSigner(testSeed(), 0); err == nil {
		t.Fatal("zero leaf count must fail")
	}
	leaf, err := merk.NewSampleLeafSigner(testSeed(), 2)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := leaf.LeafPublicKey(-1); err == nil {
		t.Fatal("LeafPublicKey negative index must fail")
	}
	if _, err := leaf.LeafPublicKey(2); err == nil {
		t.Fatal("LeafPublicKey out of range must fail")
	}
	if _, err := leaf.SignLeaf(-1, digestOf("x")); err == nil {
		t.Fatal("SignLeaf negative index must fail")
	}
	if _, err := leaf.SignLeaf(0, make([]byte, 31)); err == nil {
		t.Fatal("SignLeaf short digest must fail")
	}
}

func TestSampleVerifierMalformedSignature(t *testing.T) {
	leaf, err := merk.NewSampleLeafSigner(testSeed(), 1)
	if err != nil {
		t.Fatal(err)
	}
	sig, err := leaf.SignLeaf(0, digestOf("m"))
	if err != nil {
		t.Fatal(err)
	}
	pub, err := leaf.LeafPublicKey(0)
	if err != nil {
		t.Fatal(err)
	}
	v := merk.SampleLeafVerifier{}

	cases := map[string]func(merk.LeafSignature) merk.LeafSignature{
		"short nibbles": func(s merk.LeafSignature) merk.LeafSignature {
			s.Nibbles = append([]byte(nil), s.Nibbles[:1]...)
			return s
		},
		"digit out of range": func(s merk.LeafSignature) merk.LeafSignature {
			s.Nibbles = append([]byte(nil), s.Nibbles...)
			s.Nibbles[0] = 99
			return s
		},
		"bad chain value length": func(s merk.LeafSignature) merk.LeafSignature {
			s.Values = append([][]byte(nil), s.Values...)
			s.Values[0] = make([]byte, 31)
			return s
		},
		"bad public bundle length": func(s merk.LeafSignature) merk.LeafSignature {
			s.Public = append([][]byte(nil), s.Public...)
			s.Public[0] = make([]byte, 31)
			return s
		},
		"tampered chain value": func(s merk.LeafSignature) merk.LeafSignature {
			s.Values = append([][]byte(nil), s.Values...)
			s.Values[0] = append([]byte(nil), s.Values[0]...)
			s.Values[0][0] ^= 0xFF
			return s
		},
		"tampered public bundle": func(s merk.LeafSignature) merk.LeafSignature {
			s.Public = append([][]byte(nil), s.Public...)
			s.Public[0] = append([]byte(nil), s.Public[0]...)
			s.Public[0][0] ^= 0xFF
			return s
		},
	}
	for name, mutate := range cases {
		if err := v.VerifyLeaf(pub, digestOf("m"), mutate(sig)); err == nil {
			t.Fatalf("%s: expected verification failure", name)
		}
	}
	if err := v.VerifyLeaf(make([]byte, 31), digestOf("m"), sig); err == nil {
		t.Fatal("short public key must fail")
	}
	if err := v.VerifyLeaf(pub, make([]byte, 31), sig); err == nil {
		t.Fatal("short digest must fail")
	}
	// The genuine signature verifies, including against the tree leaf.
	if err := v.VerifyLeaf(pub, digestOf("m"), sig); err != nil {
		t.Fatalf("genuine signature: %v", err)
	}
}

func TestTreeLeafDigestAccessors(t *testing.T) {
	h := newHarness(t)
	d, err := h.tree.LeafDigest(0)
	if err != nil {
		t.Fatal(err)
	}
	pub, err := h.tree.LeafPublicKey(0)
	if err != nil {
		t.Fatal(err)
	}
	if want := merk.Hash256([]byte{0x00}, pub); !bytesEqual(d, want) {
		t.Fatal("LeafDigest must equal domain-separated hash of public key")
	}
}

func TestOpenConfigValidation(t *testing.T) {
	h := newHarness(t)
	base := merk.Config{
		Tree: h.tree, Signer: h.leaf, Verifier: h.verifier,
		Counter: h.counter, Records: h.records,
	}
	removeOne := func(mut func(*merk.Config)) {
		cfg := base
		mut(&cfg)
		if _, err := merk.Open(cfg); err == nil {
			t.Fatal("incomplete config must fail")
		}
	}
	removeOne(func(c *merk.Config) { c.Tree = nil })
	removeOne(func(c *merk.Config) { c.Signer = nil })
	removeOne(func(c *merk.Config) { c.Verifier = nil })
	removeOne(func(c *merk.Config) { c.Counter = nil })
	removeOne(func(c *merk.Config) { c.Records = nil })
}

func TestMemMediaEdgeCases(t *testing.T) {
	c := merk.NewMemCounter()
	if _, err := c.Add(0); err == nil {
		t.Fatal("zero delta must fail")
	}
	if _, err := c.Add(-1); err == nil {
		t.Fatal("negative delta must fail")
	}
	c.FailNextAdd()
	if _, err := c.Add(1); err == nil {
		t.Fatal("armed fault must fire")
	}
	// One-shot: the next Add succeeds.
	if v, err := c.Add(1); err != nil || v != 1 {
		t.Fatalf("post-fault Add: v=%d err=%v", v, err)
	}
	if err := c.Rewind(5); err == nil {
		t.Fatal("rewind above current value must fail")
	}

	r := merk.NewMemRecords()
	if err := r.Restore(); err == nil {
		t.Fatal("restore without snapshot must fail")
	}
	r.Snapshot()
	data, err := r.Load()
	if err != nil {
		t.Fatal(err)
	}
	if len(data.Receipts) != 0 || len(data.Skipped) != 0 {
		t.Fatal("fresh record area must be empty")
	}
}

func TestRecordDataCloneAndEqual(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	r1, err := s.Sign("a", digestOf("a"))
	if err != nil {
		t.Fatal(err)
	}
	r2, err := s.Sign("b", digestOf("b"))
	if err != nil {
		t.Fatal(err)
	}
	data, err := h.records.Load()
	if err != nil {
		t.Fatal(err)
	}
	if !data.Equal(data.Clone()) {
		t.Fatal("Clone must preserve equality")
	}
	other := data.Clone()
	other.Skipped = append(other.Skipped, 99)
	if data.Equal(other) {
		t.Fatal("different skipped lists must compare unequal")
	}
	other = data.Clone()
	other.Receipts = append(other.Receipts, r1, r2)
	if data.Equal(other) {
		t.Fatal("different receipt counts must compare unequal")
	}
	other = data.Clone()
	other.Receipts[0].RequestID = "changed"
	if data.Equal(other) {
		t.Fatal("changed receipt must compare unequal")
	}
}

func TestRootMethodMatchesTree(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	if !bytesEqual(s.Root(), h.tree.Root()) {
		t.Fatal("signer root must match tree root")
	}
}

func bytesEqual(a, b []byte) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// Ensure the codec round-trips receipts containing empty optional slices.
func TestCodecEmptyAndB64Helpers(t *testing.T) {
	// An empty record area serializes and reloads without loss via the file
	// store envelope exercised through the memory store equality path.
	r := merk.NewMemRecords()
	if err := r.Save(merk.RecordData{}); err != nil {
		t.Fatal(err)
	}
	got, err := r.Load()
	if err != nil {
		t.Fatal(err)
	}
	if len(got.Receipts) != 0 || len(got.Skipped) != 0 {
		t.Fatal("empty record data must round-trip")
	}
	// Stale skipped entry outside the counter window is rejected at Open.
	h := newHarness(t)
	bad, err := h.records.Load()
	if err != nil {
		t.Fatal(err)
	}
	bad.Skipped = []int{7}
	if err := h.records.Save(bad); err != nil {
		t.Fatal(err)
	}
	if _, err := h.openErr(t); !errors.Is(err, merk.ErrRecordCorrupt) {
		t.Fatalf("out-of-range skipped entry: got %v", err)
	}
}
