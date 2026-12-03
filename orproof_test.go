package orproof_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"math/big"
	"math/rand"
	"reflect"
	"strings"
	"testing"

	"orproof"
)

// ---------------------------------------------------------------------------
// Test helpers (names are prefixed op to avoid collisions if the workspace
// receives additional test files).
// ---------------------------------------------------------------------------

// opRandReader is an injectable, deterministic io.Reader backed by a seeded
// math/rand source.
type opRandReader struct{ r *rand.Rand }

func opNewRandReader(seed int64) *opRandReader {
	return &opRandReader{r: rand.New(rand.NewSource(seed))}
}

func (r *opRandReader) Read(p []byte) (int, error) {
	for i := range p {
		p[i] = byte(r.r.Intn(256))
	}
	return len(p), nil
}

// opSmallKeySet returns the synthetic group P=23,Q=11,G=2 with two registered
// keys Y1=2^3=8 (secret x1=3) and Y2=2^7=13 (secret x2=7).
func opSmallKeySet(t *testing.T) (*orproof.Params, *big.Int, *big.Int) {
	t.Helper()
	p := orproof.MustSmallParams()
	y1 := new(big.Int).Exp(p.G, big.NewInt(3), p.P)
	y2 := new(big.Int).Exp(p.G, big.NewInt(7), p.P)
	if y1.String() != "8" || y2.String() != "13" {
		t.Fatalf("unexpected synthetic keys: Y1=%s Y2=%s", y1, y2)
	}
	return p, y1, y2
}

func opMustProve(t *testing.T, p *orproof.Params, y1, y2 *big.Int, sid string, held orproof.Holding, secret int64, seed int64) *orproof.Proof {
	t.Helper()
	pr, err := orproof.Prove(p, y1, y2, held, big.NewInt(secret), []byte(sid), opNewRandReader(seed))
	if err != nil {
		t.Fatalf("Prove(sid=%q held=%d seed=%d): %v", sid, held, seed, err)
	}
	return pr
}

func opAssertBig(t *testing.T, name string, got *big.Int, want int64) {
	t.Helper()
	if got == nil {
		t.Fatalf("%s is nil, want %d", name, want)
	}
	if got.Cmp(big.NewInt(want)) != 0 {
		t.Fatalf("%s = %s, want %d", name, got.String(), want)
	}
}

// opIsProtocolRejection reports whether err is any of the module's defensive
// rejection classes (cryptographic failure or structural/element validation).
// A proof minted for a different group can be rejected either by equation /
// challenge verification or by scalar/element range validation.
func opIsProtocolRejection(err error) bool {
	return errors.Is(err, orproof.ErrProofInvalid) ||
		errors.Is(err, orproof.ErrInvalidScalar) ||
		errors.Is(err, orproof.ErrIllegalElement) ||
		errors.Is(err, orproof.ErrMissingField) ||
		errors.Is(err, orproof.ErrMalformedProof)
}

// opAssertEquations independently recomputes the challenge sum and both
// Schnorr equations using only exported primitives.
func opAssertEquations(t *testing.T, p *orproof.Params, y1, y2 *big.Int, sid string, pr *orproof.Proof) {
	t.Helper()
	c, err := orproof.ComputeChallenge(p, []byte(sid), y1, y2, pr.Branch1.T, pr.Branch2.T)
	if err != nil {
		t.Fatalf("ComputeChallenge: %v", err)
	}
	sumE := new(big.Int).Add(pr.Branch1.E, pr.Branch2.E)
	if new(big.Int).Mod(sumE, p.Q).Cmp(c) != 0 {
		t.Fatalf("e1+e2 mod Q = %s, challenge = %s", new(big.Int).Mod(sumE, p.Q), c)
	}
	check := func(y *big.Int, b orproof.BranchProof, label string) {
		lhs := new(big.Int).Exp(p.G, b.Z, p.P)
		rhs := new(big.Int).Mul(new(big.Int).Exp(y, b.E, p.P), b.T)
		rhs.Mod(rhs, p.P)
		if lhs.Cmp(rhs) != 0 {
			t.Fatalf("branch %s equation fails: G^z=%s T*Y^e=%s", label, lhs, rhs)
		}
	}
	check(y1, pr.Branch1, "1")
	check(y2, pr.Branch2, "2")
}

// ---------------------------------------------------------------------------
// Group parameters and element validation
// ---------------------------------------------------------------------------

func TestOrproof_SmallParamsAndSubgroupMembership(t *testing.T) {
	p, err := orproof.SmallParams()
	if err != nil {
		t.Fatalf("SmallParams: %v", err)
	}
	if p.P.String() != "23" || p.Q.String() != "11" || p.G.String() != "2" {
		t.Fatalf("unexpected params: P=%s Q=%s G=%s", p.P, p.Q, p.G)
	}

	// 2 generates the order-11 subgroup; its powers are exactly these members.
	members := []int64{1, 2, 3, 4, 6, 8, 9, 12, 13, 16, 18}
	for _, v := range members {
		if err := p.CheckElement(big.NewInt(v)); err != nil {
			t.Errorf("subgroup member %d rejected: %v", v, err)
		}
	}
	// Non-members and out-of-range / non-canonical values.
	illegal := []int64{0, 5, 7, 10, 11, 14, 15, 17, 19, 20, 21, 22, 23, -1}
	for _, v := range illegal {
		err := p.CheckElement(big.NewInt(v))
		if !errors.Is(err, orproof.ErrIllegalElement) {
			t.Errorf("value %d: expected ErrIllegalElement, got %v", v, err)
		}
	}
	if err := p.CheckElement(nil); !errors.Is(err, orproof.ErrIllegalElement) {
		t.Errorf("nil element: expected ErrIllegalElement, got %v", err)
	}

	// A second independent small group P=47, Q=23, G=2 (2^23 == 1 mod 47).
	p2 := orproof.MustNewParams(47, 23, 2)
	if err := p2.CheckElement(big.NewInt(32)); err != nil { // 2^5
		t.Errorf("group B key 32: %v", err)
	}
	if err := p2.CheckElement(big.NewInt(27)); err != nil { // 2^11
		t.Errorf("group B key 27: %v", err)
	}
	if err := p2.CheckElement(big.NewInt(5)); !errors.Is(err, orproof.ErrIllegalElement) {
		t.Errorf("group B non-member 5 accepted: %v", err)
	}
}

func TestOrproof_NewParamsRejectsInvalidGroups(t *testing.T) {
	cases := []struct {
		name         string
		p, q, g      int64
		wantSentinel error
	}{
		{"composite modulus", 22, 11, 2, orproof.ErrInvalidParams},
		{"composite order", 23, 10, 2, orproof.ErrInvalidParams},
		{"q does not divide p-1", 31, 7, 2, orproof.ErrInvalidParams},
		{"generator outside range (g=P)", 23, 11, 23, orproof.ErrInvalidParams},
		{"identity generator", 23, 11, 1, orproof.ErrInvalidParams},
		{"generator wrong order", 23, 11, 5, orproof.ErrInvalidParams}, // 5^11 = -1 mod 23
		{"q larger than p", 11, 23, 2, orproof.ErrInvalidParams},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := orproof.NewParams(big.NewInt(tc.p), big.NewInt(tc.q), big.NewInt(tc.g))
			if !errors.Is(err, tc.wantSentinel) {
				t.Fatalf("NewParams(%d,%d,%d): expected %v, got %v", tc.p, tc.q, tc.g, tc.wantSentinel, err)
			}
		})
	}
	if _, err := orproof.NewParams(nil, nil, nil); !errors.Is(err, orproof.ErrInvalidParams) {
		t.Fatalf("nil params: expected ErrInvalidParams, got %v", err)
	}
}

func TestOrproof_GenerateKeyPairAndSecretBinding(t *testing.T) {
	p, _, _ := opSmallKeySet(t)
	x, y, err := orproof.GenerateKeyPair(p, opNewRandReader(909))
	if err != nil {
		t.Fatal(err)
	}
	if p.CheckScalar(x) != nil {
		t.Fatalf("generated secret out of range: %s", x)
	}
	if err := p.CheckElement(y); err != nil {
		t.Fatalf("generated public key illegal: %v", err)
	}
	if new(big.Int).Exp(p.G, x, p.P).Cmp(y) != 0 {
		t.Fatal("key pair does not satisfy Y = G^x")
	}

	// A secret that does not match the held registered key must be rejected.
	_, y1, y2 := opSmallKeySet(t)
	_, err = orproof.Prove(p, y1, y2, orproof.HoldingFirst, big.NewInt(4), []byte("x"), opNewRandReader(1))
	if err == nil || strings.Contains(err.Error(), "does not match") == false {
		t.Fatalf("mismatched secret: expected binding error, got %v", err)
	}
	if _, err := orproof.Prove(p, y1, y2, orproof.Holding(9), big.NewInt(3), []byte("x"), opNewRandReader(1)); err == nil {
		t.Fatal("invalid Holding value should error")
	}
	if _, err := orproof.Prove(p, y1, y2, orproof.HoldingFirst, big.NewInt(3), []byte("x"), nil); err == nil {
		t.Fatal("nil random source should error")
	}
}

// ---------------------------------------------------------------------------
// Golden vectors: independently derived constants pin the exact hash layout,
// field order, challenge reduction and OR arithmetic.
// ---------------------------------------------------------------------------

func TestOrproof_GoldenVectorsPinned(t *testing.T) {
	p, y1, y2 := opSmallKeySet(t)
	sid := "golden-session"

	// Golden 1 — prover holds Y1 (x1=3). Injected byte stream draws
	// k=5, fake branch E2=2, fake branch Z2=7 (one byte per scalar because
	// Q=11 needs a single byte and all values pass rejection).
	pr1, err := orproof.Prove(p, y1, y2, orproof.HoldingFirst, big.NewInt(3), []byte(sid),
		bytes.NewReader([]byte{5, 2, 7}))
	if err != nil {
		t.Fatal(err)
	}
	opAssertBig(t, "G1.T1", pr1.Branch1.T, 9)
	opAssertBig(t, "G1.T2", pr1.Branch2.T, 16)
	opAssertBig(t, "G1.E1", pr1.Branch1.E, 4)
	opAssertBig(t, "G1.E2", pr1.Branch2.E, 2)
	opAssertBig(t, "G1.Z1", pr1.Branch1.Z, 6)
	opAssertBig(t, "G1.Z2", pr1.Branch2.Z, 7)
	c1, err := orproof.ComputeChallenge(p, []byte(sid), y1, y2, pr1.Branch1.T, pr1.Branch2.T)
	if err != nil {
		t.Fatal(err)
	}
	opAssertBig(t, "G1.challenge", c1, 6)
	if err := orproof.Verify(p, y1, y2, []byte(sid), pr1); err != nil {
		t.Fatalf("golden 1 verify: %v", err)
	}
	opAssertEquations(t, p, y1, y2, sid, pr1)

	// Golden 2 — prover holds Y2 (x2=7). Stream draws k=8 (real branch 2),
	// fake E1=3, fake Z1=5.
	pr2, err := orproof.Prove(p, y1, y2, orproof.HoldingSecond, big.NewInt(7), []byte(sid),
		bytes.NewReader([]byte{8, 3, 5}))
	if err != nil {
		t.Fatal(err)
	}
	opAssertBig(t, "G2.T1", pr2.Branch1.T, 13)
	opAssertBig(t, "G2.T2", pr2.Branch2.T, 3)
	opAssertBig(t, "G2.E1", pr2.Branch1.E, 3)
	opAssertBig(t, "G2.E2", pr2.Branch2.E, 1)
	opAssertBig(t, "G2.Z1", pr2.Branch1.Z, 5)
	opAssertBig(t, "G2.Z2", pr2.Branch2.Z, 4)
	c2, err := orproof.ComputeChallenge(p, []byte(sid), y1, y2, pr2.Branch1.T, pr2.Branch2.T)
	if err != nil {
		t.Fatal(err)
	}
	opAssertBig(t, "G2.challenge", c2, 4)
	if err := orproof.Verify(p, y1, y2, []byte(sid), pr2); err != nil {
		t.Fatalf("golden 2 verify: %v", err)
	}
	opAssertEquations(t, p, y1, y2, sid, pr2)
}

// ---------------------------------------------------------------------------
// Both holdings, with injected deterministic random sources
// ---------------------------------------------------------------------------

func TestOrproof_BothHoldingsWithInjectableRandom(t *testing.T) {
	cases := []struct {
		name   string
		held   orproof.Holding
		secret int64
		seed   int64
	}{
		{"user holds first registered key", orproof.HoldingFirst, 3, 101},
		{"user holds second registered key", orproof.HoldingSecond, 7, 202},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			p, y1, y2 := opSmallKeySet(t)
			sid := "session-both-holdings"

			pr := opMustProve(t, p, y1, y2, sid, tc.held, tc.secret, tc.seed)
			if err := pr.Validate(p); err != nil {
				t.Fatalf("Validate: %v", err)
			}
			if err := orproof.Verify(p, y1, y2, []byte(sid), pr); err != nil {
				t.Fatalf("Verify: %v", err)
			}
			opAssertEquations(t, p, y1, y2, sid, pr)

			// Same injected seed => byte-identical proof (reproducibility).
			prAgain := opMustProve(t, p, y1, y2, sid, tc.held, tc.secret, tc.seed)
			if pr.Encode() != nil && !bytes.Equal(pr.Encode(), prAgain.Encode()) {
				t.Fatal("same random seed produced different proof encoding")
			}

			// A different seed produces a different public transcript.
			prOther := opMustProve(t, p, y1, y2, sid, tc.held, tc.secret, tc.seed+1)
			if bytes.Equal(pr.Encode(), prOther.Encode()) {
				t.Fatal("different random seeds produced identical proof")
			}
		})
	}
}

func TestOrproof_ProofWorksForFreshGeneratedKeyPairs(t *testing.T) {
	p := orproof.MustSmallParams()
	x1, y1, err := orproof.GenerateKeyPair(p, opNewRandReader(11))
	if err != nil {
		t.Fatal(err)
	}
	x2, y2, err := orproof.GenerateKeyPair(p, opNewRandReader(22))
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		held   orproof.Holding
		secret *big.Int
	}{
		{orproof.HoldingFirst, x1},
		{orproof.HoldingSecond, x2},
	} {
		pr, err := orproof.Prove(p, y1, y2, tc.held, tc.secret, []byte("fresh-keys"), opNewRandReader(77))
		if err != nil {
			t.Fatalf("Prove fresh key held=%d: %v", tc.held, err)
		}
		if err := orproof.Verify(p, y1, y2, []byte("fresh-keys"), pr); err != nil {
			t.Fatalf("Verify fresh key held=%d: %v", tc.held, err)
		}
	}
}

// ---------------------------------------------------------------------------
// No branch flag in the public message
// ---------------------------------------------------------------------------

func TestOrproof_PublicMessageHasNoBranchFlag(t *testing.T) {
	p, y1, y2 := opSmallKeySet(t)
	pr := opMustProve(t, p, y1, y2, "no-flag", orproof.HoldingFirst, 3, 5)

	typ := reflect.TypeOf(orproof.Proof{})
	if typ.NumField() != 2 {
		t.Fatalf("Proof must expose exactly the two ordered branches, got %d fields", typ.NumField())
	}
	names := []string{typ.Field(0).Name, typ.Field(1).Name}
	if names[0] != "Branch1" || names[1] != "Branch2" {
		t.Fatalf("unexpected branch field names: %v", names)
	}
	for _, f := range []reflect.StructField{typ.Field(0), typ.Field(1)} {
		if strings.Contains(strings.ToLower(f.Name), "flag") || strings.Contains(strings.ToLower(f.Name), "held") {
			t.Fatalf("branch field %q leaks a branch marker", f.Name)
		}
	}

	raw, err := json.Marshal(pr)
	if err != nil {
		t.Fatal(err)
	}
	lower := strings.ToLower(string(raw))
	for _, banned := range []string{"flag", "held", "branchflag", "real"} {
		if strings.Contains(lower, banned) {
			t.Fatalf("public JSON message contains branch marker %q: %s", banned, raw)
		}
	}
	// JSON round trip keeps the proof verifiable.
	var decoded orproof.Proof
	if err := json.Unmarshal(raw, &decoded); err != nil {
		t.Fatalf("json unmarshal: %v", err)
	}
	if err := orproof.Verify(p, y1, y2, []byte("no-flag"), &decoded); err != nil {
		t.Fatalf("verify JSON-roundtripped proof: %v", err)
	}
}

// ---------------------------------------------------------------------------
// Transcript binding: session id, key set and commitment order
// ---------------------------------------------------------------------------

func TestOrproof_ChallengeBindsSessionKeysAndOrder(t *testing.T) {
	p, y1, y2 := opSmallKeySet(t)
	sid := "bind-session"
	pr := opMustProve(t, p, y1, y2, sid, orproof.HoldingFirst, 3, 31)

	// Wrong session identifiers (different length-prefixed bytes) must fail.
	for _, wrongSID := range []string{"bind-sessio", "bind-session!", "Bind-session", "bind-session\x00"} {
		err := orproof.Verify(p, y1, y2, []byte(wrongSID), pr)
		if !errors.Is(err, orproof.ErrProofInvalid) {
			t.Errorf("session %q: expected ErrProofInvalid, got %v", wrongSID, err)
		}
	}

	// The same session id but the ordered key pair swapped is a different set.
	if err := orproof.Verify(p, y2, y1, []byte(sid), pr); !errors.Is(err, orproof.ErrProofInvalid) {
		t.Errorf("swapped keys: expected ErrProofInvalid, got %v", err)
	}
	// A different registered key pair in the same group.
	yOther1 := big.NewInt(2)  // G^1
	yOther2 := big.NewInt(12) // G^10
	if err := orproof.Verify(p, yOther1, yOther2, []byte(sid), pr); !errors.Is(err, orproof.ErrProofInvalid) {
		t.Errorf("other key pair: expected ErrProofInvalid, got %v", err)
	}
	// A proof produced for another group cannot verify here either.
	pB := orproof.MustNewParams(47, 23, 2)
	yB1 := new(big.Int).Exp(pB.G, big.NewInt(5), pB.P)
	yB2 := new(big.Int).Exp(pB.G, big.NewInt(11), pB.P)
	prB := opMustProve(t, pB, yB1, yB2, sid, orproof.HoldingFirst, 5, 41)
	if err := orproof.Verify(p, y1, y2, []byte(sid), prB); !opIsProtocolRejection(err) {
		t.Errorf("cross-group proof: expected protocol rejection, got %v", err)
	}

	// Commitment order is part of the hash: swapping T1/T2 changes C.
	cNormal, err := orproof.ComputeChallenge(p, []byte(sid), y1, y2, pr.Branch1.T, pr.Branch2.T)
	if err != nil {
		t.Fatal(err)
	}
	cSwapped, err := orproof.ComputeChallenge(p, []byte(sid), y1, y2, pr.Branch2.T, pr.Branch1.T)
	if err != nil {
		t.Fatal(err)
	}
	if cNormal.Cmp(cSwapped) == 0 {
		t.Fatal("swapping commitment order left the challenge unchanged")
	}

	// ComputeChallenge validates its inputs.
	if _, err := orproof.ComputeChallenge(p, []byte(sid), nil, y2, pr.Branch1.T, pr.Branch2.T); !errors.Is(err, orproof.ErrIllegalElement) {
		t.Fatalf("nil challenge key: expected ErrIllegalElement, got %v", err)
	}
	if _, err := orproof.ComputeChallenge(p, []byte(sid), y1, y2, big.NewInt(22), pr.Branch2.T); !errors.Is(err, orproof.ErrIllegalElement) {
		t.Fatalf("non-member commitment: expected ErrIllegalElement, got %v", err)
	}
}

// ---------------------------------------------------------------------------
// Tamper / malformed proof rejection
// ---------------------------------------------------------------------------

func TestOrproof_VerifyRejectsTamperedProofs(t *testing.T) {
	p, y1, y2 := opSmallKeySet(t)
	sid := "tamper"

	valid := func(seed int64) *orproof.Proof {
		return opMustProve(t, p, y1, y2, sid, orproof.HoldingFirst, 3, seed)
	}

	t.Run("mutated commitment still in subgroup", func(t *testing.T) {
		pr := valid(1)
		pr.Branch1.T = new(big.Int).Mul(pr.Branch1.T, p.G)
		pr.Branch1.T.Mod(pr.Branch1.T, p.P)
		if err := orproof.Verify(p, y1, y2, []byte(sid), pr); !errors.Is(err, orproof.ErrProofInvalid) {
			t.Fatalf("tampered T1: expected ErrProofInvalid, got %v", err)
		}
	})
	t.Run("mutated challenge", func(t *testing.T) {
		pr := valid(2)
		pr.Branch1.E = new(big.Int).Add(pr.Branch1.E, big.NewInt(1))
		pr.Branch1.E.Mod(pr.Branch1.E, p.Q)
		if err := orproof.Verify(p, y1, y2, []byte(sid), pr); !errors.Is(err, orproof.ErrProofInvalid) {
			t.Fatalf("tampered E1: expected ErrProofInvalid, got %v", err)
		}
	})
	t.Run("mutated response", func(t *testing.T) {
		pr := valid(3)
		pr.Branch2.Z = new(big.Int).Add(pr.Branch2.Z, big.NewInt(1))
		pr.Branch2.Z.Mod(pr.Branch2.Z, p.Q)
		if err := orproof.Verify(p, y1, y2, []byte(sid), pr); !errors.Is(err, orproof.ErrProofInvalid) {
			t.Fatalf("tampered Z2: expected ErrProofInvalid, got %v", err)
		}
	})
	t.Run("swapped sub-challenges break equations", func(t *testing.T) {
		pr := valid(4)
		pr.Branch1.E, pr.Branch2.E = pr.Branch2.E, pr.Branch1.E
		if err := orproof.Verify(p, y1, y2, []byte(sid), pr); !errors.Is(err, orproof.ErrProofInvalid) {
			t.Fatalf("swapped E values: expected ErrProofInvalid, got %v", err)
		}
	})
	t.Run("challenge sum mismatch", func(t *testing.T) {
		pr := valid(5)
		pr.Branch2.E = new(big.Int).Add(pr.Branch2.E, big.NewInt(3))
		pr.Branch2.E.Mod(pr.Branch2.E, p.Q)
		if err := orproof.Verify(p, y1, y2, []byte(sid), pr); !errors.Is(err, orproof.ErrProofInvalid) {
			t.Fatalf("sum mismatch: expected ErrProofInvalid, got %v", err)
		}
	})
}

func TestOrproof_ValidateRejectsMissingAndIllegalFields(t *testing.T) {
	p, y1, y2 := opSmallKeySet(t)
	base := opMustProve(t, p, y1, y2, "validate", orproof.HoldingSecond, 7, 9)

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
		{"T1 zero", func(pr *orproof.Proof) { pr.Branch1.T = big.NewInt(0) }, orproof.ErrIllegalElement},
		{"T2 non-member 22", func(pr *orproof.Proof) { pr.Branch2.T = big.NewInt(22) }, orproof.ErrIllegalElement},
		{"T1 equals modulus P", func(pr *orproof.Proof) { pr.Branch1.T = big.NewInt(23) }, orproof.ErrIllegalElement},
		{"T2 negative", func(pr *orproof.Proof) { pr.Branch2.T = big.NewInt(-3) }, orproof.ErrIllegalElement},
		{"E1 equals Q", func(pr *orproof.Proof) { pr.Branch1.E = big.NewInt(11) }, orproof.ErrInvalidScalar},
		{"E2 negative", func(pr *orproof.Proof) { pr.Branch2.E = big.NewInt(-1) }, orproof.ErrInvalidScalar},
		{"Z1 equals Q", func(pr *orproof.Proof) { pr.Branch1.Z = big.NewInt(11) }, orproof.ErrInvalidScalar},
		{"Z2 negative", func(pr *orproof.Proof) { pr.Branch2.Z = big.NewInt(-7) }, orproof.ErrInvalidScalar},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			pr := *base // shallow copy; mutated big.Int pointers are replaced, not mutated in place
			tc.mutate(&pr)
			err := pr.Validate(p)
			if !errors.Is(err, tc.want) {
				t.Fatalf("Validate: expected %v, got %v", tc.want, err)
			}
			// Verify must surface the same class instead of panicking.
			if err := orproof.Verify(p, y1, y2, []byte("validate"), &pr); !errors.Is(err, tc.want) && !errors.Is(err, orproof.ErrProofInvalid) {
				t.Fatalf("Verify after mutation: expected %v or ErrProofInvalid, got %v", tc.want, err)
			}
		})
	}

	var nilProof *orproof.Proof
	if err := nilProof.Validate(p); !errors.Is(err, orproof.ErrMissingField) {
		t.Fatalf("nil *Proof Validate: expected ErrMissingField, got %v", err)
	}
	if err := orproof.Verify(p, y1, y2, []byte("validate"), nilProof); !errors.Is(err, orproof.ErrMissingField) {
		t.Fatalf("Verify nil proof: expected ErrMissingField, got %v", err)
	}
}

// ---------------------------------------------------------------------------
// Canonical encoding / digest
// ---------------------------------------------------------------------------

func TestOrproof_EncodeDecodeRoundTrip(t *testing.T) {
	p, y1, y2 := opSmallKeySet(t)
	pr := opMustProve(t, p, y1, y2, "codec", orproof.HoldingFirst, 3, 61)

	data := pr.Encode()
	if len(data) == 0 {
		t.Fatal("empty encoding")
	}
	decoded, err := orproof.DecodeProof(data)
	if err != nil {
		t.Fatalf("DecodeProof: %v", err)
	}
	if decoded.Branch1.T.Cmp(pr.Branch1.T) != 0 ||
		decoded.Branch1.E.Cmp(pr.Branch1.E) != 0 ||
		decoded.Branch1.Z.Cmp(pr.Branch1.Z) != 0 ||
		decoded.Branch2.T.Cmp(pr.Branch2.T) != 0 ||
		decoded.Branch2.E.Cmp(pr.Branch2.E) != 0 ||
		decoded.Branch2.Z.Cmp(pr.Branch2.Z) != 0 {
		t.Fatal("decoded proof does not match original")
	}
	if decoded.Digest() != pr.Digest() {
		t.Fatal("digest changed after encode/decode round trip")
	}
	if err := orproof.Verify(p, y1, y2, []byte("codec"), decoded); err != nil {
		t.Fatalf("verify decoded proof: %v", err)
	}

	if _, err := orproof.DecodeProof([]byte("not a proof")); !errors.Is(err, orproof.ErrMalformedProof) {
		t.Fatalf("garbage encoding: expected ErrMalformedProof, got %v", err)
	}
	if _, err := orproof.DecodeProof(append(append([]byte{}, data...), 0x00)); !errors.Is(err, orproof.ErrMalformedProof) {
		t.Fatalf("trailing byte: expected ErrMalformedProof, got %v", err)
	}
	if _, err := orproof.DecodeProof(data[:len(data)-3]); !errors.Is(err, orproof.ErrMalformedProof) {
		t.Fatalf("truncated encoding: expected ErrMalformedProof, got %v", err)
	}
}
