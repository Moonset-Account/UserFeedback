package securepage_test

import (
	"bytes"
	"errors"
	"sync"
	"testing"

	"securepage"
)

const (
	testPageSize = 64
	testNumPages = 4
)

func testOptions() []securepage.Option {
	return []securepage.Option{
		securepage.WithPageSize(testPageSize),
		securepage.WithNumPages(testNumPages),
	}
}

func newTestStore(t *testing.T) (*securepage.Store, *securepage.MemoryDevice) {
	t.Helper()
	device := securepage.NewMemoryDevice()
	store, err := securepage.Open(device, testOptions()...)
	if err != nil {
		t.Fatalf("Open: %v", err)
	}
	return store, device
}

func pageSet(seed uint64) [][]byte {
	pages := make([][]byte, testNumPages)
	for i := range pages {
		pages[i] = testPage(seed, uint64(i), testPageSize)
	}
	return pages
}

func updatesForPages(pages [][]byte) []securepage.PageUpdate {
	updates := make([]securepage.PageUpdate, 0, len(pages))
	for i, page := range pages {
		updates = append(updates, securepage.PageUpdate{Index: uint64(i), Data: page})
	}
	return updates
}

func assertCurrentPagesAndProofs(t *testing.T, store *securepage.Store, want [][]byte) securepage.Hash {
	t.Helper()
	root := store.CurrentRoot()
	for i, expected := range want {
		got, err := store.ReadPage(uint64(i))
		if err != nil {
			t.Fatalf("ReadPage(%d): %v", i, err)
		}
		if !bytes.Equal(got, expected) {
			t.Fatalf("ReadPage(%d) content mismatch", i)
		}

		proof, err := store.Proof(uint64(i))
		if err != nil {
			t.Fatalf("Proof(%d): %v", i, err)
		}
		if err := proof.Verify(root, got); err != nil {
			t.Fatalf("current proof(%d) invalid: %v", i, err)
		}
	}
	return root
}

type countingDevice struct {
	*securepage.MemoryDevice
	mu         sync.Mutex
	pageWrites int
	rootWrites int
}

func (d *countingDevice) WritePageSlot(slot uint64, page []byte) error {
	d.mu.Lock()
	d.pageWrites++
	d.mu.Unlock()
	return d.MemoryDevice.WritePageSlot(slot, page)
}

func (d *countingDevice) WriteRootSlot(slot uint64, record []byte) error {
	d.mu.Lock()
	d.rootWrites++
	d.mu.Unlock()
	return d.MemoryDevice.WriteRootSlot(slot, record)
}

func (d *countingDevice) counts() (int, int) {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.pageWrites, d.rootWrites
}

func (d *countingDevice) resetCounts() {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.pageWrites = 0
	d.rootWrites = 0
}

func TestBatchRepeatedPageUsesLastWriteAndWritesOncePerPage(t *testing.T) {
	device := &countingDevice{MemoryDevice: securepage.NewMemoryDevice()}
	store, err := securepage.Open(device, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}
	device.resetCounts()

	first := testPage(10, 0, testPageSize)
	second := testPage(11, 0, testPageSize)
	last := testPage(12, 0, testPageSize)
	other := testPage(13, 2, testPageSize)

	commit, err := store.ApplyBatch([]securepage.PageUpdate{
		{Index: 0, Data: first},
		{Index: 0, Data: second},
		{Index: 2, Data: other},
		{Index: 0, Data: last},
	})
	if err != nil {
		t.Fatalf("ApplyBatch: %v", err)
	}

	pageWrites, rootWrites := device.counts()
	if pageWrites != 2 {
		t.Fatalf("expected exactly 2 atomic page writes after coalescing, got %d", pageWrites)
	}
	if rootWrites != 1 {
		t.Fatalf("expected exactly 1 root-slot write, got %d", rootWrites)
	}
	if len(commit.Changes) != 2 {
		t.Fatalf("expected 2 coalesced changes, got %d", len(commit.Changes))
	}

	got, err := store.ReadPage(0)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, last) {
		t.Fatal("last duplicate modification did not win")
	}
	if bytes.Equal(got, first) || bytes.Equal(got, second) {
		t.Fatal("an earlier duplicate value remained visible")
	}

	gotOther, err := store.ReadPage(2)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(gotOther, other) {
		t.Fatal("non-duplicate page update mismatch")
	}

	proof, err := store.Proof(0)
	if err != nil {
		t.Fatal(err)
	}
	if err := proof.Verify(commit.Root, got); err != nil {
		t.Fatalf("proof for coalesced page failed: %v", err)
	}
}

func TestBatchValidationIsAtomicBeforeWrites(t *testing.T) {
	device := &countingDevice{MemoryDevice: securepage.NewMemoryDevice()}
	store, err := securepage.Open(device, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}
	device.resetCounts()
	beforeVersion := store.CurrentVersion()

	bad := testPage(1, 0, testPageSize-1)
	_, err = store.ApplyBatch([]securepage.PageUpdate{
		{Index: 0, Data: testPage(1, 0, testPageSize)},
		{Index: 1, Data: bad},
	})
	if !errors.Is(err, securepage.ErrInvalidPageSize) {
		t.Fatalf("expected ErrInvalidPageSize, got %v", err)
	}
	if store.CurrentVersion() != beforeVersion {
		t.Fatal("failed validation changed current version")
	}
	pageWrites, rootWrites := device.counts()
	if pageWrites != 0 || rootWrites != 0 {
		t.Fatalf("invalid batch performed writes: pages=%d roots=%d", pageWrites, rootWrites)
	}

	_, err = store.ApplyBatch([]securepage.PageUpdate{
		{Index: testNumPages, Data: testPage(1, 0, testPageSize)},
	})
	if !errors.Is(err, securepage.ErrPageIndexOutOfRange) {
		t.Fatalf("expected ErrPageIndexOutOfRange, got %v", err)
	}

	empty, err := store.ApplyBatch(nil)
	if err != nil {
		t.Fatalf("empty batch: %v", err)
	}
	if empty.Version != beforeVersion || empty.Root != store.CurrentRoot() {
		t.Fatal("empty batch changed commit state")
	}
}

func TestOptionsAndProofInputValidation(t *testing.T) {
	if _, err := securepage.Open(securepage.NewMemoryDevice(), securepage.WithNumPages(3)); !errors.Is(err, securepage.ErrInvalidTreeSize) {
		t.Fatalf("power-of-two validation: %v", err)
	}
	if _, err := securepage.Open(securepage.NewMemoryDevice(), securepage.WithPageSize(0)); !errors.Is(err, securepage.ErrInvalidPageSize) {
		t.Fatalf("page size validation: %v", err)
	}
	if _, err := securepage.Open(nil); err == nil {
		t.Fatal("nil device accepted")
	}

	store, _ := newTestStore(t)
	if _, err := store.ReadPage(testNumPages); !errors.Is(err, securepage.ErrPageIndexOutOfRange) {
		t.Fatalf("ReadPage index: %v", err)
	}
	if _, err := store.Proof(testNumPages); !errors.Is(err, securepage.ErrPageIndexOutOfRange) {
		t.Fatalf("Proof index: %v", err)
	}
	if _, err := store.ProofForRoot(securepage.Hash{1}, 0); !errors.Is(err, securepage.ErrRootNotFound) {
		t.Fatalf("ProofForRoot unknown root: %v", err)
	}
}

func TestOldRootRemainsIndependentlyVerifiableAfterNewBatch(t *testing.T) {
	store, _ := newTestStore(t)
	oldPages := pageSet(100)
	oldCommit, err := store.ApplyBatch(updatesForPages(oldPages))
	if err != nil {
		t.Fatal(err)
	}
	oldRoot := oldCommit.Root

	newPages := pageSet(200)
	newCommit, err := store.ApplyBatch(updatesForPages(newPages))
	if err != nil {
		t.Fatal(err)
	}
	assertCurrentPagesAndProofs(t, store, newPages)

	// The external verifier only retains oldRoot and the old page bytes.
	for i, oldPage := range oldPages {
		proof, err := store.ProofForRoot(oldRoot, uint64(i))
		if err != nil {
			t.Fatalf("ProofForRoot(old,%d): %v", i, err)
		}
		if proof.Root != oldRoot || proof.Version != oldCommit.Version {
			t.Fatalf("old proof metadata mismatch: %+v", proof)
		}
		if err := proof.Verify(oldRoot, oldPage); err != nil {
			t.Fatalf("independent old-root verification page %d: %v", i, err)
		}

		readOld, err := store.ReadPageForRoot(oldRoot, uint64(i))
		if err != nil {
			t.Fatalf("ReadPageForRoot(%d): %v", i, err)
		}
		if !bytes.Equal(readOld, oldPage) {
			t.Fatalf("historical page %d mismatch", i)
		}
	}

	versions := store.CommittedVersions()
	if len(versions) != 3 || versions[0] != 0 || versions[1] != 1 || versions[2] != 2 {
		t.Fatalf("unexpected versions: %v", versions)
	}
	if newCommit.Root != store.CurrentRoot() {
		t.Fatal("new commit is not current")
	}
}
