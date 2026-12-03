package orproof_test

import (
	"encoding/hex"
	"errors"
	"math/big"
	"sync"
	"testing"
	"time"

	"orproof"
)

func opHexDigest(d [32]byte) string { return hex.EncodeToString(d[:]) }

// opFakeClock is a controllable time source for expiry boundary tests.
type opFakeClock struct {
	mu sync.Mutex
	t  time.Time
}

func opNewFakeClock(t time.Time) *opFakeClock { return &opFakeClock{t: t} }

func (c *opFakeClock) now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.t
}

func (c *opFakeClock) advance(d time.Duration) {
	c.mu.Lock()
	c.t = c.t.Add(d)
	c.mu.Unlock()
}

// opNewServiceA builds the verifier bound to the synthetic key set
// Y1=8 (x1=3), Y2=13 (x2=7) in P=23,Q=11,G=2.
func opNewServiceA(t *testing.T, clock func() time.Time) *orproof.LoginService {
	t.Helper()
	p := orproof.MustSmallParams()
	ks, err := orproof.NewKeySet(p, big.NewInt(8), big.NewInt(13))
	if err != nil {
		t.Fatalf("NewKeySet: %v", err)
	}
	opts := make([]orproof.LoginOption, 0, 1)
	if clock != nil {
		opts = append(opts, orproof.WithClock(clock))
	}
	return orproof.NewLoginService(ks, opts...)
}

func opLoginProof(t *testing.T, svc *orproof.LoginService, sid string, held orproof.Holding, secret int64, seed int64) *orproof.Proof {
	t.Helper()
	ks := svc.KeySet()
	return opMustProve(t, ks.Params, ks.Y1, ks.Y2, sid, held, secret, seed)
}

// ---------------------------------------------------------------------------
// Idempotent consumed-session recording and interleaving
// ---------------------------------------------------------------------------

func TestOrproof_LoginSuccessIsIdempotentAndRecordsSession(t *testing.T) {
	base := time.Unix(1_700_000_000, 0)
	clk := opNewFakeClock(base)
	svc := opNewServiceA(t, clk.now)

	sid1 := "login-session-1"
	if rec, err := svc.IssueSession(sid1, time.Hour); err != nil {
		t.Fatalf("IssueSession: %v", err)
	} else if rec.Phase != orproof.PhasePending {
		t.Fatalf("new session phase = %v, want pending", rec.Phase)
	}

	proof1 := opLoginProof(t, svc, sid1, orproof.HoldingFirst, 3, 11)
	state1, err := svc.Login(sid1, proof1)
	if err != nil {
		t.Fatalf("first Login: %v", err)
	}
	if state1.SessionID != sid1 {
		t.Fatalf("state session id = %q", state1.SessionID)
	}
	if state1.KeySetFingerprint != svc.KeySet().Fingerprint() {
		t.Fatal("login state key-set fingerprint does not match service key set")
	}
	if !state1.ConsumedAt.Equal(base) {
		t.Fatalf("ConsumedAt = %s, want clock base %s", state1.ConsumedAt, base)
	}
	if svc.Ledger().ConsumedCount() != 1 || svc.Ledger().Len() != 1 {
		t.Fatalf("ledger counts: len=%d consumed=%d, want 1/1", svc.Ledger().Len(), svc.Ledger().ConsumedCount())
	}
	rec, ok := svc.Ledger().Get(sid1)
	if !ok || rec.Phase != orproof.PhaseConsumed {
		t.Fatalf("record not consumed: ok=%v rec=%+v", ok, rec)
	}
	if rec.ProofDigest != state1.ProofDigest || rec.KeySetFP != state1.KeySetFingerprint {
		t.Fatal("stored record does not bind proof digest and key-set fingerprint")
	}

	// Exact retry of the same public message is idempotent: same state, same
	// consumption timestamp, no duplicate record.
	state2, err := svc.Login(sid1, proof1)
	if err != nil {
		t.Fatalf("idempotent replay: %v", err)
	}
	if state2.ConsumedAt != state1.ConsumedAt || state2.ProofDigest != state1.ProofDigest {
		t.Fatal("idempotent replay returned a different consumption state")
	}
	if svc.Ledger().ConsumedCount() != 1 {
		t.Fatalf("replay created a duplicate consumed record: %d", svc.Ledger().ConsumedCount())
	}

	// A retry using a re-decoded copy of the canonical encoding is the same
	// request and must also be idempotent.
	decoded, err := orproof.DecodeProof(proof1.Encode())
	if err != nil {
		t.Fatal(err)
	}
	state3, err := svc.Login(sid1, decoded)
	if err != nil {
		t.Fatalf("replay with decoded proof: %v", err)
	}
	if state3.ProofDigest != state1.ProofDigest {
		t.Fatal("decoded proof digest differs")
	}

	// Interleave a second distinct session, then replay the first again.
	sid2 := "login-session-2"
	if _, err := svc.IssueSession(sid2, time.Hour); err != nil {
		t.Fatal(err)
	}
	proof2 := opLoginProof(t, svc, sid2, orproof.HoldingSecond, 7, 22)
	if _, err := svc.Login(sid2, proof2); err != nil {
		t.Fatalf("second session Login: %v", err)
	}
	if svc.Ledger().ConsumedCount() != 2 || svc.Ledger().Len() != 2 {
		t.Fatalf("after second session: len=%d consumed=%d want 2/2", svc.Ledger().Len(), svc.Ledger().ConsumedCount())
	}
	state1Again, err := svc.Login(sid1, proof1)
	if err != nil {
		t.Fatalf("interleaved replay of sid1: %v", err)
	}
	if state1Again.ConsumedAt != state1.ConsumedAt {
		t.Fatal("interleaved idempotent replay changed ConsumedAt")
	}

	// Same session id with a DIFFERENT valid proof is a replay conflict.
	proofOther := opLoginProof(t, svc, sid1, orproof.HoldingFirst, 3, 999)
	if _, err := svc.Login(sid1, proofOther); !errors.Is(err, orproof.ErrSessionConflict) {
		t.Fatalf("different proof for consumed session: expected ErrSessionConflict, got %v", err)
	}
	recAfter, _ := svc.Ledger().Get(sid1)
	if recAfter.ProofDigest != state1.ProofDigest {
		t.Fatal("conflicting replay overwrote the original proof digest")
	}
}

func TestOrproof_LedgerConsumeKeySetAndDigestBinding(t *testing.T) {
	l := orproof.NewSessionLedger(nil)
	r1, err := l.Consume("s", "fp-A", "digest-1")
	if err != nil {
		t.Fatal(err)
	}
	r2, err := l.Consume("s", "fp-A", "digest-1")
	if err != nil {
		t.Fatalf("identical consume should be idempotent: %v", err)
	}
	if r2.ConsumedAt != r1.ConsumedAt {
		t.Fatal("idempotent consume changed ConsumedAt")
	}
	if _, err := l.Consume("s", "fp-B", "digest-1"); !errors.Is(err, orproof.ErrSessionConflict) {
		t.Fatalf("different key-set fp: expected conflict, got %v", err)
	}
	if _, err := l.Consume("s", "fp-A", "digest-2"); !errors.Is(err, orproof.ErrSessionConflict) {
		t.Fatalf("different proof digest: expected conflict, got %v", err)
	}
	if _, err := l.Consume("", "fp-A", "d"); !errors.Is(err, orproof.ErrMissingSessionID) {
		t.Fatalf("empty id: expected ErrMissingSessionID, got %v", err)
	}
}

// ---------------------------------------------------------------------------
// Expiry boundary with injected clock
// ---------------------------------------------------------------------------

func TestOrproof_ExpiredSessionCannotLoginAtBoundary(t *testing.T) {
	base := time.Unix(1_000_000, 0)
	ttl := 10 * time.Second

	cases := []struct {
		name      string
		advance   time.Duration
		wantError error
	}{
		{"one nanosecond before deadline is valid", ttl - time.Nanosecond, nil},
		{"exactly at deadline is expired", ttl, orproof.ErrSessionExpired},
		{"one second after deadline is expired", ttl + time.Second, orproof.ErrSessionExpired},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			clk := opNewFakeClock(base)
			svc := opNewServiceA(t, clk.now)
			sid := "expiry-" + tc.name
			if _, err := svc.IssueSession(sid, ttl); err != nil {
				t.Fatal(err)
			}
			clk.advance(tc.advance)
			proof := opLoginProof(t, svc, sid, orproof.HoldingFirst, 3, 5)

			state, err := svc.Login(sid, proof)
			if tc.wantError == nil {
				if err != nil {
					t.Fatalf("login before deadline failed: %v", err)
				}
				if state == nil || svc.Ledger().ConsumedCount() != 1 {
					t.Fatalf("expected consumed record, state=%+v", state)
				}
				return
			}
			if !errors.Is(err, tc.wantError) {
				t.Fatalf("Login: expected %v, got %v", tc.wantError, err)
			}
			// Rejection must not write login state.
			rec, ok := svc.Ledger().Get(sid)
			if !ok {
				t.Fatal("issued session record missing")
			}
			if rec.Phase != orproof.PhasePending || rec.ProofDigest != "" || !rec.ConsumedAt.IsZero() {
				t.Fatalf("expired login attempt mutated session into login state: %+v", rec)
			}
			if svc.Ledger().ConsumedCount() != 0 {
				t.Fatal("no session may be consumed after expiry rejection")
			}
		})
	}

	// An expired pending session can be reopened with a fresh window and then
	// completed; an already consumed id cannot be re-issued.
	t.Run("expired pending session can be reopened", func(t *testing.T) {
		clk := opNewFakeClock(base)
		svc := opNewServiceA(t, clk.now)
		sid := "reopen"
		if _, err := svc.IssueSession(sid, time.Second); err != nil {
			t.Fatal(err)
		}
		clk.advance(2 * time.Second)
		if _, err := svc.Login(sid, opLoginProof(t, svc, sid, orproof.HoldingFirst, 3, 1)); !errors.Is(err, orproof.ErrSessionExpired) {
			t.Fatalf("expected expiry, got %v", err)
		}
		if _, err := svc.IssueSession(sid, time.Hour); err != nil {
			t.Fatalf("re-issue expired pending: %v", err)
		}
		if _, err := svc.Login(sid, opLoginProof(t, svc, sid, orproof.HoldingFirst, 3, 2)); err != nil {
			t.Fatalf("login after reopen: %v", err)
		}
		if _, err := svc.IssueSession(sid, time.Hour); !errors.Is(err, orproof.ErrSessionConflict) {
			t.Fatalf("re-issue consumed session: expected conflict, got %v", err)
		}
	})
}

// ---------------------------------------------------------------------------
// Binding to another registered key set
// ---------------------------------------------------------------------------

func TestOrproof_ProofBoundToAnotherKeySetCannotLogin(t *testing.T) {
	p := orproof.MustSmallParams()
	ksA, err := orproof.NewKeySet(p, big.NewInt(8), big.NewInt(13)) // x1=3, x2=7
	if err != nil {
		t.Fatal(err)
	}
	// A' uses a different registered pair in the SAME group.
	ksA2, err := orproof.NewKeySet(p, big.NewInt(2), big.NewInt(12)) // x=1, x=10
	if err != nil {
		t.Fatal(err)
	}
	// B is a completely different group.
	pB := orproof.MustNewParams(47, 23, 2)
	ksB, err := orproof.NewKeySet(pB, big.NewInt(32), big.NewInt(27)) // 2^5, 2^11
	if err != nil {
		t.Fatal(err)
	}

	svcA := orproof.NewLoginService(ksA)
	svcA2 := orproof.NewLoginService(ksA2)
	svcB := orproof.NewLoginService(ksB)

	sid := "cross-keyset-session"
	proofA := opMustProve(t, p, ksA.Y1, ksA.Y2, sid, orproof.HoldingFirst, 3, 701)
	proofA2 := opMustProve(t, p, ksA2.Y1, ksA2.Y2, sid, orproof.HoldingSecond, 10, 702)
	proofB := opMustProve(t, pB, ksB.Y1, ksB.Y2, sid, orproof.HoldingFirst, 5, 703)

	// Proof for A presented to A' (same group, other registered keys).
	if _, err := svcA2.Login(sid, proofA); !errors.Is(err, orproof.ErrProofInvalid) {
		t.Errorf("A-proof to A' service: expected ErrProofInvalid, got %v", err)
	}
	if svcA2.Ledger().Len() != 0 {
		t.Errorf("rejected cross-key login wrote %d ledger records", svcA2.Ledger().Len())
	}
	// Proof for A' presented to A.
	if _, err := svcA.Login(sid, proofA2); !errors.Is(err, orproof.ErrProofInvalid) {
		t.Errorf("A'-proof to A service: expected ErrProofInvalid, got %v", err)
	}
	if svcA.Ledger().Len() != 0 {
		t.Errorf("rejected cross-key login wrote %d ledger records", svcA.Ledger().Len())
	}
	// Cross-group proofs in both directions are rejected (structure/range or
	// cryptographic binding), and must never reach the ledger.
	if _, err := svcA.Login(sid, proofB); !opIsProtocolRejection(err) {
		t.Errorf("B-proof to A service: expected protocol rejection, got %v", err)
	}
	if _, err := svcB.Login(sid, proofA); !opIsProtocolRejection(err) {
		t.Errorf("A-proof to B service: expected protocol rejection, got %v", err)
	}
	if svcB.Ledger().Len() != 0 || svcA.Ledger().Len() != 0 {
		t.Errorf("cross-group rejections wrote state: A=%d B=%d", svcA.Ledger().Len(), svcB.Ledger().Len())
	}

	// The genuine proof for A completes login and records A's fingerprint.
	state, err := svcA.Login(sid, proofA)
	if err != nil {
		t.Fatalf("genuine A login: %v", err)
	}
	if state.KeySetFingerprint != ksA.Fingerprint() {
		t.Fatal("recorded fingerprint differs from A key set")
	}
	if svcA.Ledger().ConsumedCount() != 1 {
		t.Fatal("genuine login should create exactly one consumed record")
	}
}

// ---------------------------------------------------------------------------
// Missing fields / illegal elements are rejected BEFORE any state write
// ---------------------------------------------------------------------------

func TestOrproof_MalformedLoginRejectedBeforeStateWrite(t *testing.T) {
	cases := []struct {
		name   string
		mutate func(*orproof.Proof)
		want   error
	}{
		{"zero-value proof", func(pr *orproof.Proof) { *pr = orproof.Proof{} }, orproof.ErrMissingField},
		{"missing T1", func(pr *orproof.Proof) { pr.Branch1.T = nil }, orproof.ErrMissingField},
		{"missing E1", func(pr *orproof.Proof) { pr.Branch1.E = nil }, orproof.ErrMissingField},
		{"missing Z1", func(pr *orproof.Proof) { pr.Branch1.Z = nil }, orproof.ErrMissingField},
		{"missing T2", func(pr *orproof.Proof) { pr.Branch2.T = nil }, orproof.ErrMissingField},
		{"missing E2", func(pr *orproof.Proof) { pr.Branch2.E = nil }, orproof.ErrMissingField},
		{"missing Z2", func(pr *orproof.Proof) { pr.Branch2.Z = nil }, orproof.ErrMissingField},
		{"T1 is zero", func(pr *orproof.Proof) { pr.Branch1.T = big.NewInt(0) }, orproof.ErrIllegalElement},
		{"T2 is non-member 22", func(pr *orproof.Proof) { pr.Branch2.T = big.NewInt(22) }, orproof.ErrIllegalElement},
		{"T1 equals modulus 23", func(pr *orproof.Proof) { pr.Branch1.T = big.NewInt(23) }, orproof.ErrIllegalElement},
		{"T2 negative", func(pr *orproof.Proof) { pr.Branch2.T = big.NewInt(-1) }, orproof.ErrIllegalElement},
		{"E1 equals order Q", func(pr *orproof.Proof) { pr.Branch1.E = big.NewInt(11) }, orproof.ErrInvalidScalar},
		{"E2 negative", func(pr *orproof.Proof) { pr.Branch2.E = big.NewInt(-2) }, orproof.ErrInvalidScalar},
		{"Z1 equals order Q", func(pr *orproof.Proof) { pr.Branch1.Z = big.NewInt(11) }, orproof.ErrInvalidScalar},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			svc := opNewServiceA(t, nil)
			pr := opLoginProof(t, svc, "malformed-session", orproof.HoldingFirst, 3, 123)
			tc.mutate(pr)

			_, err := svc.Login("malformed-session", pr)
			if !errors.Is(err, tc.want) {
				t.Fatalf("Login: expected %v, got %v", tc.want, err)
			}
			if svc.Ledger().Len() != 0 {
				t.Fatalf("rejected login wrote %d ledger records", svc.Ledger().Len())
			}
			if _, ok := svc.Ledger().Get("malformed-session"); ok {
				t.Fatal("session record must not exist after rejected login")
			}
		})
	}

	t.Run("empty session id", func(t *testing.T) {
		svc := opNewServiceA(t, nil)
		pr := opLoginProof(t, svc, "whatever", orproof.HoldingFirst, 3, 1)
		if _, err := svc.Login("", pr); !errors.Is(err, orproof.ErrMissingSessionID) {
			t.Fatalf("empty id: expected ErrMissingSessionID, got %v", err)
		}
		if svc.Ledger().Len() != 0 {
			t.Fatal("empty-id attempt wrote state")
		}
	})
	t.Run("nil proof", func(t *testing.T) {
		svc := opNewServiceA(t, nil)
		if _, err := svc.Login("nil-proof-session", nil); !errors.Is(err, orproof.ErrMissingField) {
			t.Fatalf("nil proof: expected ErrMissingField, got %v", err)
		}
		if svc.Ledger().Len() != 0 {
			t.Fatal("nil-proof attempt wrote state")
		}
	})
}

// ---------------------------------------------------------------------------
// Concurrency / interleaving
// ---------------------------------------------------------------------------

func TestOrproof_ConcurrentIdenticalLoginIsIdempotent(t *testing.T) {
	svc := opNewServiceA(t, nil)
	sid := "concurrent-identical"
	proof := opLoginProof(t, svc, sid, orproof.HoldingFirst, 3, 31337)

	const n = 32
	var wg sync.WaitGroup
	errCh := make(chan error, n)
	digestCh := make(chan string, n)
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			st, err := svc.Login(sid, proof)
			if err != nil {
				errCh <- err
				return
			}
			digestCh <- st.ProofDigest
		}()
	}
	wg.Wait()
	close(errCh)
	close(digestCh)
	for err := range errCh {
		t.Errorf("concurrent identical login error: %v", err)
	}
	wantDigest := opHexDigest(proof.Digest())
	successDigests := 0
	for d := range digestCh {
		successDigests++
		if d != wantDigest {
			t.Errorf("idempotent replay returned digest %s, want %s", d, wantDigest)
		}
	}
	if successDigests != n {
		t.Fatalf("successful concurrent logins = %d, want %d", successDigests, n)
	}
	if svc.Ledger().ConsumedCount() != 1 || svc.Ledger().Len() != 1 {
		t.Fatalf("concurrent identical logins: len=%d consumed=%d want 1/1", svc.Ledger().Len(), svc.Ledger().ConsumedCount())
	}
	rec, _ := svc.Ledger().Get(sid)
	if rec.ProofDigest != wantDigest {
		t.Fatalf("stored digest %s does not match proof digest %s", rec.ProofDigest, wantDigest)
	}
}

func TestOrproof_ConcurrentDifferentProofsSingleWinner(t *testing.T) {
	svc := opNewServiceA(t, nil)
	sid := "concurrent-different"

	const n = 16
	var wg sync.WaitGroup
	var mu sync.Mutex
	successes, conflicts, otherErrs := 0, 0, 0
	winnerDigest := ""
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			proof := opLoginProof(t, svc, sid, orproof.HoldingFirst, 3, int64(1000+i))
			st, err := svc.Login(sid, proof)
			mu.Lock()
			defer mu.Unlock()
			switch {
			case err == nil:
				successes++
				winnerDigest = st.ProofDigest
			case errors.Is(err, orproof.ErrSessionConflict):
				conflicts++
			default:
				otherErrs++
				t.Errorf("unexpected concurrent login error: %v", err)
			}
		}(i)
	}
	wg.Wait()
	if otherErrs != 0 {
		t.Fatalf("%d unexpected errors", otherErrs)
	}
	if successes != 1 {
		t.Fatalf("successes=%d conflicts=%d, want exactly 1 success", successes, conflicts)
	}
	if conflicts != n-1 {
		t.Fatalf("conflicts=%d, want %d", conflicts, n-1)
	}
	if svc.Ledger().ConsumedCount() != 1 {
		t.Fatalf("consumed count=%d want 1", svc.Ledger().ConsumedCount())
	}
	rec, ok := svc.Ledger().Get(sid)
	if !ok || rec.ProofDigest != winnerDigest {
		t.Fatalf("ledger winner digest mismatch: ok=%v rec=%+v winner=%s", ok, rec, winnerDigest)
	}
}
