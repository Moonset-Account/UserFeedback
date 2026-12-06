package envelope

import (
	"errors"
	"testing"
)

// TestHappyPathMigrationWalk drives one block through every phase and asserts
// the ordering guarantee: the new envelope only becomes the path after an
// independent re-read confirms it.
func TestHappyPathMigrationWalk(t *testing.T) {
	f := newFixture(t)
	f.begin(t)

	res, err := f.mig.Advance(f.block)
	if err != nil {
		t.Fatalf("trial advance: %v", err)
	}
	if res.Outcome != OutcomeCreated || res.State != StateCreated {
		t.Fatalf("expected created, got %s/%s", res.Outcome, res.State)
	}
	if !res.DataKeyReachable {
		t.Fatalf("trial should have found a readable path")
	}
	if len(res.WorkingEnvelopes) != 1 {
		t.Fatalf("expected 1 working envelope, got %d", len(res.WorkingEnvelopes))
	}
	if len(res.CorruptEnvelopes) != 0 {
		t.Fatalf("unexpected corrupt envelopes: %v", res.CorruptEnvelopes)
	}

	// The old envelope must still be on the path before verification.
	rec, _, _ := f.store.Load(f.block)
	if len(rec.Old) != 1 || rec.New == nil {
		t.Fatalf("after created expected 1 old + new, got old=%d new=%v", len(rec.Old), rec.New != nil)
	}

	res, err = f.mig.Advance(f.block)
	if err != nil {
		t.Fatalf("verify advance: %v", err)
	}
	if res.Outcome != OutcomeVerified || res.State != StateVerified {
		t.Fatalf("expected verified, got %s/%s", res.Outcome, res.State)
	}

	res, err = f.mig.Advance(f.block)
	if err != nil {
		t.Fatalf("retire advance: %v", err)
	}
	if res.Outcome != OutcomeRetired || res.State != StateRetired {
		t.Fatalf("expected retired, got %s/%s", res.Outcome, res.State)
	}

	// Old envelope gone, new envelope present and unwrappable to the same key.
	rec, _, _ = f.store.Load(f.block)
	if len(rec.Old) != 0 {
		t.Fatalf("retired record still has %d old envelopes", len(rec.Old))
	}
	if rec.New == nil {
		t.Fatalf("retired record lost new envelope")
	}
	key, err := f.keys.TryUnwrap(*rec.New)
	if err != nil {
		t.Fatalf("new envelope unwrap: %v", err)
	}
	equalKeys(t, key, f.dataKey, "retired new envelope")

	// Ciphertext digest is unchanged.
	if err := f.mig.VerifyCiphertextDigest(f.block, f.cipher); err != nil {
		t.Fatalf("digest changed: %v", err)
	}

	// A further advance is a no-op success.
	res, err = f.mig.Advance(f.block)
	if err != nil || res.Outcome != OutcomeAlreadyDone {
		t.Fatalf("expected already-done, got %v/%v", res.Outcome, err)
	}
}

// TestRunConverges uses the restart-friendly Run helper.
func TestRunConverges(t *testing.T) {
	f := newFixture(t)
	steps, err := f.mig.Run(f.block)
	if err == nil {
		t.Fatalf("Run before Begin should fail, got steps=%v", steps)
	}
	if !errors.Is(err, ErrUnknownBlock) {
		t.Fatalf("Run before Begin: want ErrUnknownBlock, got %v", err)
	}

	f.begin(t)
	steps, err = f.mig.Run(f.block)
	if err != nil {
		t.Fatalf("Run: %v", err)
	}
	if len(steps) != 3 {
		t.Fatalf("expected 3 steps (trial/verify/retire), got %d: %+v", len(steps), steps)
	}
	if steps[0].Outcome != OutcomeCreated ||
		steps[1].Outcome != OutcomeVerified ||
		steps[2].Outcome != OutcomeRetired {
		t.Fatalf("unexpected step order: %v", []StepOutcome{steps[0].Outcome, steps[1].Outcome, steps[2].Outcome})
	}
}

// TestBeginIdempotent ensures re-supplying the same input after progress is a
// no-op while conflicting input is rejected.
func TestBeginIdempotent(t *testing.T) {
	f := newFixture(t)
	f.begin(t)

	// Advance to Created, then re-Begin with the same input: progress kept.
	if _, err := f.mig.Advance(f.block); err != nil {
		t.Fatalf("advance: %v", err)
	}
	if err := f.mig.Begin(f.input()); err != nil {
		t.Fatalf("idempotent begin: %v", err)
	}
	rec, _, _ := f.store.Load(f.block)
	if rec.State != StateCreated {
		t.Fatalf("idempotent begin reset state to %s", rec.State)
	}

	// Conflicting digest must be rejected. Keep the ciphertext consistent with
	// the new digest so this exercises the conflict path, not the digest gate.
	bad := f.input()
	bad.Ciphertext = []byte("different ciphertext")
	bad.Digest = DigestOf(bad.Ciphertext)
	if err := f.mig.Begin(bad); !errors.Is(err, ErrInputConflict) {
		t.Fatalf("conflicting digest: want ErrInputConflict, got %v", err)
	}

	// Conflicting new master must be rejected.
	bad = f.input()
	bad.NewMaster = "master-other"
	if err := f.mig.Begin(bad); !errors.Is(err, ErrInputConflict) {
		t.Fatalf("conflicting new master: want ErrInputConflict, got %v", err)
	}
}

// TestBeginValidatesInput exercises the input validator.
func TestBeginValidatesInput(t *testing.T) {
	f := newFixture(t)
	base := f.input()

	cases := []struct {
		name string
		mut  func(*Input)
	}{
		{"empty block", func(in *Input) { in.BlockID = "" }},
		{"empty data key", func(in *Input) { in.DataKeyID = "" }},
		{"same master", func(in *Input) { in.NewMaster = in.OldMaster }},
		{"no old envelopes", func(in *Input) { in.OldEnvelopes = nil }},
		{"wrong data key on envelope", func(in *Input) { in.OldEnvelopes[0].DataKeyID = "dk-x" }},
		{"wrong master on envelope", func(in *Input) { in.OldEnvelopes[0].MasterKeyID = "master-x" }},
		{"ciphertext digest mismatch", func(in *Input) { in.Ciphertext = []byte("wrong bytes") }},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			in := base
			in.OldEnvelopes = cloneEnvelopes(base.OldEnvelopes)
			tc.mut(&in)
			err := f.mig.Begin(in)
			if err == nil {
				t.Fatalf("%s: expected error", tc.name)
			}
		})
	}
}
