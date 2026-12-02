package merklesigner_test

import (
	"errors"
	"testing"

	merk "offline-merkle-signer"
)

// 1. Normal flow: every receipt verifies against the root, leaf positions and
// sibling sides are coherent, and receipts round-trip the record envelope.
func TestSignAndVerifyHappyPath(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	v := h.rootVerifier(t)

	var sealed []merk.Receipt
	for i := 0; i < testLeafCount; i++ {
		id := "req-" + itoa(i)
		r, err := s.Sign(id, digestOf("message-"+itoa(i)))
		if err != nil {
			t.Fatalf("Sign %d: %v", i, err)
		}
		if r.LeafIndex != i {
			t.Fatalf("leaf index: got %d, want %d", r.LeafIndex, i)
		}
		if err := v.Verify(r); err != nil {
			t.Fatalf("Verify receipt %d: %v", i, err)
		}
		// First-level sibling side must match the leaf's binary position.
		wantSide := merk.SideRight
		if i&1 == 1 {
			wantSide = merk.SideLeft
		}
		if r.AuthPath[0].Side != wantSide {
			t.Fatalf("leaf %d sibling side: got %d, want %d", i, r.AuthPath[0].Side, wantSide)
		}
		sealed = append(sealed, r)
	}

	if got := s.ReservedCount(); got != testLeafCount {
		t.Fatalf("reserved: got %d, want %d", got, testLeafCount)
	}
	if got := s.SealedCount(); got != testLeafCount {
		t.Fatalf("sealed: got %d, want %d", got, testLeafCount)
	}
	if got := h.leaf.Usage(); len(got) != testLeafCount {
		t.Fatalf("callback usage: got %v, want %d leaves", got, testLeafCount)
	}
	for i := 0; i < testLeafCount; i++ {
		if h.leaf.CallCount(i) != 1 {
			t.Fatalf("leaf %d callback count: got %d, want 1", i, h.leaf.CallCount(i))
		}
	}

	// Reopen from the same media: all receipts must still verify and the
	// record content must be identical.
	before, err := h.records.Load()
	if err != nil {
		t.Fatalf("load records: %v", err)
	}
	s2 := h.open(t)
	if s2.SealedCount() != testLeafCount {
		t.Fatalf("sealed after reopen: got %d", s2.SealedCount())
	}
	for _, r := range sealed {
		got, err := s2.Lookup(r.RequestID)
		if err != nil {
			t.Fatalf("Lookup %s: %v", r.RequestID, err)
		}
		assertReceiptsEqual(t, got, r)
		if err := v.Verify(jsonClone(t, got)); err != nil {
			t.Fatalf("verify after JSON round trip: %v", err)
		}
	}
	after, err := h.records.Load()
	if err != nil {
		t.Fatalf("reload records: %v", err)
	}
	if !before.Equal(after) {
		t.Fatal("record area changed on a clean reopen")
	}
}

// 2. Same ID + same digest returns the identical sealed receipt and never
// touches the counter or the leaf callback again.
func TestIdempotentRetry(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)

	d := digestOf("hello")
	first, err := s.Sign("stable-1", d)
	if err != nil {
		t.Fatalf("first Sign: %v", err)
	}
	for i := 0; i < 3; i++ {
		again, err := s.Sign("stable-1", d)
		if err != nil {
			t.Fatalf("retry %d: %v", i, err)
		}
		assertReceiptsEqual(t, again, first)
	}
	if s.ReservedCount() != 1 || s.SealedCount() != 1 {
		t.Fatalf("unexpected state growth: reserved=%d sealed=%d", s.ReservedCount(), s.SealedCount())
	}
	if h.leaf.CallCount(first.LeafIndex) != 1 {
		t.Fatal("callback invoked more than once for the same leaf")
	}
}

// 3. Same ID + different digest is a conflict and consumes no new leaf.
func TestRequestConflict(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)

	if _, err := s.Sign("dup-id", digestOf("original")); err != nil {
		t.Fatalf("first Sign: %v", err)
	}
	_, err := s.Sign("dup-id", digestOf("tampered"))
	if !errors.Is(err, merk.ErrRequestConflict) {
		t.Fatalf("want ErrRequestConflict, got %v", err)
	}
	if s.ReservedCount() != 1 || s.SealedCount() != 1 {
		t.Fatalf("conflict must not consume a leaf: reserved=%d sealed=%d", s.ReservedCount(), s.SealedCount())
	}
	r, err := s.Lookup("dup-id")
	if err != nil {
		t.Fatalf("Lookup: %v", err)
	}
	if err := h.rootVerifier(t).Verify(r); err != nil {
		t.Fatalf("original receipt no longer verifies: %v", err)
	}
}

// 4. Crash between counter reservation and record sealing: the reserved leaf
// is voided on recovery, listed as skipped, never re-signed, and service
// continues on the next leaf with the callback used once per leaf.
func TestCrashBeforeSeal(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)

	r0, err := s.Sign("req-0", digestOf("m0"))
	if err != nil {
		t.Fatalf("Sign req-0: %v", err)
	}

	// Simulate power loss right after a reservation: bump the counter behind
	// the signer's back while the record area stays at the older state.
	reserved, err := h.counter.Add(1)
	if err != nil {
		t.Fatalf("simulate reservation: %v", err)
	}
	if reserved != 2 {
		t.Fatalf("counter after simulated reservation: got %d", reserved)
	}

	s2 := h.open(t)
	assertIntsEqual(t, "skipped leaves", s2.SkippedLeaves(), []int{1})
	if s2.ReservedCount() != 2 {
		t.Fatalf("reserved after recovery: got %d, want 2", s2.ReservedCount())
	}
	if h.leaf.CallCount(1) != 0 {
		t.Fatal("voided leaf must never reach the signing callback")
	}

	r2, err := s2.Sign("req-2", digestOf("m2"))
	if err != nil {
		t.Fatalf("Sign after recovery: %v", err)
	}
	if r2.LeafIndex != 2 {
		t.Fatalf("post-recovery leaf: got %d, want 2", r2.LeafIndex)
	}
	v := h.rootVerifier(t)
	if err := v.Verify(r0); err != nil {
		t.Fatalf("old receipt invalid: %v", err)
	}
	if err := v.Verify(r2); err != nil {
		t.Fatalf("new receipt invalid: %v", err)
	}
	for i := 0; i < 3; i++ {
		if i == 1 {
			if h.leaf.CallCount(i) != 0 {
				t.Fatal("voided leaf callback was invoked")
			}
			continue
		}
		if h.leaf.CallCount(i) != 1 {
			t.Fatalf("leaf %d callback count wrong: %d", i, h.leaf.CallCount(i))
		}
	}

	s3 := h.open(t)
	assertIntsEqual(t, "skipped leaves stable", s3.SkippedLeaves(), []int{1})
}

// 5. An older ordinary record area combined with a higher counter restores
// service and enumerates every skipped leaf between them.
func TestStaleRecordArea(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)

	r0, err := s.Sign("a", digestOf("ma"))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.Sign("b", digestOf("mb")); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Sign("c", digestOf("mc")); err != nil {
		t.Fatal(err)
	}
	h.records.Snapshot()

	// Newer area seals leaves 3 and 4; one further reservation (leaf 5) is
	// lost with the newer area.
	rNew, err := s.Sign("d", digestOf("md"))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.Sign("e", digestOf("me")); err != nil {
		t.Fatal(err)
	}
	if _, err := h.counter.Add(1); err != nil {
		t.Fatal(err)
	}
	// The running signer caches its last observed value; the medium itself
	// is authoritative and must show six reservations.
	mediumValue, err := h.counter.Get()
	if err != nil {
		t.Fatal(err)
	}
	if mediumValue != 6 {
		t.Fatalf("counter medium: got %d, want 6", mediumValue)
	}

	if err := h.records.Restore(); err != nil {
		t.Fatalf("restore stale area: %v", err)
	}
	s2 := h.open(t)
	assertIntsEqual(t, "skipped after stale restore", s2.SkippedLeaves(), []int{3, 4, 5})
	if s2.SealedCount() != 3 {
		t.Fatalf("sealed from stale area: got %d, want 3", s2.SealedCount())
	}
	if s2.ReservedCount() != 6 {
		t.Fatalf("counter must stay high: got %d", s2.ReservedCount())
	}
	if err := h.rootVerifier(t).Verify(r0); err != nil {
		t.Fatalf("old receipt: %v", err)
	}
	rRetry, err := s2.Sign("d", digestOf("md"))
	if err != nil {
		t.Fatalf("re-sign lost request: %v", err)
	}
	if rRetry.LeafIndex != 6 {
		t.Fatalf("re-signed leaf: got %d, want 6", rRetry.LeafIndex)
	}
	if err := h.rootVerifier(t).Verify(rRetry); err != nil {
		t.Fatalf("re-signed receipt: %v", err)
	}
	if h.leaf.CallCount(3) != 1 {
		t.Fatalf("leaf 3 callback count: got %d, want 1", h.leaf.CallCount(3))
	}
	if h.leaf.CallCount(6) != 1 {
		t.Fatalf("leaf 6 callback count: got %d, want 1", h.leaf.CallCount(6))
	}
	_ = rNew
}

// 6. Tree exhaustion: once every leaf is reserved, new requests fail and
// retries of sealed requests still succeed.
func TestTreeExhaustion(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	for i := 0; i < testLeafCount; i++ {
		if _, err := s.Sign("x"+itoa(i), digestOf("mx"+itoa(i))); err != nil {
			t.Fatalf("Sign %d: %v", i, err)
		}
	}
	_, err := s.Sign("overflow", digestOf("nope"))
	if !errors.Is(err, merk.ErrTreeExhausted) {
		t.Fatalf("want ErrTreeExhausted, got %v", err)
	}
	if _, err := s.Sign("x0", digestOf("mx0")); err != nil {
		t.Fatalf("sealed retry must still work: %v", err)
	}
}

// 7. A failure inside the leaf callback voids the reserved leaf and never
// retries the one-time key.
func TestCallbackFailureVoidsLeaf(t *testing.T) {
	h := newHarness(t)
	h.open(t)

	failing := &failingLeafSigner{inner: h.leaf, failAt: 2}
	s2, err := merk.Open(merk.Config{
		Tree: h.tree, Signer: failing, Verifier: h.verifier,
		Counter: h.counter, Records: h.records,
	})
	if err != nil {
		t.Fatalf("Open: %v", err)
	}
	if _, err := s2.Sign("ok-0", digestOf("m0")); err != nil {
		t.Fatalf("first sign: %v", err)
	}
	if _, err := s2.Sign("ok-1", digestOf("m1")); err != nil {
		t.Fatalf("second sign: %v", err)
	}
	_, err = s2.Sign("boom", digestOf("m2"))
	if !errors.Is(err, errInjectedCallback) {
		t.Fatalf("want injected callback error, got %v", err)
	}
	assertIntsEqual(t, "skipped", s2.SkippedLeaves(), []int{2})
	if h.leaf.CallCount(2) != 1 {
		t.Fatal("callback wrapper must have consumed the sample callback once")
	}

	s3 := h.open(t)
	assertIntsEqual(t, "skipped after reopen", s3.SkippedLeaves(), []int{2})
	r, err := s3.Sign("after", digestOf("m3"))
	if err != nil {
		t.Fatalf("sign after recovery: %v", err)
	}
	if r.LeafIndex != 3 {
		t.Fatalf("leaf after callback failure: got %d, want 3", r.LeafIndex)
	}
	if h.leaf.CallCount(2) != 1 {
		t.Fatal("failed leaf was retried")
	}
}

// 8. Invalid input handling.
func TestInvalidRequests(t *testing.T) {
	h := newHarness(t)
	s := h.open(t)
	if _, err := s.Sign("", digestOf("x")); !errors.Is(err, merk.ErrInvalidRequest) {
		t.Fatalf("empty id: got %v", err)
	}
	if _, err := s.Sign("id", make([]byte, 31)); !errors.Is(err, merk.ErrInvalidRequest) {
		t.Fatalf("short digest: got %v", err)
	}
	if _, err := s.Lookup("missing"); !errors.Is(err, merk.ErrNoRecord) {
		t.Fatalf("missing lookup: got %v", err)
	}
	if s.ReservedCount() != 0 {
		t.Fatalf("invalid requests must reserve nothing: %d", s.ReservedCount())
	}
}
