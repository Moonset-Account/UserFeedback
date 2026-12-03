package securepage_test

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"testing"

	"securepage"
)

func clonePages(pages [][]byte) [][]byte {
	out := make([][]byte, len(pages))
	for i := range pages {
		out[i] = append([]byte(nil), pages[i]...)
	}
	return out
}

func rootForPages(pages [][]byte) securepage.Hash {
	leaves := make([]securepage.Hash, len(pages))
	for i, page := range pages {
		leaves[i] = securepage.LeafHash(uint64(i), page)
	}
	return securepage.MerkleRoot(leaves)
}

func mustApply(t *testing.T, store *securepage.Store, updates []securepage.PageUpdate) *securepage.Commit {
	t.Helper()
	commit, err := store.ApplyBatch(updates)
	if err != nil {
		t.Fatalf("ApplyBatch: %v", err)
	}
	return commit
}

func assertRootHistory(t *testing.T, store *securepage.Store, root securepage.Hash, version uint64, pages [][]byte) {
	t.Helper()
	for i, want := range pages {
		index := uint64(i)

		proof, err := store.ProofAtVersion(version, index)
		if err != nil {
			t.Fatalf("ProofAtVersion(v=%d,page=%d): %v", version, i, err)
		}
		if proof.Root != root || proof.Version != version {
			t.Fatalf("proof metadata mismatch for v=%d page=%d", version, i)
		}
		if err := proof.Verify(root, want); err != nil {
			t.Fatalf("historical proof v=%d page=%d: %v", version, i, err)
		}

		proofByRoot, err := store.ProofForRoot(root, index)
		if err != nil {
			t.Fatalf("ProofForRoot(old root,page=%d): %v", i, err)
		}
		if err := proofByRoot.Verify(root, want); err != nil {
			t.Fatalf("proof-by-root v=%d page=%d: %v", version, i, err)
		}

		got, err := store.ReadPageForRoot(root, index)
		if err != nil {
			t.Fatalf("ReadPageForRoot v=%d page=%d: %v", version, i, err)
		}
		if !bytes.Equal(got, want) {
			t.Fatalf("historical page v=%d index=%d mismatch", version, i)
		}
	}
}

func assertUint64Slice(t *testing.T, got, want []uint64) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("versions: got %v want %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("versions: got %v want %v", got, want)
		}
	}
}

// TestCrashBetweenEveryWrite exhaustively places a power-loss boundary before
// the first target write, after every page write, and after the final root
// write. Recovery must expose exactly one complete version.
func TestCrashBetweenEveryWrite(t *testing.T) {
	baselinePages := pageSet(1)
	baselineUpdates := updatesForPages(baselinePages)

	targetBatch := []securepage.PageUpdate{
		{Index: 0, Data: testPage(2, 0, testPageSize)},
		{Index: 0, Data: testPage(3, 0, testPageSize)}, // repeated in same batch
		{Index: 2, Data: testPage(4, 2, testPageSize)},
		{Index: 0, Data: testPage(5, 0, testPageSize)}, // final winner for page 0
		{Index: 3, Data: testPage(6, 3, testPageSize)},
	}

	const distinctTargetPages = 3
	totalTargetWrites := distinctTargetPages + 1 // page slots + one root slot

	for crashAfter := 0; crashAfter <= totalTargetWrites; crashAfter++ {
		crashAfter := crashAfter
		t.Run(fmt.Sprintf("boundary_after_%02d_writes", crashAfter), func(t *testing.T) {
			base := securepage.NewMemoryDevice()

			setup, err := securepage.Open(base, testOptions()...)
			if err != nil {
				t.Fatalf("setup Open: %v", err)
			}
			baselineCommit := mustApply(t, setup, baselineUpdates)
			oldRoot := baselineCommit.Root

			fault := securepage.NewFaultDevice(base, crashAfter)
			crashedStore, err := securepage.Open(fault, testOptions()...)
			if err != nil {
				t.Fatalf("faulty Open: %v", err)
			}

			_, applyErr := crashedStore.ApplyBatch(targetBatch)
			if !errors.Is(applyErr, securepage.ErrPowerLost) {
				t.Fatalf("expected ErrPowerLost at boundary %d, got %v", crashAfter, applyErr)
			}
			if writes := fault.WriteCount(); writes != crashAfter {
				t.Fatalf("fault wrapper completed %d writes, expected %d", writes, crashAfter)
			}

			recovered, err := securepage.Open(base, testOptions()...)
			if err != nil {
				t.Fatalf("recovery Open: %v", err)
			}

			if crashAfter < totalTargetWrites {
				// Root slot for version 2 was never durably committed.
				if recovered.CurrentVersion() != 1 {
					t.Fatalf("recovered version=%d, want 1", recovered.CurrentVersion())
				}
				if recovered.CurrentRoot() != oldRoot {
					t.Fatal("recovery did not restore the confirmed baseline root")
				}
				assertUint64Slice(t, recovered.CommittedVersions(), []uint64{0, 1})
				assertCurrentPagesAndProofs(t, recovered, baselinePages)
				assertRootHistory(t, recovered, oldRoot, 1, baselinePages)
				return
			}

			// The root write itself completed at the final boundary, so the
			// whole new version is the recovered one.
			newPages := clonePages(baselinePages)
			newPages[0] = testPage(5, 0, testPageSize)
			newPages[2] = testPage(4, 2, testPageSize)
			newPages[3] = testPage(6, 3, testPageSize)
			newRoot := rootForPages(newPages)

			if recovered.CurrentVersion() != 2 {
				t.Fatalf("recovered version=%d, want 2", recovered.CurrentVersion())
			}
			if recovered.CurrentRoot() != newRoot {
				t.Fatalf("recovered root=%x, want %x", recovered.CurrentRoot(), newRoot)
			}
			assertUint64Slice(t, recovered.CommittedVersions(), []uint64{0, 1, 2})
			assertCurrentPagesAndProofs(t, recovered, newPages)
			assertRootHistory(t, recovered, newRoot, 2, newPages)

			// The previously confirmed root must still be readable and its
			// proofs must verify against the old page bytes.
			assertRootHistory(t, recovered, oldRoot, 1, baselinePages)
		})
	}
}

// TestCrashAtEveryGlobalWriteFromEmpty starts from an empty device and places
// a boundary around genesis formatting, every initial page write, and the
// first root-slot commit.
func TestCrashAtEveryGlobalWriteFromEmpty(t *testing.T) {
	baselinePages := pageSet(1)
	baselineUpdates := updatesForPages(baselinePages)
	globalWrites := 1 + testNumPages + 1 // genesis root + one page per leaf + commit root

	for crashAfter := 0; crashAfter <= globalWrites; crashAfter++ {
		crashAfter := crashAfter
		t.Run(fmt.Sprintf("global_boundary_%02d", crashAfter), func(t *testing.T) {
			base := securepage.NewMemoryDevice()
			fault := securepage.NewFaultDevice(base, crashAfter)

			store, err := securepage.Open(fault, testOptions()...)
			if crashAfter <= 1 {
				if !errors.Is(err, securepage.ErrPowerLost) {
					t.Fatalf("Open at boundary %d: expected power loss, got %v", crashAfter, err)
				}
				if store != nil {
					t.Fatal("Open returned a store after simulated power loss")
				}
			} else {
				if err != nil {
					t.Fatalf("Open at boundary %d: %v", crashAfter, err)
				}
				if _, err := store.ApplyBatch(baselineUpdates); !errors.Is(err, securepage.ErrPowerLost) {
					t.Fatalf("Apply at boundary %d: expected power loss, got %v", crashAfter, err)
				}
			}

			recovered, err := securepage.Recover(base, testOptions()...)
			if err != nil {
				t.Fatalf("recovery Recover at boundary %d: %v", crashAfter, err)
			}

			if crashAfter == globalWrites {
				if recovered.CurrentVersion() != 1 {
					t.Fatalf("boundary %d: recovered version=%d want 1", crashAfter, recovered.CurrentVersion())
				}
				if recovered.CurrentRoot() != rootForPages(baselinePages) {
					t.Fatalf("boundary %d: recovered root mismatch", crashAfter)
				}
				assertCurrentPagesAndProofs(t, recovered, baselinePages)
				assertRootHistory(t, recovered, recovered.CurrentRoot(), 1, baselinePages)
				return
			}

			zeroPages := make([][]byte, testNumPages)
			for i := range zeroPages {
				zeroPages[i] = make([]byte, testPageSize)
			}
			if recovered.CurrentVersion() != 0 {
				t.Fatalf("boundary %d: recovered version=%d want genesis 0", crashAfter, recovered.CurrentVersion())
			}
			assertCurrentPagesAndProofs(t, recovered, zeroPages)
			assertRootHistory(t, recovered, recovered.CurrentRoot(), 0, zeroPages)
		})
	}
}

// TestCrashInterleavingRecoveryAndContinue exercises several crash episodes,
// slot reuse after orphaned page writes, and commits after recovery.
func TestCrashInterleavingRecoveryAndContinue(t *testing.T) {
	base := securepage.NewMemoryDevice()
	store, err := securepage.Open(base, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}

	v1Pages := pageSet(1)
	c1 := mustApply(t, store, updatesForPages(v1Pages))
	rootV1 := c1.Root

	// Crash during v2 after two of three page writes. Orphan slots 5 and 6 are
	// later reused by the recovered v2 commit.
	v2Crashed := []securepage.PageUpdate{
		{Index: 0, Data: testPage(21, 0, testPageSize)},
		{Index: 1, Data: testPage(22, 1, testPageSize)},
		{Index: 2, Data: testPage(23, 2, testPageSize)},
	}
	faultA := securepage.NewFaultDevice(base, 2)
	crashedA, err := securepage.Open(faultA, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := crashedA.ApplyBatch(v2Crashed); !errors.Is(err, securepage.ErrPowerLost) {
		t.Fatalf("first crash: %v", err)
	}

	recoveredA, err := securepage.Open(base, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}
	if recoveredA.CurrentVersion() != 1 {
		t.Fatalf("after first crash version=%d want 1", recoveredA.CurrentVersion())
	}
	assertCurrentPagesAndProofs(t, recoveredA, v1Pages)
	assertRootHistory(t, recoveredA, rootV1, 1, v1Pages)

	// A different, smaller batch is committed after recovery.
	v2Pages := clonePages(v1Pages)
	v2Pages[0] = testPage(31, 0, testPageSize)
	v2Pages[3] = testPage(33, 3, testPageSize)
	c2 := mustApply(t, recoveredA, []securepage.PageUpdate{
		{Index: 0, Data: v2Pages[0]},
		{Index: 3, Data: v2Pages[3]},
	})
	if c2.Version != 2 || c2.Root != rootForPages(v2Pages) {
		t.Fatalf("recovered v2 commit mismatch: %+v", c2)
	}
	rootV2 := c2.Root

	// Crash after the v3 root-slot write. The caller sees power loss, but the
	// atomic root slot means recovery must expose v3 as a complete version.
	v3Updates := []securepage.PageUpdate{
		{Index: 1, Data: testPage(41, 1, testPageSize)},
		{Index: 2, Data: testPage(42, 2, testPageSize)},
	}
	faultB := securepage.NewFaultDevice(base, 3) // two pages + root
	crashedB, err := securepage.Open(faultB, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := crashedB.ApplyBatch(v3Updates); !errors.Is(err, securepage.ErrPowerLost) {
		t.Fatalf("second crash: %v", err)
	}

	recoveredB, err := securepage.Open(base, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}
	v3Pages := clonePages(v2Pages)
	v3Pages[1] = v3Updates[0].Data
	v3Pages[2] = v3Updates[1].Data
	rootV3 := rootForPages(v3Pages)
	if recoveredB.CurrentVersion() != 3 || recoveredB.CurrentRoot() != rootV3 {
		t.Fatalf("post-root crash recovery: version=%d root=%x want v3 %x",
			recoveredB.CurrentVersion(), recoveredB.CurrentRoot(), rootV3)
	}
	assertCurrentPagesAndProofs(t, recoveredB, v3Pages)
	assertRootHistory(t, recoveredB, rootV2, 2, v2Pages)
	assertRootHistory(t, recoveredB, rootV1, 1, v1Pages)
	assertRootHistory(t, recoveredB, rootV3, 3, v3Pages)

	// Continue normal operation after the crash sequence.
	v4Pages := clonePages(v3Pages)
	v4Pages[0] = testPage(51, 0, testPageSize)
	v4Pages[1] = testPage(52, 1, testPageSize)
	c4 := mustApply(t, recoveredB, []securepage.PageUpdate{
		{Index: 0, Data: v4Pages[0]},
		{Index: 1, Data: v4Pages[1]},
	})
	if c4.Version != 4 || c4.Root != rootForPages(v4Pages) {
		t.Fatalf("v4 commit mismatch: %+v", c4)
	}
	assertCurrentPagesAndProofs(t, recoveredB, v4Pages)

	// Reopen the same durable device once more and verify every confirmed
	// historical root independently.
	reopened, err := securepage.Open(base, testOptions()...)
	if err != nil {
		t.Fatal(err)
	}
	assertUint64Slice(t, reopened.CommittedVersions(), []uint64{0, 1, 2, 3, 4})
	assertRootHistory(t, reopened, rootV1, 1, v1Pages)
	assertRootHistory(t, reopened, rootV2, 2, v2Pages)
	assertRootHistory(t, reopened, rootV3, 3, v3Pages)
	assertRootHistory(t, reopened, c4.Root, 4, v4Pages)
}

// TestFileDevicePersistenceAndCrash validates the real directory-backed device
// and reopening after a simulated boundary.
func TestFileDevicePersistenceAndCrash(t *testing.T) {
	dir := t.TempDir()
	opts := testOptions()

	store, err := securepage.OpenFile(dir, opts...)
	if err != nil {
		t.Fatalf("OpenFile initial: %v", err)
	}
	v1Pages := pageSet(7)
	c1 := mustApply(t, store, updatesForPages(v1Pages))
	rootV1 := c1.Root
	assertCurrentPagesAndProofs(t, store, v1Pages)
	if err := store.Close(); err != nil {
		t.Fatalf("Close initial: %v", err)
	}

	reopened, err := securepage.OpenFile(dir, opts...)
	if err != nil {
		t.Fatalf("OpenFile reopen: %v", err)
	}
	if reopened.CurrentVersion() != 1 || reopened.CurrentRoot() != rootV1 {
		t.Fatal("file store did not reopen at committed version 1")
	}
	assertCurrentPagesAndProofs(t, reopened, v1Pages)
	if err := reopened.Close(); err != nil {
		t.Fatalf("Close reopen: %v", err)
	}

	device, err := securepage.NewFileDevice(dir, testPageSize, testNumPages)
	if err != nil {
		t.Fatalf("NewFileDevice: %v", err)
	}
	fault := securepage.NewFaultDevice(device, 2) // after two target page writes
	crashed, err := securepage.Open(fault, opts...)
	if err != nil {
		t.Fatalf("Open faulty file device: %v", err)
	}
	crashBatch := []securepage.PageUpdate{
		{Index: 0, Data: testPage(70, 0, testPageSize)},
		{Index: 1, Data: testPage(71, 1, testPageSize)},
		{Index: 2, Data: testPage(72, 2, testPageSize)},
	}
	if _, err := crashed.ApplyBatch(crashBatch); !errors.Is(err, securepage.ErrPowerLost) {
		t.Fatalf("file crash expected power loss, got %v", err)
	}
	if err := fault.Close(); err != nil {
		t.Fatalf("close faulty device: %v", err)
	}

	recovered, err := securepage.OpenFile(dir, opts...)
	if err != nil {
		t.Fatalf("OpenFile after crash: %v", err)
	}
	defer recovered.Close()
	if recovered.CurrentVersion() != 1 || recovered.CurrentRoot() != rootV1 {
		t.Fatal("file recovery did not return to complete version 1")
	}
	assertCurrentPagesAndProofs(t, recovered, v1Pages)
	assertRootHistory(t, recovered, rootV1, 1, v1Pages)

	v2Pages := clonePages(v1Pages)
	v2Pages[0] = crashBatch[0].Data
	c2 := mustApply(t, recovered, []securepage.PageUpdate{{Index: 0, Data: v2Pages[0]}})
	if c2.Version != 2 {
		t.Fatalf("post-recovery file commit version=%d want 2", c2.Version)
	}
	if err := recovered.Close(); err != nil {
		t.Fatalf("Close recovered: %v", err)
	}

	finalStore, err := securepage.OpenFile(dir, opts...)
	if err != nil {
		t.Fatalf("OpenFile final: %v", err)
	}
	defer finalStore.Close()
	if finalStore.CurrentVersion() != 2 || finalStore.CurrentRoot() != rootForPages(v2Pages) {
		t.Fatal("post-recovery file commit was not persisted")
	}
	assertCurrentPagesAndProofs(t, finalStore, v2Pages)

	if _, err := os.Stat(filepath.Join(dir, "pages.bin")); err != nil {
		t.Fatalf("pages.bin missing: %v", err)
	}
	if _, err := os.Stat(filepath.Join(dir, "roots.bin")); err != nil {
		t.Fatalf("roots.bin missing: %v", err)
	}
}
