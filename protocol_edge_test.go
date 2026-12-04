package shufflecred_test

import (
	"crypto/ed25519"
	"errors"
	"math/big"
	"strings"
	"testing"

	sc "shufflecred"
)

// TestChallengeAuthentication verifies that challenges must carry a valid
// Ed25519 signature from the configured challenger key and that any
// tampering with the signed content invalidates them.
func TestChallengeAuthentication(t *testing.T) {
	cd := buildChain(t, p101, 4, 11)
	privA, pubA := newChallengerKey(t)
	privB, _ := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p101, cd, pubA)

	reg, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}

	// Challenge signed by a different challenger key.
	wrongKey := makeChallenge(t, privB, testBatchID, reg.RoundID, reg.Commitment, sc.SideInputMiddle, nil)
	if sc.VerifyChallengeSignature(pubA, wrongKey) {
		t.Fatal("signature from another key must not verify")
	}
	if _, err := acc.AcceptChallenge(wrongKey); !errors.Is(err, sc.ErrBadChallengeSignature) {
		t.Fatalf("expected ErrBadChallengeSignature, got %v", err)
	}

	// A properly signed challenge for this round.
	good := makeChallenge(t, privA, testBatchID, reg.RoundID, reg.Commitment, sc.SideInputMiddle, nil)
	if !sc.VerifyChallengeSignature(pubA, good) {
		t.Fatal("properly signed challenge should verify")
	}
	if _, err := acc.AcceptChallenge(good); err != nil {
		t.Fatalf("accept good challenge: %v", err)
	}

	// Tamper with the side after signing: signature no longer matches.
	tamperedSide := *good
	tamperedSide.Side = sc.SideMiddleOutput
	if sc.VerifyChallengeSignature(pubA, &tamperedSide) {
		t.Fatal("tampered side must break signature")
	}

	// Tamper with the commitment after signing.
	tamperedCommit := *good
	tamperedCommit.Commitment = strings.Repeat("00", 32)
	if sc.VerifyChallengeSignature(pubA, &tamperedCommit) {
		t.Fatal("tampered commitment must break signature")
	}

	// Signature helpers reject weak inputs.
	if err := sc.SignChallenge(privA, &sc.Challenge{
		BatchID: "b", RoundID: "r", Commitment: "c", Side: sc.SideInputMiddle, Nonce: make([]byte, 4),
	}); err == nil {
		t.Fatal("short nonce must be rejected at signing time")
	}
	if err := sc.SignChallenge(nil, good); err == nil {
		t.Fatal("nil private key must be rejected")
	}
}

// TestChallengeBindingAndReplay covers batch/round/commitment/nonce binding
// and the registration-before-challenge ordering rule.
func TestChallengeBindingAndReplay(t *testing.T) {
	cd := buildChain(t, p101, 4, 22)
	priv, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p101, cd, pub)

	// Opening before any registration/round exists.
	_, err := acc.SubmitOpening("round-99", cd.honestOpening(sc.SideInputMiddle))
	if !errors.Is(err, sc.ErrRoundNotFound) {
		t.Fatalf("expected ErrRoundNotFound, got %v", err)
	}

	reg1, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}

	// Opening before the challenge is accepted.
	_, err = acc.SubmitOpening(reg1.RoundID, cd.honestOpening(sc.SideInputMiddle))
	if !errors.Is(err, sc.ErrChallengeNotAccepted) {
		t.Fatalf("expected ErrChallengeNotAccepted, got %v", err)
	}

	// Challenge bound to a different batch identifier.
	otherBatch := makeChallenge(t, priv, "some-other-batch", reg1.RoundID, reg1.Commitment,
		sc.SideInputMiddle, nil)
	if _, err := acc.AcceptChallenge(otherBatch); !errors.Is(err, sc.ErrBatchMismatch) {
		t.Fatalf("expected ErrBatchMismatch, got %v", err)
	}

	// Challenge bound to a commitment that was never registered.
	fakeCommit := makeChallenge(t, priv, testBatchID, reg1.RoundID, strings.Repeat("a", 64),
		sc.SideInputMiddle, nil)
	if _, err := acc.AcceptChallenge(fakeCommit); !errors.Is(err, sc.ErrCommitmentMismatch) {
		t.Fatalf("expected ErrCommitmentMismatch, got %v", err)
	}

	// Valid challenge consumes a nonce and binds the round.
	nonce := randomNonce(t)
	ch1 := makeChallenge(t, priv, testBatchID, reg1.RoundID, reg1.Commitment,
		sc.SideInputMiddle, nonce)
	if _, err := acc.AcceptChallenge(ch1); err != nil {
		t.Fatalf("accept ch1: %v", err)
	}

	// Re-accepting the same challenge on the same round is rejected.
	if _, err := acc.AcceptChallenge(ch1); !errors.Is(err, sc.ErrChallengeAlreadyAccepted) {
		t.Fatalf("expected ErrChallengeAlreadyAccepted, got %v", err)
	}

	// A second round reusing the same nonce is a replay.
	reg2, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	chReplay := makeChallenge(t, priv, testBatchID, reg2.RoundID, reg2.Commitment,
		sc.SideMiddleOutput, nonce)
	if _, err := acc.AcceptChallenge(chReplay); !errors.Is(err, sc.ErrChallengeReplay) {
		t.Fatalf("expected ErrChallengeReplay, got %v", err)
	}
}

// TestBijectionRequirement is a table of malformed permutations. Every bad
// opening must yield Bijection=false / Accepted=false with a stable code.
func TestBijectionRequirement(t *testing.T) {
	p := p101
	n := 4
	src := make([]sc.Ciphertext, n)
	for i := 0; i < n; i++ {
		c, err := sc.EncryptCiphertext(p, big.NewInt(int64(10+i)), big.NewInt(int64(3+i)))
		if err != nil {
			t.Fatal(err)
		}
		src[i] = c
	}
	honestPerm := []int{1, 0, 3, 2}
	honestRands := []*big.Int{big.NewInt(10), big.NewInt(20), big.NewInt(30), big.NewInt(40)}
	dst, err := sc.BuildShuffle(p, src, honestPerm, honestRands)
	if err != nil {
		t.Fatal(err)
	}

	good := sc.CheckLeg(p, src, dst, sc.Opening{Side: sc.SideInputMiddle, Perm: honestPerm, Rands: honestRands})
	if !good.Valid || !good.Bijection || good.PositionsChecked != n {
		t.Fatalf("honest leg should pass: %+v failures=%+v", good, good.Failures)
	}

	badCases := []struct {
		name string
		perm []int
		code string
	}{
		{"permutation too short", []int{0, 1, 2}, sc.CodePermLength},
		{"permutation too long", []int{0, 1, 2, 3, 0}, sc.CodePermLength},
		{"negative index", []int{-1, 1, 2, 3}, sc.CodePermOutOfRange},
		{"index at n", []int{4, 0, 1, 2}, sc.CodePermOutOfRange},
		{"duplicate zero", []int{0, 0, 2, 3}, sc.CodePermDuplicate},
		{"duplicate middle", []int{0, 1, 1, 3}, sc.CodePermDuplicate},
		{"duplicate tail", []int{0, 1, 2, 2}, sc.CodePermDuplicate},
		{"missing one", []int{0, 0, 1, 1}, sc.CodePermDuplicate},
	}
	for _, tc := range badCases {
		t.Run(tc.name, func(t *testing.T) {
			rands := honestRands
			if len(tc.perm) == n {
				rands = honestRands
			} else {
				rands = make([]*big.Int, len(tc.perm))
				for i := range rands {
					rands[i] = big.NewInt(int64(i + 1))
				}
			}
			rep := sc.CheckLeg(p, src, dst, sc.Opening{
				Side: sc.SideInputMiddle, Perm: tc.perm, Rands: rands,
			})
			if rep.Valid {
				t.Fatalf("bad permutation %v must not validate", tc.perm)
			}
			if tc.code != sc.CodePermLength && rep.Bijection {
				t.Fatalf("expected Bijection=false for %v", tc.perm)
			}
			if rep.FirstCode() != tc.code {
				t.Fatalf("expected first code %s, got %s (failures=%+v)", tc.code, rep.FirstCode(), rep.Failures)
			}
		})
	}

	// A bijection with algebraically wrong randomness is a position failure,
	// not a bijection failure.
	wrongRand := append([]*big.Int(nil), honestRands...)
	wrongRand[2] = big.NewInt(31)
	rep := sc.CheckLeg(p, src, dst, sc.Opening{Side: sc.SideInputMiddle, Perm: honestPerm, Rands: wrongRand})
	if rep.Valid || rep.Bijection != true {
		t.Fatalf("bijection should still hold but equations fail: %+v", rep)
	}
	var foundAtPosition2 bool
	for _, f := range rep.Failures {
		if f.Position == 2 && (f.Code == sc.CodeComponentAMismatch || f.Code == sc.CodeComponentBMismatch) {
			foundAtPosition2 = true
		}
	}
	if !foundAtPosition2 {
		t.Fatalf("expected component mismatch at position 2, got %+v", rep.Failures)
	}
}

// TestEqualValuedCiphertextsPositionAccounting exercises the explicit
// requirement that identical ciphertext values are still accounted by
// position: duplicates must not collapse the check, every position is
// evaluated against the claimed index mapping, and a tampered position is
// reported with its index.
func TestEqualValuedCiphertextsPositionAccounting(t *testing.T) {
	p := p101
	c0, err := sc.EncryptCiphertext(p, big.NewInt(42), big.NewInt(7))
	if err != nil {
		t.Fatal(err)
	}
	c2, err := sc.EncryptCiphertext(p, big.NewInt(77), big.NewInt(13))
	if err != nil {
		t.Fatal(err)
	}
	// Positions 0 and 1 hold byte-identical ciphertexts.
	src := []sc.Ciphertext{c0, c0, c2}
	perm := []int{1, 0, 2} // swap the two equal-valued positions
	rands := []*big.Int{big.NewInt(11), big.NewInt(22), big.NewInt(33)}
	dst, err := sc.BuildShuffle(p, src, perm, rands)
	if err != nil {
		t.Fatal(err)
	}

	rep := sc.CheckLeg(p, src, dst, sc.Opening{Side: sc.SideInputMiddle, Perm: perm, Rands: rands})
	if !rep.Valid || !rep.Bijection || rep.PositionsChecked != 3 {
		t.Fatalf("duplicate-valued batch must verify position-wise: %+v", rep)
	}

	// Tamper only the exponent used at output position 1.
	badRands := append([]*big.Int(nil), rands...)
	badRands[1] = big.NewInt(23)
	bad := sc.CheckLeg(p, src, dst, sc.Opening{Side: sc.SideInputMiddle, Perm: perm, Rands: badRands})
	if bad.Valid {
		t.Fatal("tampered exponent must fail")
	}
	positions := map[int]string{}
	for _, f := range bad.Failures {
		positions[f.Position] = f.Code
	}
	if _, ok := positions[1]; !ok {
		t.Fatalf("failure must be attributed to position 1, got %+v", bad.Failures)
	}
	if _, ok := positions[0]; ok {
		t.Fatalf("position 0 must remain correct, got failures %+v", bad.Failures)
	}
	if _, ok := positions[2]; ok {
		t.Fatalf("position 2 must remain correct, got failures %+v", bad.Failures)
	}

	// The positional bijection itself is index-based even when values equal:
	// claiming the duplicate mapping twice is still a non-bijection.
	dupPerm := []int{0, 0, 2}
	dupRep := sc.CheckLeg(p, src, dst, sc.Opening{Side: sc.SideInputMiddle, Perm: dupPerm, Rands: rands})
	if dupRep.Valid || dupRep.Bijection {
		t.Fatal("duplicated index in permutation must be rejected despite equal ciphertext values")
	}
}

// TestRetryPinsSameSide is the "same intermediate commitment across retries
// can only reveal the same side" invariant at the round level.
func TestRetryPinsSameSide(t *testing.T) {
	cd := buildChain(t, p23, 4, 303)
	priv, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p23, cd, pub)

	reg, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	chL := makeChallenge(t, priv, testBatchID, reg.RoundID, reg.Commitment, sc.SideInputMiddle, nil)
	if _, err := acc.AcceptChallenge(chL); err != nil {
		t.Fatal(err)
	}

	// First attempt fails algebraically (tampered exponent).
	badOp := cd.honestOpening(sc.SideInputMiddle)
	badOp.Rands = append([]*big.Int(nil), cd.RandL...)
	badOp.Rands[0] = new(big.Int).Add(badOp.Rands[0], big.NewInt(1))
	concl, err := acc.SubmitOpening(reg.RoundID, badOp)
	if err != nil {
		t.Fatalf("verification rejection is a conclusion, not an error: %v", err)
	}
	if concl.Accepted || concl.Code == sc.CodeOK {
		t.Fatalf("tampered opening should be rejected: %+v", concl)
	}

	// A retry must not switch to the other side, even with a genuinely
	// valid opening for that other leg.
	opposite := cd.honestOpening(sc.SideMiddleOutput)
	if _, err := acc.SubmitOpening(reg.RoundID, opposite); !errors.Is(err, sc.ErrSideMismatch) {
		t.Fatalf("cross-side retry must fail with ErrSideMismatch, got %v", err)
	}

	// Explicit retry returns the pinned side.
	info, err := acc.RetryRound(reg.RoundID)
	if err != nil {
		t.Fatalf("RetryRound: %v", err)
	}
	if info.Side != sc.SideInputMiddle || info.State != "challenged" || info.Attempts != 1 {
		t.Fatalf("retry info wrong: %+v", info)
	}

	// Honest same-side opening now passes on attempt 2.
	good, err := acc.SubmitOpening(reg.RoundID, cd.honestOpening(sc.SideInputMiddle))
	if err != nil {
		t.Fatal(err)
	}
	if !good.Accepted || good.Attempt != 2 {
		t.Fatalf("retry honest opening should pass on attempt 2: %+v", good)
	}

	// A completed round cannot be retried or resubmitted.
	if _, err := acc.RetryRound(reg.RoundID); !errors.Is(err, sc.ErrRoundCompleted) {
		t.Fatalf("retry completed round: expected ErrRoundCompleted, got %v", err)
	}
	if _, err := acc.SubmitOpening(reg.RoundID, cd.honestOpening(sc.SideInputMiddle)); !errors.Is(err, sc.ErrRoundCompleted) {
		t.Fatalf("resubmit completed round: expected ErrRoundCompleted, got %v", err)
	}

	// The other side still needs its own round to confirm the batch.
	conclR := runHonestRound(t, acc, priv, testBatchID, sc.SideMiddleOutput, cd)
	if !conclR.Accepted {
		t.Fatalf("R round should pass: %+v", conclR)
	}
	if _, err := acc.Confirm(); err != nil {
		t.Fatalf("batch should confirm after both sides: %v", err)
	}
}

// TestSameCommitmentAcrossRoundsAllowsBothSides documents that the SAME
// registered intermediate commitment is audited by two distinct
// authenticated rounds, one per side; the side pin applies per round/retry.
func TestSameCommitmentAcrossRoundsAllowsBothSides(t *testing.T) {
	cd := buildChain(t, p101, 5, 404)
	priv, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p101, cd, pub)

	regL, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	regR, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	if regL.Commitment != regR.Commitment {
		t.Fatal("unchanged intermediate list must register the same commitment")
	}
	if regL.Commitment != sc.DigestCiphertextsHex(cd.Middle) {
		t.Fatal("commitment mismatch with canonical digest")
	}

	// Drive the two pre-registered rounds explicitly with their own challenges.
	chL := makeChallenge(t, priv, testBatchID, regL.RoundID, regL.Commitment, sc.SideInputMiddle, nil)
	if _, err := acc.AcceptChallenge(chL); err != nil {
		t.Fatal(err)
	}
	cL2, err := acc.SubmitOpening(regL.RoundID, cd.honestOpening(sc.SideInputMiddle))
	if err != nil {
		t.Fatal(err)
	}
	if !cL2.Accepted {
		t.Fatalf("regL L opening rejected: %+v", cL2)
	}

	chR := makeChallenge(t, priv, testBatchID, regR.RoundID, regR.Commitment, sc.SideMiddleOutput, nil)
	if _, err := acc.AcceptChallenge(chR); err != nil {
		t.Fatal(err)
	}
	cR2, err := acc.SubmitOpening(regR.RoundID, cd.honestOpening(sc.SideMiddleOutput))
	if err != nil {
		t.Fatal(err)
	}
	if !cR2.Accepted {
		t.Fatalf("regR R opening rejected: %+v", cR2)
	}

	st := acc.Status()
	if !st.Confirmed {
		t.Fatalf("both sides witnessed against same commitment should confirm: %+v", st)
	}
}

// TestContentReplacementInvalidatesOriginalChallenge checks both the
// cross-acceptor replay (new content -> new digest -> old signed challenge
// fails binding) and the in-acceptor generation invalidation.
func TestContentReplacementInvalidatesOriginalChallenge(t *testing.T) {
	cd := buildChain(t, p101, 4, 505)
	priv, pub := newChallengerKey(t)

	// Original batch acceptor and its authenticated challenge for D1.
	acc1 := newTestAcceptor(t, testBatchID, p101, cd, pub)
	reg1, err := acc1.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	oldChallenge := makeChallenge(t, priv, testBatchID, reg1.RoundID, reg1.Commitment,
		sc.SideInputMiddle, randomNonce(t))
	if !sc.VerifyChallengeSignature(pub, oldChallenge) {
		t.Fatal("old challenge itself is correctly signed")
	}
	if _, err := acc1.AcceptChallenge(oldChallenge); err != nil {
		t.Fatalf("original challenge should be accepted before replacement: %v", err)
	}

	// Replace one intermediate ciphertext component (batch content change).
	replaced := cloneCipherList(cd.Middle)
	replaced[0].B = new(big.Int).Add(replaced[0].B, big.NewInt(1))
	if replaced[0].B.Cmp(p101.P) == 0 {
		replaced[0].B = big.NewInt(1)
	}
	newCommit, err := acc1.ReplaceMiddle(replaced)
	if err != nil {
		t.Fatal(err)
	}
	if newCommit == reg1.Commitment {
		t.Fatal("content replacement must change the intermediate commitment")
	}

	// The old round/challenge is now stale: submission and re-accept fail.
	if _, err := acc1.SubmitOpening(reg1.RoundID, cd.honestOpening(sc.SideInputMiddle)); !errors.Is(err, sc.ErrRoundStale) {
		t.Fatalf("old opening after replacement: expected ErrRoundStale, got %v", err)
	}
	if _, err := acc1.AcceptChallenge(oldChallenge); !errors.Is(err, sc.ErrRoundStale) {
		t.Fatalf("old challenge re-accept after replacement: expected ErrRoundStale, got %v", err)
	}
	if st := acc1.Status(); st.Confirmed || len(st.Witnessed) != 0 {
		t.Fatalf("replacement must clear coverage: %+v", st)
	}

	// A new round registers the new digest and works with new challenges.
	regNew, err := acc1.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	if regNew.Commitment != newCommit {
		t.Fatal("new round must register the replacement digest")
	}

	// Cross-acceptor replay: a fresh acceptor holding the replaced content
	// rejects the original signed challenge at commitment binding even
	// though its signature is valid.
	cd2 := &chainData{N: cd.N, Input: cd.Input, Middle: replaced, Output: cd.Output}
	acc2 := newTestAcceptor(t, testBatchID, p101, cd2, pub)
	reg2, err := acc2.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	if reg2.Commitment == oldChallenge.Commitment {
		t.Fatal("replaced content must produce a different commitment on the new acceptor")
	}
	_, err = acc2.AcceptChallenge(oldChallenge)
	if !errors.Is(err, sc.ErrCommitmentMismatch) {
		t.Fatalf("replayed original challenge against replaced batch: expected ErrCommitmentMismatch, got %v", err)
	}
}

// TestConfirmCoverageRules verifies whole-batch confirmation requires every
// required side, and that a deployments may configure a subset.
func TestConfirmCoverageRules(t *testing.T) {
	cd := buildChain(t, p101, 4, 606)
	priv, pub := newChallengerKey(t)

	// Default strict: only L witnessed -> Confirm refuses.
	acc := newTestAcceptor(t, testBatchID, p101, cd, pub)
	cL := runHonestRound(t, acc, priv, testBatchID, sc.SideInputMiddle, cd)
	if !cL.Accepted {
		t.Fatal(cL.Message)
	}
	if _, err := acc.Confirm(); !errors.Is(err, sc.ErrIncomplete) {
		t.Fatalf("Confirm with only L must wrap ErrIncomplete, got %v", err)
	}
	if acc.Receipt() != nil {
		t.Fatal("no receipt may be issued before full coverage")
	}
	st := acc.Status()
	if st.Confirmed || len(st.MissingSides) != 1 || st.MissingSides[0] != sc.SideMiddleOutput {
		t.Fatalf("unexpected status: %+v", st)
	}

	// Witness R -> confirmed.
	cR := runHonestRound(t, acc, priv, testBatchID, sc.SideMiddleOutput, cd)
	if !cR.Accepted {
		t.Fatal(cR.Message)
	}
	receipt, err := acc.Confirm()
	if err != nil {
		t.Fatalf("Confirm after both sides: %v", err)
	}
	if !receipt.Confirmed || len(receipt.RequiredSides) != 2 {
		t.Fatalf("receipt should require both sides: %+v", receipt)
	}

	// Configured single-side requirement confirms after one witness.
	accLite := newTestAcceptor(t, "lite-batch", p101, cd, pub, sc.SideInputMiddle)
	cLite := runHonestRound(t, accLite, priv, "lite-batch", sc.SideInputMiddle, cd)
	if !cLite.Accepted {
		t.Fatal(cLite.Message)
	}
	liteReceipt, err := accLite.Confirm()
	if err != nil {
		t.Fatalf("single-side config should confirm: %v", err)
	}
	if len(liteReceipt.RequiredSides) != 1 || liteReceipt.RequiredSides[0] != sc.SideInputMiddle.Code() {
		t.Fatalf("lite receipt required sides wrong: %+v", liteReceipt.RequiredSides)
	}

	// Invalid configuration rejected.
	if _, err := sc.NewAcceptor(sc.Config{BatchID: "x", Params: p101,
		Input: cd.Input, Middle: cd.Middle, Output: cd.Output,
		ChallengerKey: pub, RequiredSides: []sc.Side{sc.SideUnknown}}); err == nil {
		t.Fatal("unknown required side must be rejected")
	}
	if _, err := sc.NewAcceptor(sc.Config{BatchID: "", Params: p101,
		Input: cd.Input, Middle: cd.Middle, Output: cd.Output, ChallengerKey: pub}); err == nil {
		t.Fatal("empty batch id must be rejected")
	}
	if _, err := sc.NewAcceptor(sc.Config{BatchID: "x", Params: p101,
		Input: cd.Input, Middle: cd.Middle, Output: cd.Output,
		ChallengerKey: ed25519.PublicKey(make([]byte, ed25519.PublicKeySize-1))}); err == nil {
		t.Fatal("wrong-size challenger key must be rejected")
	}
}

// TestInterleavedRounds drives two rounds whose challenges are both accepted
// before either opening is submitted, and completes the R round first.
func TestInterleavedRounds(t *testing.T) {
	cd := buildChain(t, p101, 5, 707)
	priv, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p101, cd, pub)

	regL, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	chL := makeChallenge(t, priv, testBatchID, regL.RoundID, regL.Commitment, sc.SideInputMiddle, nil)
	if _, err := acc.AcceptChallenge(chL); err != nil {
		t.Fatal(err)
	}

	regR, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	chR := makeChallenge(t, priv, testBatchID, regR.RoundID, regR.Commitment, sc.SideMiddleOutput, nil)
	if _, err := acc.AcceptChallenge(chR); err != nil {
		t.Fatal(err)
	}

	// Complete the second round first (out-of-order completion).
	cR, err := acc.SubmitOpening(regR.RoundID, cd.honestOpening(sc.SideMiddleOutput))
	if err != nil {
		t.Fatal(err)
	}
	if !cR.Accepted {
		t.Fatalf("interleaved R failed: %+v", cR)
	}
	if st := acc.Status(); st.Confirmed {
		t.Fatal("batch must not confirm until L is also witnessed")
	}

	cL, err := acc.SubmitOpening(regL.RoundID, cd.honestOpening(sc.SideInputMiddle))
	if err != nil {
		t.Fatal(err)
	}
	if !cL.Accepted {
		t.Fatalf("interleaved L failed: %+v", cL)
	}

	receipt, err := acc.Confirm()
	if err != nil {
		t.Fatalf("confirm after interleaving: %v", err)
	}
	if err := receipt.Verify(); err != nil {
		t.Fatal(err)
	}
	// Receipt rounds keep registration (chronological) order.
	if receipt.Rounds[0].RoundID != regL.RoundID || receipt.Rounds[1].RoundID != regR.RoundID {
		t.Fatalf("receipt round order wrong: %+v", receipt.Rounds)
	}
	// Attempt log records actual submission (completion) order.
	reports := acc.Reports()
	if reports[0].RoundID != regR.RoundID || reports[1].RoundID != regL.RoundID {
		t.Fatalf("attempt log order should be completion order: %s then %s",
			reports[0].RoundID, reports[1].RoundID)
	}

	// Cross-batch challenge isolation on a second acceptor.
	cd2 := buildChain(t, p23, 3, 808)
	acc2 := newTestAcceptor(t, "batch-two", p23, cd2, pub)
	reg2, err := acc2.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	cross := makeChallenge(t, priv, testBatchID, reg2.RoundID, reg2.Commitment, sc.SideInputMiddle, nil)
	if _, err := acc2.AcceptChallenge(cross); !errors.Is(err, sc.ErrBatchMismatch) {
		t.Fatalf("cross-batch challenge must be rejected: %v", err)
	}
	ok := makeChallenge(t, priv, "batch-two", reg2.RoundID, reg2.Commitment, sc.SideInputMiddle, nil)
	if _, err := acc2.AcceptChallenge(ok); err != nil {
		t.Fatalf("same-batch challenge should work: %v", err)
	}
}

// TestEmptyAndSingleItemBatches covers the smallest boundary sizes.
func TestEmptyAndSingleItemBatches(t *testing.T) {
	// Empty batch: empty permutations are vacuous bijections and both sides
	// collect witnesses, so the empty batch confirms with N=0.
	priv, pub := newChallengerKey(t)
	empty := []sc.Ciphertext{}
	cdEmpty := &chainData{N: 0, Input: empty, Middle: empty, Output: empty,
		PermL: []int{}, RandL: []*big.Int{}, PermR: []int{}, RandR: []*big.Int{}}
	accEmpty := newTestAcceptor(t, "empty-batch", p23, cdEmpty, pub)
	cL := runHonestRound(t, accEmpty, priv, "empty-batch", sc.SideInputMiddle, cdEmpty)
	cR := runHonestRound(t, accEmpty, priv, "empty-batch", sc.SideMiddleOutput, cdEmpty)
	if !cL.Accepted || cL.PositionsChecked != 0 || !cL.Bijection {
		t.Fatalf("empty L conclusion wrong: %+v", cL)
	}
	if !cR.Accepted {
		t.Fatalf("empty R conclusion wrong: %+v", cR)
	}
	receipt, err := accEmpty.Confirm()
	if err != nil {
		t.Fatalf("empty batch should confirm: %v", err)
	}
	if receipt.N != 0 || !receipt.Confirmed {
		t.Fatalf("empty receipt wrong: %+v", receipt)
	}
	raw, _ := receipt.JSON()
	if !strings.Contains(string(raw), `"n": 0`) {
		t.Fatalf("empty receipt JSON should contain n=0: %s", raw)
	}

	// Single item: the only bijection is [0]; chain preserves the message.
	cdOne := buildChain(t, p23, 1, 909)
	accOne := newTestAcceptor(t, "one-batch", p23, cdOne, pub)
	c1L := runHonestRound(t, accOne, priv, "one-batch", sc.SideInputMiddle, cdOne)
	c1R := runHonestRound(t, accOne, priv, "one-batch", sc.SideMiddleOutput, cdOne)
	if !c1L.Accepted || !c1R.Accepted {
		t.Fatalf("single-item rounds should pass: %+v %+v", c1L, c1R)
	}
	oneReceipt, err := accOne.Confirm()
	if err != nil {
		t.Fatal(err)
	}
	if oneReceipt.N != 1 {
		t.Fatalf("single receipt N=%d", oneReceipt.N)
	}
	m, err := sc.DecryptCiphertext(p23, big.NewInt(3), cdOne.Output[0])
	if err != nil {
		t.Fatal(err)
	}
	if m.Cmp(cdOne.Messages[0]) != 0 {
		t.Fatalf("single-item chain changed plaintext: got %s want %s", m, cdOne.Messages[0])
	}
}
