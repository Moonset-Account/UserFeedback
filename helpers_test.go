package shufflecred_test

import (
	"crypto/ed25519"
	crand "crypto/rand"
	"math/big"
	mrand "math/rand"
	"testing"

	sc "shufflecred"
)

// Fixed small-prime groups with known generators and public keys.
//
//	P=101, G=2 is a primitive root (order 100): 2^50 != 1 and 2^20 != 1
//	against the prime factors 2 and 5 of P-1=100.
//	Public key Y=27 = 2^7 mod 101 (private exponent X=7).
//
//	P=23, G=5 is a primitive root (order 22): 5^11 = -1 mod 23 and
//	5^2 != 1 against the factors 2 and 11 of P-1=22.
//	Public key Y=10 = 5^3 mod 23 (private exponent X=3).
var (
	p101 = sc.GroupParams{P: big.NewInt(101), G: big.NewInt(2), Y: big.NewInt(27)}
	p23  = sc.GroupParams{P: big.NewInt(23), G: big.NewInt(5), Y: big.NewInt(10)}
)

const testBatchID = "batch-verify-001"

func mustValidateParams(t *testing.T, p sc.GroupParams) {
	t.Helper()
	if err := p.Validate(); err != nil {
		t.Fatalf("group params should validate: %v", err)
	}
}

func newChallengerKey(t *testing.T) (ed25519.PrivateKey, ed25519.PublicKey) {
	t.Helper()
	pub, priv, err := ed25519.GenerateKey(crand.Reader)
	if err != nil {
		t.Fatalf("generate ed25519 key: %v", err)
	}
	return priv, pub
}

func randomNonce(t *testing.T) []byte {
	t.Helper()
	b := make([]byte, 24)
	if _, err := crand.Read(b); err != nil {
		t.Fatalf("read nonce: %v", err)
	}
	return b
}

func makeChallenge(t *testing.T, priv ed25519.PrivateKey, batchID, roundID, commitment string,
	side sc.Side, nonce []byte) *sc.Challenge {
	t.Helper()
	if len(nonce) == 0 {
		nonce = randomNonce(t)
	}
	ch := &sc.Challenge{
		BatchID:    batchID,
		RoundID:    roundID,
		Commitment: commitment,
		Side:       side,
		Nonce:      nonce,
	}
	if err := sc.SignChallenge(priv, ch); err != nil {
		t.Fatalf("SignChallenge: %v", err)
	}
	return ch
}

// chainData is a complete synthetic two-leg shuffle chain with the exact
// openings the honest shuffler would reveal.
type chainData struct {
	N                     int
	Messages              []*big.Int
	Input, Middle, Output []sc.Ciphertext
	PermL, PermR          []int
	RandL, RandR          []*big.Int
}

// buildChain synthesizes n ElGamal-style ciphertexts with deterministic
// randomness and applies two honest re-randomizing shuffles.
func buildChain(t *testing.T, p sc.GroupParams, n int, seed int64) *chainData {
	t.Helper()
	mustValidateParams(t, p)
	rng := mrand.New(mrand.NewSource(seed))
	order := p.Order()

	cd := &chainData{N: n, Messages: make([]*big.Int, n)}
	cd.Input = make([]sc.Ciphertext, n)
	pMinus1 := p.P.Int64() - 1
	for i := 0; i < n; i++ {
		m := big.NewInt(1 + rng.Int63n(pMinus1)) // message in [1, P-1]
		r := big.NewInt(rng.Int63n(order.Int64()))
		c, err := sc.EncryptCiphertext(p, m, r)
		if err != nil {
			t.Fatalf("encrypt position %d: %v", i, err)
		}
		cd.Messages[i] = m
		cd.Input[i] = c
	}

	cd.PermL = sc.RandomPermutation(n, rng)
	cd.RandL = sc.RandomExponents(n, order, rng)
	middle, err := sc.BuildShuffle(p, cd.Input, cd.PermL, cd.RandL)
	if err != nil {
		t.Fatalf("build input->middle leg: %v", err)
	}
	cd.Middle = middle

	cd.PermR = sc.RandomPermutation(n, rng)
	cd.RandR = sc.RandomExponents(n, order, rng)
	output, err := sc.BuildShuffle(p, cd.Middle, cd.PermR, cd.RandR)
	if err != nil {
		t.Fatalf("build middle->output leg: %v", err)
	}
	cd.Output = output
	return cd
}

func newTestAcceptor(t *testing.T, batchID string, p sc.GroupParams, cd *chainData,
	pub ed25519.PublicKey, required ...sc.Side) *sc.Acceptor {
	t.Helper()
	cfg := sc.Config{
		BatchID:       batchID,
		Params:        p,
		Input:         cd.Input,
		Middle:        cd.Middle,
		Output:        cd.Output,
		ChallengerKey: pub,
	}
	if len(required) > 0 {
		cfg.RequiredSides = required
	}
	acc, err := sc.NewAcceptor(cfg)
	if err != nil {
		t.Fatalf("NewAcceptor: %v", err)
	}
	return acc
}

// honestOpening returns the canonical honest opening for one side.
func (cd *chainData) honestOpening(side sc.Side) sc.Opening {
	if side == sc.SideInputMiddle {
		return sc.Opening{Side: side, Perm: cd.PermL, Rands: cd.RandL}
	}
	return sc.Opening{Side: side, Perm: cd.PermR, Rands: cd.RandR}
}

// runHonestRound drives register -> authenticated challenge -> accept ->
// opening submission for one side and returns the per-round conclusion.
func runHonestRound(t *testing.T, acc *sc.Acceptor, priv ed25519.PrivateKey,
	batchID string, side sc.Side, cd *chainData) sc.RoundConclusion {
	t.Helper()
	reg, err := acc.RegisterRound()
	if err != nil {
		t.Fatalf("RegisterRound: %v", err)
	}
	op := cd.honestOpening(side)
	ch := makeChallenge(t, priv, batchID, reg.RoundID, reg.Commitment, side, nil)
	if _, err := acc.AcceptChallenge(ch); err != nil {
		t.Fatalf("AcceptChallenge: %v", err)
	}
	concl, err := acc.SubmitOpening(reg.RoundID, op)
	if err != nil {
		t.Fatalf("SubmitOpening: %v", err)
	}
	return concl
}

func cloneCipherList(in []sc.Ciphertext) []sc.Ciphertext {
	out := make([]sc.Ciphertext, len(in))
	for i, c := range in {
		out[i] = sc.Ciphertext{A: new(big.Int).Set(c.A), B: new(big.Int).Set(c.B)}
	}
	return out
}
