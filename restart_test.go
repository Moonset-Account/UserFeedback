package envelope

import (
	"errors"
	"testing"
)

// TestRestartAfterEachPersistedStep simulates a crash after every persisted
// phase: a brand-new Migrator (fresh process, same store) must continue to a
// retired block, and the ciphertext digest must stay unchanged throughout.
func TestRestartAfterEachPersistedStep(t *testing.T) {
	cases := []struct {
		name  string
		setup func(t *testing.T, f *fixture)
	}{
		{"after Begin", func(t *testing.T, f *fixture) {}},
		{"after Created", func(t *testing.T, f *fixture) {
			if _, err := f.mig.Advance(f.block); err != nil {
				t.Fatalf("prepare created: %v", err)
			}
		}},
		{"after Verified", func(t *testing.T, f *fixture) {
			for i := 0; i < 2; i++ {
				if _, err := f.mig.Advance(f.block); err != nil {
					t.Fatalf("prepare step %d: %v", i, err)
				}
			}
		}},
	}

	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			f := newFixture(t)
			if err := f.mig.Begin(f.input()); err != nil {
				t.Fatalf("begin: %v", err)
			}
			c.setup(t, f)

			// "Restart": new Migrator, same store, same key module.
			restarted := New(f.keys, f.store)
			steps, err := restarted.Run(f.block)
			if err != nil {
				t.Fatalf("resume Run: %v", err)
			}
			if len(steps) == 0 {
				t.Fatalf("resume produced no steps")
			}
			last := steps[len(steps)-1]
			if last.State != StateRetired {
				t.Fatalf("resume ended in %s, want retired", last.State)
			}

			rec, _, _ := f.store.Load(f.block)
			if rec.State != StateRetired || len(rec.Old) != 0 {
				t.Fatalf("final record state=%s old=%d", rec.State, len(rec.Old))
			}
			if rec.Digest != f.digest {
				t.Fatalf("digest drifted across restart: %x != %x", rec.Digest[:6], f.digest[:6])
			}
			if err := restarted.VerifyCiphertextDigest(f.block, f.cipher); err != nil {
				t.Fatalf("ciphertext digest check: %v", err)
			}
			key, err := f.keys.TryUnwrap(*rec.New)
			if err != nil {
				t.Fatalf("final new envelope unwrap: %v", err)
			}
			equalKeys(t, key, f.dataKey, "post-restart key")
		})
	}
}

// TestResumeFromCreatedUsesPersistedFingerprint ensures verification after a
// restart does not depend on the old envelopes still being readable: we
// remove the old master entirely and the persisted fingerprint still lets the
// new envelope verify.
func TestResumeFromCreatedUsesPersistedFingerprint(t *testing.T) {
	f := newFixture(t)
	if err := f.mig.Begin(f.input()); err != nil {
		t.Fatalf("begin: %v", err)
	}
	if _, err := f.mig.Advance(f.block); err != nil {
		t.Fatalf("trial: %v", err)
	}
	// Old master goes away (simulating a partially-completed cutover).
	f.keys.RemoveMaster(oldMaster)

	restarted := New(f.keys, f.store)
	steps, err := restarted.Run(f.block)
	if err != nil {
		t.Fatalf("resume with old master gone: %v", err)
	}
	last := steps[len(steps)-1]
	if last.State != StateRetired {
		t.Fatalf("expected retired, got %s", last.State)
	}
	rec, _, _ := f.store.Load(f.block)
	if rec.Digest != f.digest {
		t.Fatalf("digest drifted")
	}
}

// TestVerificationFailureRetainsOldEnvelopes: if the independent re-read of
// the new envelope cannot reproduce the key, retirement must be refused and
// the old envelopes kept.
func TestVerificationFailureRetainsOldEnvelopes(t *testing.T) {
	f := newFixture(t)
	if err := f.mig.Begin(f.input()); err != nil {
		t.Fatalf("begin: %v", err)
	}
	if _, err := f.mig.Advance(f.block); err != nil {
		t.Fatalf("trial: %v", err)
	}
	rec, _, _ := f.store.Load(f.block)
	if rec.New == nil {
		t.Fatalf("no new envelope to corrupt")
	}
	// Damage the new envelope between creation and verification.
	f.keys.CorruptEnvelope(rec.New.ID)

	res, err := f.mig.Advance(f.block)
	if !errors.Is(err, ErrVerification) {
		t.Fatalf("expected ErrVerification, got %v", err)
	}
	if res.Outcome != OutcomeVerifyFailed {
		t.Fatalf("expected verify-failed, got %s", res.Outcome)
	}
	rec, _, _ = f.store.Load(f.block)
	if rec.State != StateCreated {
		t.Fatalf("record must stay in created, got %s", rec.State)
	}
	if len(rec.Old) != 1 {
		t.Fatalf("old envelopes must be retained, have %d", len(rec.Old))
	}
	// The old path still works.
	key, err := f.keys.TryUnwrap(rec.Old[0])
	if err != nil {
		t.Fatalf("old envelope should still unwrap: %v", err)
	}
	equalKeys(t, key, f.dataKey, "retained old envelope")

	// Regenerate a healthy new envelope, then the migration completes.
	if err := f.mig.RegenerateNewEnvelope(f.block); err != nil {
		t.Fatalf("regenerate: %v", err)
	}
	steps, err := f.mig.Run(f.block)
	if err != nil {
		t.Fatalf("run after regenerate: %v", err)
	}
	if steps[len(steps)-1].State != StateRetired {
		t.Fatalf("expected retired after regenerate, got %s", steps[len(steps)-1].State)
	}
}

// TestDigestMismatchDetectedAfterMigration proves the ciphertext invariant is
// enforced even on a retired block: a mutated ciphertext is rejected.
func TestDigestMismatchDetectedAfterMigration(t *testing.T) {
	f := newFixture(t)
	if _, err := f.mig.Run(f.block); !errors.Is(err, ErrUnknownBlock) {
		t.Fatalf("Run before Begin: want ErrUnknownBlock, got %v", err)
	}
	f.begin(t)
	if _, err := f.mig.Run(f.block); err != nil {
		t.Fatalf("run: %v", err)
	}
	tampered := append([]byte(nil), f.cipher...)
	tampered[0] ^= 0xff
	if err := f.mig.VerifyCiphertextDigest(f.block, tampered); !errors.Is(err, ErrDigestMismatch) {
		t.Fatalf("tampered ciphertext: want ErrDigestMismatch, got %v", err)
	}
	if err := f.mig.VerifyCiphertextDigest(f.block, f.cipher); err != nil {
		t.Fatalf("original ciphertext should verify: %v", err)
	}
}

// TestWrapFailureDoesNotAdvance: a failing wrap leaves the record in StateNew
// so a retry can succeed without having created a half-record.
func TestWrapFailureDoesNotAdvance(t *testing.T) {
	f := newFixture(t)
	f.begin(t)
	f.keys.FailNextWrap()
	res, err := f.mig.Advance(f.block)
	if err == nil {
		t.Fatalf("expected wrap failure, got %+v", res)
	}
	if !res.DataKeyReachable {
		t.Fatalf("data key was reachable before wrap failed; should still report reachable")
	}
	rec, _, _ := f.store.Load(f.block)
	if rec.State != StateNew || rec.New != nil {
		t.Fatalf("failed wrap must not advance/leave new envelope, state=%s new=%v", rec.State, rec.New != nil)
	}
	// Retry succeeds.
	res, err = f.mig.Advance(f.block)
	if err != nil || res.State != StateCreated {
		t.Fatalf("retry: %v/%s", err, res.State)
	}
}
