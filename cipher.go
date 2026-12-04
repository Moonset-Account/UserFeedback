package shufflecred

import (
	crand "crypto/rand"
	"fmt"
	"math/big"
	mrand "math/rand"
)

// ReRandomize applies the mandated re-randomization to a binary ciphertext:
// the first component is multiplied by G^t mod P and the second component by
// Y^t mod P, using the SAME exponent t for both components. The underlying
// plaintext is preserved.
func ReRandomize(p GroupParams, c Ciphertext, t *big.Int) (Ciphertext, error) {
	if err := p.Validate(); err != nil {
		return Ciphertext{}, err
	}
	if !c.validFor(p) {
		return Ciphertext{}, fmt.Errorf("shufflecred: malformed ciphertext component")
	}
	if t == nil || t.Sign() < 0 {
		return Ciphertext{}, fmt.Errorf("shufflecred: re-randomization exponent must be non-negative")
	}
	order := p.Order()
	e := new(big.Int).Mod(t, order)

	gPow := new(big.Int).Exp(p.G, e, p.P)
	yPow := new(big.Int).Exp(p.Y, e, p.P)

	a := new(big.Int).Mul(c.A, gPow)
	a.Mod(a, p.P)
	b := new(big.Int).Mul(c.B, yPow)
	b.Mod(b, p.P)
	return Ciphertext{A: a, B: b}, nil
}

// EncryptCiphertext builds a synthetic ElGamal-style binary ciphertext of
// message M under public key Y with randomness r:
//
//	A = G^r mod P, B = M * Y^r mod P.
//
// M and r must be valid non-zero field/exponent values.
func EncryptCiphertext(p GroupParams, message, r *big.Int) (Ciphertext, error) {
	if err := p.Validate(); err != nil {
		return Ciphertext{}, err
	}
	if message == nil || message.Sign() <= 0 || message.Cmp(p.P) >= 0 {
		return Ciphertext{}, fmt.Errorf("shufflecred: message must be in [1, P-1]")
	}
	if r == nil || r.Sign() < 0 {
		return Ciphertext{}, fmt.Errorf("shufflecred: encryption randomness must be non-negative")
	}
	order := p.Order()
	re := new(big.Int).Mod(r, order)
	a := new(big.Int).Exp(p.G, re, p.P)
	yPow := new(big.Int).Exp(p.Y, re, p.P)
	b := new(big.Int).Mul(message, yPow)
	b.Mod(b, p.P)
	return Ciphertext{A: a, B: b}, nil
}

// DecryptCiphertext recovers M = B * (A^X)^(-1) mod P using the private key
// X. It exists so synthetic tests can prove that a shuffle chain preserves
// plaintext contents; the acceptance library itself never needs X.
func DecryptCiphertext(p GroupParams, x *big.Int, c Ciphertext) (*big.Int, error) {
	if err := p.Validate(); err != nil {
		return nil, err
	}
	if x == nil || x.Sign() < 0 || x.Cmp(p.Order()) >= 0 {
		return nil, fmt.Errorf("shufflecred: invalid private exponent")
	}
	if !c.validFor(p) {
		return nil, fmt.Errorf("shufflecred: malformed ciphertext component")
	}
	shared := new(big.Int).Exp(c.A, x, p.P)
	inv := new(big.Int).ModInverse(shared, p.P)
	if inv == nil {
		return nil, fmt.Errorf("shufflecred: no inverse for shared secret")
	}
	m := new(big.Int).Mul(c.B, inv)
	m.Mod(m, p.P)
	return m, nil
}

// GenerateKeypair synthesizes a key pair for the input group: X is a uniform
// exponent in [1, P-2] and Y = G^X mod P. rng may be nil, in which case a
// math/rand source seeded from crypto/rand is used.
func GenerateKeypair(p GroupParams, rng *mrand.Rand) (x, y *big.Int, err error) {
	// Validate the modulus and generator even though Y is the value being
	// generated; a placeholder Y passes the range check for the base group.
	base := GroupParams{P: p.P, G: p.G, Y: bigNewInt(1)}
	if err := base.Validate(); err != nil {
		return nil, nil, err
	}
	order := p.Order() // P-1
	if rng == nil {
		rng = mrand.New(mrand.NewSource(cryptoRandSeed()))
	}
	x, err = randBigInt(rng, new(big.Int).Sub(order, bigNewInt(1))) // [0, P-3]
	if err != nil {
		return nil, nil, err
	}
	if x.Sign() == 0 {
		x = bigNewInt(1)
	}
	y = new(big.Int).Exp(p.G, x, p.P)
	return x, y, nil
}

// BuildShuffle produces the destination list of one shuffle leg. The
// permutation is position-oriented: Perm[j] is the source position that
// feeds destination position j, and Rands[j] is the re-randomization
// exponent applied at destination position j. It verifies the permutation
// is a bijection and all lengths/exponents before computing.
func BuildShuffle(p GroupParams, src []Ciphertext, perm []int, rands []*big.Int) ([]Ciphertext, error) {
	if err := p.Validate(); err != nil {
		return nil, err
	}
	n := len(src)
	if len(perm) != n || len(rands) != n {
		return nil, fmt.Errorf("shufflecred: length mismatch: src=%d perm=%d rands=%d", n, len(perm), len(rands))
	}
	if !IsBijection(perm, n) {
		return nil, fmt.Errorf("shufflecred: permutation is not a bijection over %d positions", n)
	}
	dst := make([]Ciphertext, n)
	for j := 0; j < n; j++ {
		out, err := ReRandomize(p, src[perm[j]], rands[j])
		if err != nil {
			return nil, fmt.Errorf("position %d: %w", j, err)
		}
		dst[j] = out
	}
	return dst, nil
}

// IsBijection reports whether perm contains every index in [0, n) exactly
// once. The check is purely positional and never compares ciphertext
// values, so equal-valued ciphertexts do not affect it.
func IsBijection(perm []int, n int) bool {
	if len(perm) != n {
		return false
	}
	seen := make([]bool, n)
	for _, v := range perm {
		if v < 0 || v >= n || seen[v] {
			return false
		}
		seen[v] = true
	}
	for _, ok := range seen {
		if !ok {
			return false
		}
	}
	return true
}

// RandomPermutation returns a uniformly random bijection of [0, n).
func RandomPermutation(n int, rng *mrand.Rand) []int {
	perm := make([]int, n)
	for i := range perm {
		perm[i] = i
	}
	for i := n - 1; i > 0; i-- {
		j := rng.Intn(i + 1)
		perm[i], perm[j] = perm[j], perm[i]
	}
	return perm
}

// RandomExponents returns n independent non-negative exponents in
// [0, modulus-1).
func RandomExponents(n int, modulus *big.Int, rng *mrand.Rand) []*big.Int {
	out := make([]*big.Int, n)
	for i := 0; i < n; i++ {
		e, err := randBigInt(rng, modulus)
		if err != nil {
			out[i] = bigNewInt(0)
			continue
		}
		out[i] = e
	}
	return out
}

func randBigInt(rng *mrand.Rand, bound *big.Int) (*big.Int, error) {
	if bound.Sign() <= 0 {
		return nil, fmt.Errorf("shufflecred: non-positive random bound")
	}
	if bound.IsInt64() {
		return bigNewInt(rng.Int63n(bound.Int64())), nil
	}
	// General path for large bounds: fill enough bytes, mask to bitLen
	// bits and reject values outside [0, bound).
	bitLen := bound.BitLen()
	nbytes := (bitLen + 7) / 8
	buf := make([]byte, nbytes)
	mask := new(big.Int).Sub(new(big.Int).Lsh(bigNewInt(1), uint(bitLen)), bigNewInt(1))
	for {
		if _, err := rng.Read(buf); err != nil {
			return nil, err
		}
		v := new(big.Int).SetBytes(buf)
		v.And(v, mask)
		if v.Cmp(bound) < 0 {
			return v, nil
		}
	}
}

func cryptoRandSeed() int64 {
	var b [8]byte
	if _, err := crand.Read(b[:]); err != nil {
		return 1
	}
	return int64(b[0])<<56 | int64(b[1])<<48 | int64(b[2])<<40 | int64(b[3])<<32 |
		int64(b[4])<<24 | int64(b[5])<<16 | int64(b[6])<<8 | int64(b[7])
}

func bigNewInt(v int64) *big.Int { return big.NewInt(v) }
