package shufflecred_test

import (
	"crypto/ed25519"
	"crypto/rand"
	"fmt"
	"math/big"

	sc "shufflecred"
)

// ExampleAcceptor_flow demonstrates the complete public workflow on a small
// synthetic group: register the intermediate digest, accept an authenticated
// challenge for each leg, open positional witnesses, confirm the batch and
// inspect the scrubbed public receipt.
func ExampleAcceptor_flow() {
	// Input-given small prime group: P=101, generator G=2 (primitive root),
	// public key Y=27 = 2^7 mod 101.
	params := sc.GroupParams{P: big.NewInt(101), G: big.NewInt(2), Y: big.NewInt(27)}

	// Synthetic binary ciphertexts for four sealed items.
	messages := []*big.Int{big.NewInt(11), big.NewInt(22), big.NewInt(33), big.NewInt(44)}
	encR := []*big.Int{big.NewInt(1), big.NewInt(2), big.NewInt(3), big.NewInt(4)}
	input := make([]sc.Ciphertext, len(messages))
	for i := range messages {
		c, err := sc.EncryptCiphertext(params, messages[i], encR[i])
		if err != nil {
			panic(err)
		}
		input[i] = c
	}

	// Honest shuffler: leg L input -> intermediate, leg R intermediate -> output.
	permL := []int{2, 0, 3, 1}
	randL := []*big.Int{big.NewInt(71), big.NewInt(72), big.NewInt(73), big.NewInt(74)}
	middle, err := sc.BuildShuffle(params, input, permL, randL)
	if err != nil {
		panic(err)
	}
	permR := []int{1, 3, 0, 2}
	randR := []*big.Int{big.NewInt(81), big.NewInt(82), big.NewInt(83), big.NewInt(84)}
	output, err := sc.BuildShuffle(params, middle, permR, randR)
	if err != nil {
		panic(err)
	}

	// Challenger signing key; the acceptor is configured with the public key.
	challengerPub, challengerPriv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		panic(err)
	}

	acc, err := sc.NewAcceptor(sc.Config{
		BatchID:       "example-batch",
		Params:        params,
		Input:         input,
		Middle:        middle,
		Output:        output,
		ChallengerKey: challengerPub,
	})
	if err != nil {
		panic(err)
	}

	runLeg := func(side sc.Side, perm []int, rands []*big.Int) {
		reg, err := acc.RegisterRound() // 1. register intermediate digest
		if err != nil {
			panic(err)
		}
		nonce := make([]byte, 20)
		if _, err := rand.Read(nonce); err != nil {
			panic(err)
		}
		ch := &sc.Challenge{
			BatchID:    "example-batch",
			RoundID:    reg.RoundID,
			Commitment: reg.Commitment,
			Side:       side,
			Nonce:      nonce,
		}
		if err := sc.SignChallenge(challengerPriv, ch); err != nil { // 2. authenticated challenge
			panic(err)
		}
		if _, err := acc.AcceptChallenge(ch); err != nil {
			panic(err)
		}
		concl, err := acc.SubmitOpening(reg.RoundID, sc.Opening{ // 3. open witness
			Side:  side,
			Perm:  perm,
			Rands: rands,
		})
		if err != nil {
			panic(err)
		}
		if !concl.Accepted {
			panic(fmt.Sprintf("leg %s rejected: %s", side, concl.Code))
		}
	}

	runLeg(sc.SideInputMiddle, permL, randL)
	runLeg(sc.SideMiddleOutput, permR, randR)

	receipt, err := acc.Confirm() // 4. all required sides witnessed
	if err != nil {
		panic(err)
	}
	if err := receipt.Verify(); err != nil {
		panic(err)
	}

	fmt.Println("confirmed:", receipt.Confirmed)
	fmt.Println("receipt verified:", receipt.Verify() == nil)
	for _, r := range acc.Reports() {
		fmt.Printf("%s side=%s accepted=%v code=%s\n", r.RoundID, r.Side.Code(), r.Accepted, r.Code)
	}
	// Output:
	// confirmed: true
	// receipt verified: true
	// round-1 side=input_to_middle accepted=true code=ok
	// round-2 side=middle_to_output accepted=true code=ok
}
