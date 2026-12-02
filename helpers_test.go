package merklesigner_test

import (
	"encoding/json"
	"errors"
	"testing"

	merk "offline-merkle-signer"
)

const testLeafCount = 8

func testSeed() []byte {
	return merk.Hash256([]byte("deterministic-test-seed"))
}

func digestOf(text string) []byte {
	return merk.Hash256([]byte(text))
}

// testHarness bundles the tree, sample callback and fresh media.
type testHarness struct {
	tree     *merk.Tree
	leaf     *merk.SampleLeafSigner
	counter  *merk.MemCounter
	records  *merk.MemRecords
	verifier merk.LeafVerifier
}

func newHarness(t *testing.T) *testHarness {
	t.Helper()
	leaf, err := merk.NewSampleLeafSigner(testSeed(), testLeafCount)
	if err != nil {
		t.Fatalf("NewSampleLeafSigner: %v", err)
	}
	keys := make([][]byte, testLeafCount)
	for i := range keys {
		keys[i], err = leaf.LeafPublicKey(i)
		if err != nil {
			t.Fatalf("LeafPublicKey(%d): %v", i, err)
		}
	}
	tree, err := merk.NewTree(keys)
	if err != nil {
		t.Fatalf("NewTree: %v", err)
	}
	return &testHarness{
		tree:     tree,
		leaf:     leaf,
		counter:  merk.NewMemCounter(),
		records:  merk.NewMemRecords(),
		verifier: merk.SampleLeafVerifier{},
	}
}

func (h *testHarness) open(t *testing.T) *merk.Signer {
	t.Helper()
	s, err := merk.Open(merk.Config{
		Tree:     h.tree,
		Signer:   h.leaf,
		Verifier: h.verifier,
		Counter:  h.counter,
		Records:  h.records,
	})
	if err != nil {
		t.Fatalf("Open: %v", err)
	}
	return s
}

func (h *testHarness) rootVerifier(t *testing.T) *merk.Verifier {
	t.Helper()
	v, err := merk.NewVerifier(h.tree.Root(), h.tree.LeafCount(), h.verifier)
	if err != nil {
		t.Fatalf("NewVerifier: %v", err)
	}
	return v
}

// jsonClone round-trips a receipt through encoding/json so tests also prove
// receipts survive serialization boundaries.
func jsonClone(t *testing.T, r merk.Receipt) merk.Receipt {
	t.Helper()
	raw, err := json.Marshal(r)
	if err != nil {
		t.Fatalf("marshal receipt: %v", err)
	}
	var out merk.Receipt
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatalf("unmarshal receipt: %v", err)
	}
	return out
}

func assertIntsEqual(t *testing.T, name string, got, want []int) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("%s: got %v, want %v", name, got, want)
	}
	for i := range got {
		if got[i] != want[i] {
			t.Fatalf("%s: got %v, want %v", name, got, want)
		}
	}
}

func assertReceiptsEqual(t *testing.T, got, want merk.Receipt) {
	t.Helper()
	if !got.Equal(want) {
		t.Fatalf("receipt mismatch:\n got=%+v\nwant=%+v", got, want)
	}
}

type failingLeafSigner struct {
	inner  merk.LeafSigner
	failAt int
}

var errInjectedCallback = errors.New("injected callback failure")

func (f *failingLeafSigner) SignLeaf(leafIndex int, msgDigest []byte) (merk.LeafSignature, error) {
	if leafIndex == f.failAt {
		// Still consume the underlying one-time key to model a real callback
		// that crashed after using it.
		if _, err := f.inner.SignLeaf(leafIndex, msgDigest); err != nil {
			return merk.LeafSignature{}, err
		}
		return merk.LeafSignature{}, errInjectedCallback
	}
	return f.inner.SignLeaf(leafIndex, msgDigest)
}

func itoa(i int) string {
	if i == 0 {
		return "0"
	}
	var buf [20]byte
	pos := len(buf)
	for i > 0 {
		pos--
		buf[pos] = byte('0' + i%10)
		i /= 10
	}
	return string(buf[pos:])
}
