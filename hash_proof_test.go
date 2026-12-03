package securepage_test

import (
	"bytes"
	"encoding/binary"
	"testing"

	"securepage"
)

func testPage(seed, index uint64, size int) []byte {
	if size < 16 {
		size = 16
	}
	page := make([]byte, size)
	binary.BigEndian.PutUint64(page[0:8], seed)
	binary.BigEndian.PutUint64(page[8:16], index)
	for i := 16; i < size; i++ {
		page[i] = byte(seed*0x9e3779b97f4a7c15 ^ index*0xbf58476d1ce4e5b9 ^ uint64(i))
	}
	return page
}

func TestLeafHashBindsPageNumberAndContent(t *testing.T) {
	page := testPage(1, 0, 64)
	otherIndex := securepage.LeafHash(1, page)
	sameIndex := securepage.LeafHash(0, page)
	if sameIndex == otherIndex {
		t.Fatal("leaf hash did not bind page number")
	}

	changed := append([]byte(nil), page...)
	changed[20] ^= 0xff
	if securepage.LeafHash(0, changed) == sameIndex {
		t.Fatal("leaf hash did not bind page content")
	}

	short := []byte("same prefix")
	longer := append(append([]byte(nil), short...), 'x')
	if securepage.LeafHash(0, short) == securepage.LeafHash(0, longer) {
		t.Fatal("leaf hash did not bind content length")
	}
}

func TestInternalHashDistinguishesLeftAndRight(t *testing.T) {
	left := securepage.LeafHash(0, testPage(1, 0, 64))
	right := securepage.LeafHash(1, testPage(1, 1, 64))

	forward := securepage.InternalHash(left, right)
	swapped := securepage.InternalHash(right, left)
	if forward == swapped {
		t.Fatal("internal hash did not distinguish left and right subtrees")
	}

	if securepage.InternalHash(left, left) == securepage.InternalHash(left, right) {
		t.Fatal("internal hash did not bind ordered child hashes")
	}
}

func TestProofsVerifyForEveryPowerOfTwoLeafCount(t *testing.T) {
	for _, numPages := range []int{1, 2, 4, 8, 16} {
		t.Run("pages="+itoa(numPages), func(t *testing.T) {
			device := securepage.NewMemoryDevice()
			store, err := securepage.Open(device,
				securepage.WithPageSize(64),
				securepage.WithNumPages(numPages),
			)
			if err != nil {
				t.Fatalf("Open: %v", err)
			}

			updates := make([]securepage.PageUpdate, 0, numPages)
			expected := make([][]byte, numPages)
			for i := 0; i < numPages; i++ {
				expected[i] = testPage(uint64(numPages), uint64(i), 64)
				updates = append(updates, securepage.PageUpdate{
					Index: uint64(i),
					Data:  expected[i],
				})
			}
			commit, err := store.ApplyBatch(updates)
			if err != nil {
				t.Fatalf("ApplyBatch: %v", err)
			}
			if commit.Version != 1 || commit.Root != store.CurrentRoot() {
				t.Fatalf("commit mismatch: %+v current=%x", commit, store.CurrentRoot())
			}

			for i := 0; i < numPages; i++ {
				page, err := store.ReadPage(uint64(i))
				if err != nil {
					t.Fatalf("ReadPage(%d): %v", i, err)
				}
				if !bytes.Equal(page, expected[i]) {
					t.Fatalf("ReadPage(%d) content mismatch", i)
				}

				proof, err := store.Proof(uint64(i))
				if err != nil {
					t.Fatalf("Proof(%d): %v", i, err)
				}
				if proof.NumPages != uint64(numPages) || proof.PageSize != 64 {
					t.Fatalf("unexpected proof metadata: %+v", proof)
				}
				if len(proof.Steps) != proof.Depth {
					t.Fatalf("proof step/depth mismatch: %d/%d", len(proof.Steps), proof.Depth)
				}
				if err := proof.Verify(commit.Root, page); err != nil {
					t.Fatalf("proof(%d) verification failed: %v", i, err)
				}
				if err := securepage.VerifyProof(commit.Root, uint64(i), page, proof); err != nil {
					t.Fatalf("VerifyProof(%d): %v", i, err)
				}

				tampered := append([]byte(nil), page...)
				tampered[30] ^= 0x01
				if err := proof.Verify(commit.Root, tampered); err == nil {
					t.Fatalf("tampered page %d was accepted", i)
				}

				var wrongRoot securepage.Hash
				wrongRoot[0] = 0x7f
				if err := proof.Verify(wrongRoot, page); err == nil {
					t.Fatalf("wrong trusted root for page %d was accepted", i)
				}
			}
		})
	}
}

func TestGenesisZeroPagesHaveValidProofs(t *testing.T) {
	store, err := securepage.Open(securepage.NewMemoryDevice(),
		securepage.WithPageSize(32), securepage.WithNumPages(2))
	if err != nil {
		t.Fatal(err)
	}
	root := store.CurrentRoot()
	for i := uint64(0); i < 2; i++ {
		page, err := store.ReadPage(i)
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(page, make([]byte, 32)) {
			t.Fatal("genesis page is not zero-filled")
		}
		proof, err := store.Proof(i)
		if err != nil {
			t.Fatal(err)
		}
		if err := proof.Verify(root, page); err != nil {
			t.Fatalf("genesis proof %d: %v", i, err)
		}
	}
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var buf [20]byte
	pos := len(buf)
	for n > 0 {
		pos--
		buf[pos] = byte('0' + n%10)
		n /= 10
	}
	return string(buf[pos:])
}
