package shufflecred_test

import (
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"strings"
	"sync"
	"testing"

	sc "shufflecred"
)

func TestFixedGroupsAndKeyRelations(t *testing.T) {
	mustValidateParams(t, p101)
	mustValidateParams(t, p23)

	y101 := new(big.Int).Exp(p101.G, big.NewInt(7), p101.P)
	if y101.Cmp(p101.Y) != 0 {
		t.Fatalf("p101 public key mismatch: got %s want 27", y101)
	}
	y23 := new(big.Int).Exp(p23.G, big.NewInt(3), p23.P)
	if y23.Cmp(p23.Y) != 0 {
		t.Fatalf("p23 public key mismatch: got %s want 10", y23)
	}
}

func TestParamsValidationRejectsBadInputs(t *testing.T) {
	cases := []struct {
		name string
		p    sc.GroupParams
	}{
		{"composite modulus", sc.GroupParams{P: big.NewInt(100), G: big.NewInt(2), Y: big.NewInt(27)}},
		{"generator one", sc.GroupParams{P: big.NewInt(101), G: big.NewInt(1), Y: big.NewInt(27)}},
		{"generator of order two", sc.GroupParams{P: big.NewInt(101), G: big.NewInt(100), Y: big.NewInt(27)}},
		{"non-generator four", sc.GroupParams{P: big.NewInt(101), G: big.NewInt(4), Y: big.NewInt(27)}},
		{"public key zero", sc.GroupParams{P: big.NewInt(101), G: big.NewInt(2), Y: big.NewInt(0)}},
		{"public key equals modulus", sc.GroupParams{P: big.NewInt(101), G: big.NewInt(2), Y: big.NewInt(101)}},
		{"nil modulus", sc.GroupParams{G: big.NewInt(2), Y: big.NewInt(27)}},
		{"nil generator", sc.GroupParams{P: big.NewInt(101), Y: big.NewInt(27)}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if err := tc.p.Validate(); err == nil {
				t.Fatalf("expected validation error for %+v", tc.p)
			}
		})
	}

	d1 := p101.ParamsDigest()
	d2 := p101.ParamsDigest()
	if d1 == "" || d1 != d2 {
		t.Fatalf("params digest not stable: %q vs %q", d1, d2)
	}
	changed := p101
	changed.Y = big.NewInt(28)
	if changed.ParamsDigest() == d1 {
		t.Fatal("params digest must change when public key changes")
	}
}

func TestDigestIsCanonicalAndPositionSensitive(t *testing.T) {
	c0, err := sc.EncryptCiphertext(p101, big.NewInt(42), big.NewInt(7))
	if err != nil {
		t.Fatal(err)
	}
	c1, err := sc.EncryptCiphertext(p101, big.NewInt(77), big.NewInt(13))
	if err != nil {
		t.Fatal(err)
	}

	same := sc.DigestCiphertextsHex([]sc.Ciphertext{c0, c0, c1})
	if again := sc.DigestCiphertextsHex([]sc.Ciphertext{c0, c0, c1}); same != again {
		t.Fatal("digest not deterministic")
	}
	swapped := sc.DigestCiphertextsHex([]sc.Ciphertext{c0, c1, c0})
	if same == swapped {
		t.Fatal("digest must be position-sensitive: [c0,c0,c1] vs [c0,c1,c0]")
	}
	dups := sc.DigestCiphertextsHex([]sc.Ciphertext{c0, c0})
	single := sc.DigestCiphertextsHex([]sc.Ciphertext{c0})
	if dups == single {
		t.Fatal("length framing must distinguish two equal entries from one")
	}
	empty1 := sc.DigestCiphertextsHex([]sc.Ciphertext{})
	empty2 := sc.DigestCiphertextsHex(nil)
	if empty1 != empty2 {
		t.Fatal("nil and empty lists must digest identically")
	}
}

// TestTwoLegChainPreservesPlaintext proves the synthetic chain is a genuine
// content-preserving shuffle: decrypting every output with the private key
// recovers the message of the composed source position.
func TestTwoLegChainPreservesPlaintext(t *testing.T) {
	cd := buildChain(t, p101, 6, 4242)
	x := big.NewInt(7)

	for j, out := range cd.Output {
		m, err := sc.DecryptCiphertext(p101, x, out)
		if err != nil {
			t.Fatalf("decrypt output %d: %v", j, err)
		}
		sourceInput := cd.PermL[cd.PermR[j]]
		if m.Cmp(cd.Messages[sourceInput]) != 0 {
			t.Fatalf("output position %d decrypts to %s but composed mapping points at input %d (message %s)",
				j, m, sourceInput, cd.Messages[sourceInput])
		}
	}

	// Direct check of the mandated re-randomization formula with one exponent.
	c := cd.Input[0]
	const exponent = 55
	rr, err := sc.ReRandomize(p101, c, big.NewInt(exponent))
	if err != nil {
		t.Fatal(err)
	}
	gPow := new(big.Int).Exp(p101.G, big.NewInt(exponent), p101.P)
	yPow := new(big.Int).Exp(p101.Y, big.NewInt(exponent), p101.P)
	wantA := new(big.Int).Mul(c.A, gPow)
	wantA.Mod(wantA, p101.P)
	wantB := new(big.Int).Mul(c.B, yPow)
	wantB.Mod(wantB, p101.P)
	if rr.A.Cmp(wantA) != 0 || rr.B.Cmp(wantB) != 0 {
		t.Fatal("ReRandomize did not multiply both components by G^t and Y^t mod P")
	}
	mBefore, _ := sc.DecryptCiphertext(p101, x, c)
	mAfter, _ := sc.DecryptCiphertext(p101, x, rr)
	if mBefore.Cmp(mAfter) != 0 {
		t.Fatalf("re-randomization changed plaintext %s -> %s", mBefore, mAfter)
	}
}

// TestHonestTwoLegFlow is the end-to-end normal scenario: register each
// intermediate commitment, receive authenticated challenges for both sides,
// open valid positional witnesses, confirm and obtain a verifiable receipt.
func TestHonestTwoLegFlowConfirmsAndIssuesReceipt(t *testing.T) {
	cd := buildChain(t, p101, 6, 1001)
	priv, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p101, cd, pub)

	// Round 1: register digest BEFORE the challenge.
	reg1, err := acc.RegisterRound()
	if err != nil {
		t.Fatal(err)
	}
	if reg1.RoundID != "round-1" || reg1.Seq != 1 {
		t.Fatalf("unexpected registration: %+v", reg1)
	}
	if reg1.Commitment != sc.DigestCiphertextsHex(cd.Middle) {
		t.Fatal("registered commitment is not the canonical middle-list digest")
	}

	chL := makeChallenge(t, priv, testBatchID, reg1.RoundID, reg1.Commitment, sc.SideInputMiddle, nil)
	info, err := acc.AcceptChallenge(chL)
	if err != nil {
		t.Fatalf("AcceptChallenge L: %v", err)
	}
	if info.Side != sc.SideInputMiddle || info.State != "challenged" {
		t.Fatalf("unexpected round info: %+v", info)
	}

	opL := cd.honestOpening(sc.SideInputMiddle)
	conclL, err := acc.SubmitOpening(reg1.RoundID, opL)
	if err != nil {
		t.Fatalf("SubmitOpening L: %v", err)
	}
	if !conclL.Accepted || !conclL.Bijection || conclL.PositionsChecked != 6 || conclL.Code != sc.CodeOK {
		t.Fatalf("L conclusion should be fully accepted: %+v", conclL)
	}
	if want := opL.WitnessDigest(); conclL.WitnessDigest != want {
		t.Fatalf("witness digest mismatch: %s != %s", conclL.WitnessDigest, want)
	}

	// Round 2 audits the other side against the same intermediate list.
	conclR := runHonestRound(t, acc, priv, testBatchID, sc.SideMiddleOutput, cd)
	if !conclR.Accepted || conclR.Code != sc.CodeOK || conclR.PositionsChecked != 6 {
		t.Fatalf("R conclusion should be accepted: %+v", conclR)
	}

	st := acc.Status()
	if !st.Confirmed || len(st.MissingSides) != 0 || st.RoundCount != 2 {
		t.Fatalf("status should be confirmed with 2 rounds: %+v", st)
	}
	if _, ok := st.Witnessed[sc.SideInputMiddle]; !ok {
		t.Fatal("missing L witness in status")
	}
	if _, ok := st.Witnessed[sc.SideMiddleOutput]; !ok {
		t.Fatal("missing R witness in status")
	}

	receipt, err := acc.Confirm()
	if err != nil {
		t.Fatalf("Confirm: %v", err)
	}
	if err := receipt.Verify(); err != nil {
		t.Fatalf("receipt self-verification: %v", err)
	}
	if receipt.Schema != sc.ReceiptSchema || receipt.BatchID != testBatchID || receipt.N != 6 {
		t.Fatalf("unexpected receipt header: %+v", receipt)
	}
	if receipt.InputDigest != sc.DigestCiphertextsHex(cd.Input) ||
		receipt.MiddleDigest != sc.DigestCiphertextsHex(cd.Middle) ||
		receipt.OutputDigest != sc.DigestCiphertextsHex(cd.Output) {
		t.Fatal("receipt list digests do not match the batch lists")
	}
	if receipt.Group.P != "101" || receipt.Group.G != "2" || receipt.Group.Y != "27" ||
		receipt.Group.Digest != p101.ParamsDigest() {
		t.Fatalf("receipt group info wrong: %+v", receipt.Group)
	}
	if len(receipt.Rounds) != 2 || len(receipt.Sides) != 2 || len(receipt.RequiredSides) != 2 {
		t.Fatalf("receipt should record 2 rounds and 2 sides: %+v", receipt)
	}
	for _, sr := range receipt.Sides {
		if !sr.Verified || sr.WitnessDigest == "" || sr.RoundID == "" {
			t.Fatalf("side receipt incomplete: %+v", sr)
		}
	}

	// Public JSON round-trip and independent parse+verify.
	raw, err := receipt.JSON()
	if err != nil {
		t.Fatal(err)
	}
	parsed, err := sc.ParseReceiptJSON(raw)
	if err != nil {
		t.Fatalf("ParseReceiptJSON: %v", err)
	}
	if parsed.ReceiptDigest != receipt.ReceiptDigest {
		t.Fatal("parsed receipt digest differs")
	}

	// Any tampering with the public summary invalidates its digest.
	tampered := *receipt
	tampered.BatchID = "tampered-batch"
	if err := tampered.Verify(); err == nil {
		t.Fatal("tampered receipt must fail verification")
	}
	tampered2 := *receipt
	tampered2.Rounds[0].Accepted = false
	if err := tampered2.Verify(); err == nil {
		t.Fatal("tampered round conclusion must fail verification")
	}

	// The per-round conclusion log is available and ordered by submission.
	reports := acc.Reports()
	if len(reports) != 2 {
		t.Fatalf("expected 2 attempt conclusions, got %d", len(reports))
	}
	if reports[0].RoundID != "round-1" || reports[1].RoundID != "round-2" {
		t.Fatalf("report order wrong: %s, %s", reports[0].RoundID, reports[1].RoundID)
	}
}

// TestPublicReceiptAndReportsContainNoSecrets builds a batch with
// marker-valued random exponents and asserts the public artifacts never
// contain the permutation or the random quantities.
func TestPublicReceiptAndReportsContainNoSecrets(t *testing.T) {
	p := p101
	n := 4
	messages := []*big.Int{big.NewInt(11), big.NewInt(22), big.NewInt(33), big.NewInt(44)}
	baseR := []*big.Int{big.NewInt(1), big.NewInt(2), big.NewInt(3), big.NewInt(4)}
	input := make([]sc.Ciphertext, n)
	for i := 0; i < n; i++ {
		c, err := sc.EncryptCiphertext(p, messages[i], baseR[i])
		if err != nil {
			t.Fatal(err)
		}
		input[i] = c
	}
	permL := []int{2, 0, 3, 1}
	randL := []*big.Int{big.NewInt(71), big.NewInt(72), big.NewInt(73), big.NewInt(74)}
	middle, err := sc.BuildShuffle(p, input, permL, randL)
	if err != nil {
		t.Fatal(err)
	}
	permR := []int{1, 3, 0, 2}
	randR := []*big.Int{big.NewInt(81), big.NewInt(82), big.NewInt(83), big.NewInt(84)}
	output, err := sc.BuildShuffle(p, middle, permR, randR)
	if err != nil {
		t.Fatal(err)
	}
	cd := &chainData{N: n, Input: input, Middle: middle, Output: output,
		PermL: permL, RandL: randL, PermR: permR, RandR: randR, Messages: messages}

	priv, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, "scrub-batch", p, cd, pub)
	cL := runHonestRound(t, acc, priv, "scrub-batch", sc.SideInputMiddle, cd)
	cR := runHonestRound(t, acc, priv, "scrub-batch", sc.SideMiddleOutput, cd)
	if !cL.Accepted || !cR.Accepted {
		t.Fatalf("expected both rounds accepted: %+v %+v", cL, cR)
	}
	receipt, err := acc.Confirm()
	if err != nil {
		t.Fatal(err)
	}
	raw, err := receipt.JSON()
	if err != nil {
		t.Fatal(err)
	}
	rawReports, err := json.Marshal(acc.Reports())
	if err != nil {
		t.Fatal(err)
	}

	for _, artifact := range []struct {
		name string
		data []byte
	}{
		{"receipt", raw},
		{"reports", rawReports},
	} {
		s := string(artifact.data)
		for _, forbidden := range []string{`"permutation"`, `"rands"`, `"perm"`} {
			if strings.Contains(s, forbidden) {
				t.Errorf("%s JSON contains forbidden field %s", artifact.name, forbidden)
			}
		}
	}

	// Recursive leaf scan: marker exponents must never appear as JSON leaves.
	markers := []int64{71, 72, 73, 74, 81, 82, 83, 84}
	assertNoSecretLeaves(t, "receipt", raw, markers)
	assertNoSecretLeaves(t, "reports", rawReports, markers)

	// The receipt does carry witness commitments, and they equal the
	// hashes of the full openings (which themselves stay private).
	if receipt.Sides[0].WitnessDigest != cL.WitnessDigest ||
		receipt.Sides[1].WitnessDigest != cR.WitnessDigest {
		t.Fatal("receipt side witness digests do not match accepted openings")
	}
}

func assertNoSecretLeaves(t *testing.T, artifact string, data []byte, markers []int64) {
	t.Helper()
	var v any
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatalf("%s: unmarshal: %v", artifact, err)
	}
	var walk func(any)
	walk = func(x any) {
		switch y := x.(type) {
		case map[string]any:
			for k, val := range y {
				if k == "permutation" || k == "rands" || k == "perm" {
					t.Errorf("%s: forbidden secret field name %q", artifact, k)
				}
				walk(val)
			}
		case []any:
			for _, e := range y {
				walk(e)
			}
		case float64:
			for _, m := range markers {
				if y == float64(m) {
					t.Errorf("%s: marker random exponent %d appears as numeric leaf", artifact, m)
				}
			}
		case string:
			for _, m := range markers {
				if y == fmt.Sprintf("%d", m) {
					t.Errorf("%s: marker random exponent %d appears as string leaf", artifact, m)
				}
			}
		}
	}
	walk(v)
}

// TestConcurrentRounds drives many interleaved rounds on one acceptor from
// goroutines; the mutex must keep the state machine consistent and both
// sides must collect coverage.
func TestConcurrentRounds(t *testing.T) {
	cd := buildChain(t, p101, 6, 777)
	priv, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p101, cd, pub)

	const goroutines = 12
	var wg sync.WaitGroup
	errCh := make(chan error, goroutines)
	for i := 0; i < goroutines; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			side := sc.SideInputMiddle
			if i%2 == 1 {
				side = sc.SideMiddleOutput
			}
			reg, err := acc.RegisterRound()
			if err != nil {
				errCh <- err
				return
			}
			ch := makeChallenge(t, priv, testBatchID, reg.RoundID, reg.Commitment, side, randomNonce(t))
			if _, err := acc.AcceptChallenge(ch); err != nil {
				errCh <- fmt.Errorf("goroutine %d accept: %w", i, err)
				return
			}
			op := cd.honestOpening(side)
			concl, err := acc.SubmitOpening(reg.RoundID, op)
			if err != nil {
				errCh <- fmt.Errorf("goroutine %d submit: %w", i, err)
				return
			}
			if !concl.Accepted {
				errCh <- fmt.Errorf("goroutine %d opening rejected: %s", i, concl.Code)
			}
		}(i)
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}

	st := acc.Status()
	if !st.Confirmed {
		t.Fatalf("concurrent rounds should cover both sides: %+v", st)
	}
	receipt, err := acc.Confirm()
	if err != nil {
		t.Fatalf("Confirm after concurrent rounds: %v", err)
	}
	if err := receipt.Verify(); err != nil {
		t.Fatal(err)
	}
	if len(receipt.Rounds) != goroutines {
		t.Fatalf("expected %d round entries, got %d", goroutines, len(receipt.Rounds))
	}
	if len(acc.Reports()) != goroutines {
		t.Fatalf("expected %d attempt reports, got %d", goroutines, len(acc.Reports()))
	}
}

// Ensure errors.Is works for the sentinel protocol errors used by callers.
func TestSentinelErrorsAreUsableWithErrorsIs(t *testing.T) {
	cd := buildChain(t, p23, 2, 9)
	_, pub := newChallengerKey(t)
	acc := newTestAcceptor(t, testBatchID, p23, cd, pub)
	if _, err := acc.Confirm(); !errors.Is(err, sc.ErrIncomplete) {
		t.Fatalf("Confirm on empty batch state should wrap ErrIncomplete, got %v", err)
	}
}
