package orproof_test

import (
	"fmt"
	"math/big"
	"math/rand"

	"orproof"
)

// opExampleReader adapts math/rand to io.Reader with a fixed seed so the
// example output is deterministic.
type opExampleReader struct{ r *rand.Rand }

func (r opExampleReader) Read(p []byte) (int, error) {
	for i := range p {
		p[i] = byte(r.r.Intn(256))
	}
	return len(p), nil
}

// Example shows the complete local verifier flow: set up the small synthetic
// group and two registered keys, produce a proof for the key the user holds,
// verify it, and complete an idempotent login.
func Example() {
	params, err := orproof.SmallParams()
	if err != nil {
		panic(err)
	}

	// Two registered public keys; the user knows x1 = 3.
	x1 := big.NewInt(3)
	y1 := new(big.Int).Exp(params.G, x1, params.P) // 8
	x2 := big.NewInt(7)
	y2 := new(big.Int).Exp(params.G, x2, params.P) // 13

	sessionID := "example-session-0001"
	proof, err := orproof.Prove(params, y1, y2, orproof.HoldingFirst, x1,
		[]byte(sessionID), opExampleReader{r: rand.New(rand.NewSource(42))})
	if err != nil {
		panic(err)
	}
	if err := orproof.Verify(params, y1, y2, []byte(sessionID), proof); err != nil {
		panic(err)
	}

	keySet, err := orproof.NewKeySet(params, y1, y2)
	if err != nil {
		panic(err)
	}
	svc := orproof.NewLoginService(keySet)

	first, err := svc.Login(sessionID, proof)
	if err != nil {
		panic(err)
	}
	// A network retry carrying the same proof is handled idempotently.
	retry, err := svc.Login(sessionID, proof)
	if err != nil {
		panic(err)
	}

	fmt.Println("login session:", first.SessionID)
	fmt.Println("idempotent retry:", retry.ProofDigest == first.ProofDigest)
	fmt.Println("consumed records:", svc.Ledger().ConsumedCount())
	// Output:
	// login session: example-session-0001
	// idempotent retry: true
	// consumed records: 1
}
