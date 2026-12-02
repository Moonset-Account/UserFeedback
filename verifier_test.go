package merklesigner_test

import (
	"errors"
	"testing"

	merk "offline-merkle-signer"
)

func tampered(t *testing.T, r merk.Receipt) merk.Receipt {
	t.Helper()
	out := r
	// Deep-copy all slices before mutating.
	out.MsgDigest = append([]byte(nil), r.MsgDigest...)
	out.LeafPubKey = append([]byte(nil), r.LeafPubKey...)
	out.Root = append([]byte(nil), r.Root...)
	out.AuthPath = make([]merk.PathNode, len(r.AuthPath))
	for i, n := range r.AuthPath {
		out.AuthPath[i] = merk.PathNode{Side: n.Side, Sibling: append([]byte(nil), n.Sibling...)}
	}
	out.Signature = merk.LeafSignature{
		Nibbles: append([]byte(nil), r.Signature.Nibbles...),
		Values:  make([][]byte, len(r.Signature.Values)),
		Public:  make([][]byte, len(r.Signature.Public)),
	}
	for i := range r.Signature.Values {
		out.Signature.Values[i] = append([]byte(nil), r.Signature.Values[i]...)
	}
	for i := range r.Signature.Public {
		out.Signature.Public[i] = append([]byte(nil), r.Signature.Public[i]...)
	}
	return out
}

// The root-only verifier rejects every meaningful tampering mode.
func TestVerifierRejectsTampering(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	r, err := s.Sign("id", digestOf("msg"))
	if err != nil {
		t.Fatal(err)
	}
	v := h.rootVerifier(t)
	if err := v.Verify(r); err != nil {
		t.Fatalf("baseline verify: %v", err)
	}

	// Wrong message digest: leaf signature must fail.
	bad := tampered(t, r)
	bad.MsgDigest[0] ^= 0xFF
	if !errors.Is(v.Verify(bad), merk.ErrBadSignature) {
		t.Fatalf("digest tamper: got %v", v.Verify(bad))
	}

	// Wrong leaf position: side/path depth disagreement.
	bad = tampered(t, r)
	bad.LeafIndex = (r.LeafIndex + 1) % testLeafCount
	if err := v.Verify(bad); !errors.Is(err, merk.ErrBadPath) && !errors.Is(err, merk.ErrBadPosition) {
		t.Fatalf("position tamper: got %v", err)
	}

	// Flipped sibling side.
	bad = tampered(t, r)
	if bad.AuthPath[0].Side == merk.SideLeft {
		bad.AuthPath[0].Side = merk.SideRight
	} else {
		bad.AuthPath[0].Side = merk.SideLeft
	}
	if !errors.Is(v.Verify(bad), merk.ErrBadPath) {
		t.Fatalf("side tamper: got %v", v.Verify(bad))
	}

	// Corrupted sibling digest.
	bad = tampered(t, r)
	bad.AuthPath[0].Sibling[0] ^= 0x01
	if !errors.Is(v.Verify(bad), merk.ErrBadPath) {
		t.Fatalf("sibling tamper: got %v", v.Verify(bad))
	}

	// Corrupted leaf public key: no longer matches the path root.
	bad = tampered(t, r)
	bad.LeafPubKey[0] ^= 0x01
	if !errors.Is(v.Verify(bad), merk.ErrBadPath) {
		t.Fatalf("leaf key tamper: got %v", v.Verify(bad))
	}

	// Corrupted one-time signature value.
	bad = tampered(t, r)
	bad.Signature.Values[0][0] ^= 0x01
	if !errors.Is(v.Verify(bad), merk.ErrBadSignature) {
		t.Fatalf("signature tamper: got %v", v.Verify(bad))
	}

	// Receipt bound to a different root.
	bad = tampered(t, r)
	bad.Root[0] ^= 0xFF
	if !errors.Is(v.Verify(bad), merk.ErrBadRoot) {
		t.Fatalf("root tamper: got %v", v.Verify(bad))
	}

	// Truncated authentication path.
	bad = tampered(t, r)
	bad.AuthPath = bad.AuthPath[:len(bad.AuthPath)-1]
	if !errors.Is(v.Verify(bad), merk.ErrBadPosition) {
		t.Fatalf("truncated path: got %v", v.Verify(bad))
	}

	// Unknown marker in sibling side.
	bad = tampered(t, r)
	bad.AuthPath[0].Side = 99
	if !errors.Is(v.Verify(bad), merk.ErrBadPath) {
		t.Fatalf("illegal side marker: got %v", v.Verify(bad))
	}

	// A verifier built for another tree root rejects everything.
	otherSeed := merk.Hash256([]byte("a-different-seed"))
	otherLeaf, err := merk.NewSampleLeafSigner(otherSeed, testLeafCount)
	if err != nil {
		t.Fatal(err)
	}
	otherKeys := make([][]byte, testLeafCount)
	for i := range otherKeys {
		otherKeys[i], _ = otherLeaf.LeafPublicKey(i)
	}
	otherTree, err := merk.NewTree(otherKeys)
	if err != nil {
		t.Fatal(err)
	}
	otherV, err := merk.NewVerifier(otherTree.Root(), testLeafCount, merk.SampleLeafVerifier{})
	if err != nil {
		t.Fatal(err)
	}
	if err := otherV.Verify(r); !errors.Is(err, merk.ErrBadRoot) && !errors.Is(err, merk.ErrBadPath) {
		t.Fatalf("foreign root: got %v", otherV.Verify(r))
	}
}

// NewVerifier validates its own inputs.
func TestVerifierConstructionValidation(t *testing.T) {
	root := make([]byte, merk.DigestSize)
	if _, err := merk.NewVerifier(make([]byte, 31), 8, merk.SampleLeafVerifier{}); !errors.Is(err, merk.ErrBadInput) {
		t.Fatalf("short root: got %v", err)
	}
	if _, err := merk.NewVerifier(root, 6, merk.SampleLeafVerifier{}); !errors.Is(err, merk.ErrBadInput) {
		t.Fatalf("non-power-of-two: got %v", err)
	}
	if _, err := merk.NewVerifier(root, 8, nil); !errors.Is(err, merk.ErrBadInput) {
		t.Fatalf("nil verifier: got %v", err)
	}
}

// A counter that rolled backwards below the record area is refused.
func TestOpenRejectsCounterReversion(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	for i := 0; i < 3; i++ {
		if _, err := s.Sign("r"+itoa(i), digestOf("m"+itoa(i))); err != nil {
			t.Fatal(err)
		}
	}
	if err := h.counter.Rewind(1); err != nil {
		t.Fatal(err)
	}
	if _, err := h.openErr(t); !errors.Is(err, merk.ErrCounterReverted) {
		t.Fatalf("counter reversion: got %v", err)
	}
}

// Corrupt record areas are refused during reconciliation.
func TestOpenRejectsCorruptRecords(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	r, err := s.Sign("good", digestOf("gm"))
	if err != nil {
		t.Fatal(err)
	}

	// Duplicate leaf index across receipts.
	data, err := h.records.Load()
	if err != nil {
		t.Fatal(err)
	}
	dup := r
	dup.RequestID = "other"
	data.Receipts = append(data.Receipts, dup)
	if err := h.records.Save(data); err != nil {
		t.Fatal(err)
	}
	if _, err := h.openErr(t); !errors.Is(err, merk.ErrRecordCorrupt) {
		t.Fatalf("duplicate leaf: got %v", err)
	}

	// Duplicate request ID using a second, genuinely valid receipt.
	h2 := newHarness(t)
	s2 := h2.open(t)
	good2, err := s2.Sign("good2", digestOf("gm2"))
	if err != nil {
		t.Fatal(err)
	}
	data2, err := h2.records.Load()
	if err != nil {
		t.Fatal(err)
	}
	good2.RequestID = "good"
	data2.Receipts = []merk.Receipt{r, good2}
	if err := h.records.Save(data2); err != nil {
		t.Fatal(err)
	}
	if _, err := h.openErr(t); !errors.Is(err, merk.ErrRecordCorrupt) {
		t.Fatalf("duplicate request id: got %v", err)
	}

	// Cryptographically invalid receipt.
	data3, err := h.records.Load()
	if err != nil {
		t.Fatal(err)
	}
	data3.Receipts[0].MsgDigest[0] ^= 0xFF
	if err := h.records.Save(data3); err != nil {
		t.Fatal(err)
	}
	if _, err := h.openErr(t); !errors.Is(err, merk.ErrBadSignature) {
		t.Fatalf("forged receipt: got %v", err)
	}
}

func (h *testHarness) openErr(t *testing.T) (*merk.Signer, error) {
	t.Helper()
	return merk.Open(merk.Config{
		Tree: h.tree, Signer: h.leaf, Verifier: h.verifier,
		Counter: h.counter, Records: h.records,
	})
}

// Faults on the counter before reservation commit consume no leaf.
func TestCounterFaultBeforeCommit(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	h.counter.FailNextAdd()
	if _, err := s.Sign("x", digestOf("y")); err == nil {
		t.Fatal("expected counter media fault")
	}
	if s.ReservedCount() != 0 {
		t.Fatalf("failed reservation must not advance memory state: %d", s.ReservedCount())
	}
	if len(h.leaf.Usage()) != 0 {
		t.Fatal("callback must not run before the reservation commits")
	}
	r, err := s.Sign("x", digestOf("y"))
	if err != nil {
		t.Fatalf("retry after transient fault: %v", err)
	}
	if r.LeafIndex != 0 {
		t.Fatalf("leaf after failed reservation: got %d", r.LeafIndex)
	}
}

// A fault while sealing is recovered as a skipped leaf and the one-time key is
// never reused.
func TestRecordFaultDuringSeal(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	h.records.FailNextSave = true
	if _, err := s.Sign("lost", digestOf("lm")); err == nil {
		t.Fatal("expected record media fault")
	}
	assertIntsEqual(t, "in-memory skipped", s.SkippedLeaves(), []int{0})
	if h.leaf.CallCount(0) != 1 {
		t.Fatal("callback already spent the key before the seal fault")
	}
	s2 := h.open(t)
	assertIntsEqual(t, "persisted skipped", s2.SkippedLeaves(), []int{0})
	r, err := s2.Sign("lost", digestOf("lm"))
	if err != nil {
		t.Fatalf("retry after seal fault: %v", err)
	}
	if r.LeafIndex != 1 {
		t.Fatalf("retry must use a new leaf: got %d", r.LeafIndex)
	}
	if h.leaf.CallCount(0) != 1 {
		t.Fatal("spent one-time key was reused")
	}
}
