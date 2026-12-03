// Package orproof implements a two-branch ("either-or") discrete-log
// possession proof for a local identity verifier.
//
// The verifier works over a multiplicative subgroup of prime order Q inside
// Z_P^*, with generator G, and registers two public keys
//
//	Y1 = G^x1 mod P,  Y2 = G^x2 mod P
//
// where the user knows exactly one of the secrets x1, x2. A public proof is
// two Schnorr branches (T_i, e_i, z_i) satisfying
//
//	G^z_i == T_i * Y_i^e_i (mod P)
//	e1 + e2 == C (mod Q)
//
// with the single whole challenge C derived by SHA-256 over the length-prefixed
// session identifier, the two public keys and the two commitments, hashed in
// that fixed order. The proof message contains no branch flag: the branch the
// prover can answer is hidden by the standard Cramer-Damgård-Schoenmakers
// disjunction construction (one real Schnorr branch plus one simulated branch).
//
// The package is dependency-free (Go standard library only) and every random
// value is drawn from an injected io.Reader so proofs are reproducible in tests.
package orproof

import (
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"math"
	"math/big"
)

// Sentinel errors. Callers should use errors.Is to match classes of failure.
var (
	// ErrInvalidParams means the group parameters are missing or do not
	// describe a prime-order subgroup with a generator of order Q.
	ErrInvalidParams = errors.New("orproof: invalid group parameters")
	// ErrIllegalElement means a group element is nil, out of the canonical
	// range [1, P) or not a member of the order-Q subgroup.
	ErrIllegalElement = errors.New("orproof: illegal group element")
	// ErrInvalidScalar means a challenge/response scalar is nil or outside
	// the canonical range [0, Q).
	ErrInvalidScalar = errors.New("orproof: scalar out of range [0,Q)")
	// ErrMissingField means a required proof or session field is absent.
	ErrMissingField = errors.New("orproof: missing required field")
	// ErrMalformedProof means a canonical proof encoding cannot be parsed.
	ErrMalformedProof = errors.New("orproof: malformed proof encoding")
)

var (
	bigZero = big.NewInt(0)
	bigOne  = big.NewInt(1)
)

// Params describes the prime-order multiplicative subgroup used by a proof.
// All fields are treated as immutable after construction.
type Params struct {
	// P is the prime modulus of the ambient field Z_P.
	P *big.Int
	// Q is the prime order of the subgroup; Q divides P-1.
	Q *big.Int
	// G is a generator of the subgroup of order Q.
	G *big.Int
}

// NewParams validates and copies p, q, g into a Params value.
//
// It requires P and Q to be probable primes, Q | P-1, 1 < G < P and
// G^Q == 1 (mod P). Because Q is prime and G != 1, the last condition implies
// that G has exactly order Q.
func NewParams(p, q, g *big.Int) (*Params, error) {
	if p == nil || q == nil || g == nil {
		return nil, fmt.Errorf("%w: nil parameter", ErrInvalidParams)
	}
	P := new(big.Int).Set(p)
	Q := new(big.Int).Set(q)
	G := new(big.Int).Set(g)

	if P.Sign() <= 0 || Q.Sign() <= 0 || G.Sign() <= 0 {
		return nil, fmt.Errorf("%w: parameters must be positive", ErrInvalidParams)
	}
	if !P.ProbablyPrime(32) {
		return nil, fmt.Errorf("%w: P is not prime", ErrInvalidParams)
	}
	if !Q.ProbablyPrime(32) {
		return nil, fmt.Errorf("%w: Q is not prime", ErrInvalidParams)
	}
	if Q.Cmp(P) >= 0 {
		return nil, fmt.Errorf("%w: Q must be smaller than P", ErrInvalidParams)
	}
	pm1 := new(big.Int).Sub(P, bigOne)
	if new(big.Int).Mod(pm1, Q).Sign() != 0 {
		return nil, fmt.Errorf("%w: Q does not divide P-1", ErrInvalidParams)
	}
	if G.Cmp(bigOne) <= 0 || G.Cmp(P) >= 0 {
		return nil, fmt.Errorf("%w: G must satisfy 1 < G < P", ErrInvalidParams)
	}
	if new(big.Int).Exp(G, Q, P).Cmp(bigOne) != 0 {
		return nil, fmt.Errorf("%w: G^Q != 1 mod P", ErrInvalidParams)
	}
	return &Params{P: P, Q: Q, G: G}, nil
}

// MustNewParams is NewParams that panics on error; intended for tests and
// statically known small groups.
func MustNewParams(p, q, g int64) *Params {
	pr, err := NewParams(big.NewInt(p), big.NewInt(q), big.NewInt(g))
	if err != nil {
		panic(err)
	}
	return pr
}

// SmallParams returns the tiny synthetic group P=23, Q=11, G=2.
//
// 2 has order exactly 11 modulo 23 because 2^11 == 1 (mod 23) and 11 is
// prime. It is intended for local tests and demonstrations, not security.
func SmallParams() (*Params, error) {
	return NewParams(big.NewInt(23), big.NewInt(11), big.NewInt(2))
}

// MustSmallParams returns SmallParams or panics.
func MustSmallParams() *Params {
	pr, err := SmallParams()
	if err != nil {
		panic(err)
	}
	return pr
}

// elementSize is the fixed width in bytes used to encode every field element
// for the challenge hash and canonical encodings.
func (pr *Params) elementSize() int {
	return (pr.P.BitLen() + 7) / 8
}

// CheckElement reports whether v is a canonical member of the order-Q
// subgroup: non-nil, 0 < v < P and v^Q == 1 (mod P).
func (pr *Params) CheckElement(v *big.Int) error {
	if pr == nil {
		return fmt.Errorf("%w: nil params", ErrIllegalElement)
	}
	if v == nil {
		return fmt.Errorf("%w: nil element", ErrIllegalElement)
	}
	if v.Sign() <= 0 || v.Cmp(pr.P) >= 0 {
		return fmt.Errorf("%w: %s outside canonical range [1,P)", ErrIllegalElement, v.String())
	}
	if new(big.Int).Exp(v, pr.Q, pr.P).Cmp(bigOne) != 0 {
		return fmt.Errorf("%w: %s is not in the order-Q subgroup", ErrIllegalElement, v.String())
	}
	return nil
}

// CheckScalar reports whether s is a canonical challenge/response scalar in
// [0, Q).
func (pr *Params) CheckScalar(s *big.Int) error {
	if pr == nil {
		return fmt.Errorf("%w: nil params", ErrInvalidScalar)
	}
	if s == nil {
		return fmt.Errorf("%w: nil scalar", ErrInvalidScalar)
	}
	if s.Sign() < 0 || s.Cmp(pr.Q) >= 0 {
		return fmt.Errorf("%w: %s", ErrInvalidScalar, s.String())
	}
	return nil
}

// writeElement writes v as a fixed-width big-endian field element. The caller
// has already validated that 0 <= v < P, so the buffer always fits.
func writeElement(w io.Writer, pr *Params, v *big.Int) error {
	buf := make([]byte, pr.elementSize())
	v.FillBytes(buf)
	_, err := w.Write(buf)
	return err
}

// lengthPrefix writes a uint32 big-endian length prefix followed by data.
func writeLengthPrefixed(w io.Writer, data []byte) error {
	if len(data) > math.MaxUint32 {
		return fmt.Errorf("orproof: session identifier too long")
	}
	var prefix [4]byte
	binary.BigEndian.PutUint32(prefix[:], uint32(len(data)))
	if _, err := w.Write(prefix[:]); err != nil {
		return err
	}
	_, err := w.Write(data)
	return err
}

// ComputeChallenge derives the single whole challenge C in Z_Q as
//
//	C = SHA-256( u32be(len(sessionID)) || sessionID
//	               || encode(Y1) || encode(Y2) || encode(T1) || encode(T2) ) mod Q
//
// where every group element is encoded as a fixed-width big-endian byte string
// of width ceil(bitlen(P)/8). The field order is part of the protocol and must
// not be changed.
func ComputeChallenge(pr *Params, sessionID []byte, y1, y2, t1, t2 *big.Int) (*big.Int, error) {
	if pr == nil {
		return nil, ErrInvalidParams
	}
	elements := []*big.Int{y1, y2, t1, t2}
	names := []string{"Y1", "Y2", "T1", "T2"}
	for i, v := range elements {
		if err := pr.CheckElement(v); err != nil {
			return nil, fmt.Errorf("challenge input %s: %w", names[i], err)
		}
	}
	h := sha256.New()
	if err := writeLengthPrefixed(h, sessionID); err != nil {
		return nil, err
	}
	for _, v := range elements {
		if err := writeElement(h, pr, v); err != nil {
			return nil, err
		}
	}
	digest := h.Sum(nil)
	c := new(big.Int).SetBytes(digest)
	return c.Mod(c, pr.Q), nil
}

// randomScalar draws a uniformly distributed scalar in [0, Q) from rnd using
// rejection sampling over whole 8*b-bit blocks so the reduction modulo Q is
// unbiased.
func randomScalar(q *big.Int, rnd io.Reader) (*big.Int, error) {
	if rnd == nil {
		return nil, errors.New("orproof: nil random source")
	}
	byteLen := (q.BitLen() + 7) / 8
	if byteLen <= 0 {
		return nil, fmt.Errorf("orproof: invalid order Q=%s", q.String())
	}
	limit := new(big.Int).Lsh(bigOne, uint(8*byteLen))
	remainder := new(big.Int).Mod(limit, q)
	// threshold = largest multiple of Q not exceeding 2^(8*byteLen).
	threshold := new(big.Int).Sub(limit, remainder)
	raw := make([]byte, byteLen)
	for {
		if _, err := io.ReadFull(rnd, raw); err != nil {
			return nil, fmt.Errorf("orproof: reading random scalar: %w", err)
		}
		x := new(big.Int).SetBytes(raw)
		if x.Cmp(threshold) < 0 {
			return new(big.Int).Mod(x, q), nil
		}
	}
}

// randomNonZeroScalar draws a uniform scalar in [1, Q).
func randomNonZeroScalar(q *big.Int, rnd io.Reader) (*big.Int, error) {
	for {
		s, err := randomScalar(q, rnd)
		if err != nil {
			return nil, err
		}
		if s.Sign() != 0 {
			return s, nil
		}
	}
}

// GenerateKeyPair creates a fresh registered key pair (secret x, public
// Y = G^x mod P) with x uniform in [1, Q).
func GenerateKeyPair(pr *Params, rnd io.Reader) (secret, public *big.Int, err error) {
	if pr == nil {
		return nil, nil, ErrInvalidParams
	}
	secret, err = randomNonZeroScalar(pr.Q, rnd)
	if err != nil {
		return nil, nil, err
	}
	public = new(big.Int).Exp(pr.G, secret, pr.P)
	return secret, public, nil
}
