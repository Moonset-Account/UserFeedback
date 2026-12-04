// Package shufflecred implements an acceptance library for synthetic
// shuffle credentials over a small, input-supplied prime group.
//
// The protocol guards a two-leg shuffle of ElGamal-style binary
// ciphertexts (A, B) = (G^r, M*Y^r mod P):
//
//	Input list C0 --(permutation piL, re-randomization tL)--> Middle list C1
//	Middle list C1 --(permutation piR, re-randomization tR)--> Output list C2
//
// Every audit round first registers the SHA-256 digest of the current
// intermediate list, then accepts an Ed25519-authenticated challenge that
// names exactly one leg (input-to-middle or middle-to-output). The opened
// witness is a position-wise permutation plus one re-randomization exponent
// per destination position. A batch is confirmed only after every required
// side has a valid witness. The public receipt deliberately contains no
// permutation and no randomness.
package shufflecred

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"math/big"
	"sort"
)

// ErrInvalidParams is returned when the input-supplied group parameters
// fail validation.
var ErrInvalidParams = errors.New("shufflecred: invalid group parameters")

// GroupParams is the small prime group used by a batch. P is the prime
// modulus, G is a generator of the full multiplicative group modulo P
// (order P-1) and Y is the public key Y = G^X mod P. All three values are
// supplied by the caller ("输入给定的小素数群、生成元和公钥").
type GroupParams struct {
	P *big.Int `json:"p"`
	G *big.Int `json:"g"`
	Y *big.Int `json:"y"`
}

// Order returns the group order P-1 for a validated generator.
func (p GroupParams) Order() *big.Int {
	return new(big.Int).Sub(p.P, big.NewInt(1))
}

// Validate checks that P is prime, G is a primitive root modulo P and Y is
// a non-zero group element. The trial-factorization used for the primitive
// root test is practical because the task mandates a small prime group.
func (p GroupParams) Validate() error {
	if p.P == nil || p.G == nil || p.Y == nil {
		return fmt.Errorf("%w: P, G and Y must be non-nil", ErrInvalidParams)
	}
	one := big.NewInt(1)
	two := big.NewInt(2)
	if p.P.Cmp(two) <= 0 {
		return fmt.Errorf("%w: P must be a prime greater than 2", ErrInvalidParams)
	}
	if !p.P.ProbablyPrime(24) {
		return fmt.Errorf("%w: P=%s is not prime", ErrInvalidParams, p.P.String())
	}
	if p.G.Cmp(two) < 0 || p.G.Cmp(p.P) >= 0 {
		return fmt.Errorf("%w: G must satisfy 2 <= G < P", ErrInvalidParams)
	}
	if p.Y.Sign() <= 0 || p.Y.Cmp(p.P) >= 0 {
		return fmt.Errorf("%w: Y must satisfy 1 <= Y < P", ErrInvalidParams)
	}

	pMinus1 := new(big.Int).Sub(p.P, one)
	for _, q := range distinctPrimeFactors(pMinus1) {
		exponent := new(big.Int).Quo(pMinus1, q)
		got := new(big.Int).Exp(p.G, exponent, p.P)
		if got.Cmp(one) == 0 {
			return fmt.Errorf("%w: G=%s is not a generator modulo P=%s (G^((P-1)/%s)=1)",
				ErrInvalidParams, p.G.String(), p.P.String(), q.String())
		}
	}
	return nil
}

// ParamsDigest returns a stable hex digest of the group parameters.
func (p GroupParams) ParamsDigest() string {
	h := sha256.New()
	writeDomain(h, "shufflecred/params/v1")
	writeBigFrame(h, p.P)
	writeBigFrame(h, p.G)
	writeBigFrame(h, p.Y)
	return hex.EncodeToString(h.Sum(nil))
}

// distinctPrimeFactors returns the distinct prime factors of n in ascending
// order. n is expected to be small (small-prime group requirement).
func distinctPrimeFactors(n *big.Int) []*big.Int {
	var factors []*big.Int
	zero := big.NewInt(0)
	one := big.NewInt(1)
	d := new(big.Int).Set(twoBig)
	rem := new(big.Int).Set(n)
	for rem.Cmp(one) > 0 {
		if new(big.Int).Mod(rem, d).Cmp(zero) == 0 {
			factors = append(factors, new(big.Int).Set(d))
			for new(big.Int).Mod(rem, d).Cmp(zero) == 0 {
				rem.Quo(rem, d)
			}
		}
		d.Add(d, one)
		// Guard against a pathological large input: once d*d > rem the
		// remaining rem is prime.
		d2 := new(big.Int).Mul(d, d)
		if d2.Cmp(rem) > 0 {
			break
		}
	}
	if rem.Cmp(one) > 0 {
		factors = append(factors, new(big.Int).Set(rem))
	}
	// Sort for deterministic diagnostics.
	sort.Slice(factors, func(i, j int) bool { return factors[i].Cmp(factors[j]) < 0 })
	return factors
}

var twoBig = big.NewInt(2)

// Ciphertext is the synthetic binary (two-component) ElGamal-style
// ciphertext: A = G^r mod P and B = M * Y^r mod P.
type Ciphertext struct {
	A *big.Int `json:"a"`
	B *big.Int `json:"b"`
}

// validFor reports whether both components are canonical non-zero residues
// modulo p.
func (c Ciphertext) validFor(p GroupParams) bool {
	if c.A == nil || c.B == nil {
		return false
	}
	if c.A.Sign() <= 0 || c.A.Cmp(p.P) >= 0 {
		return false
	}
	if c.B.Sign() <= 0 || c.B.Cmp(p.P) >= 0 {
		return false
	}
	return true
}

// DigestCiphertexts returns the canonical SHA-256 digest of a ciphertext
// list. Encoding is length-framed and position-preserving: two lists with
// the same multiset of ciphertexts in different positions digest
// differently, and equal-valued entries remain distinct positions.
func DigestCiphertexts(list []Ciphertext) [sha256.Size]byte {
	h := sha256.New()
	writeDomain(h, "shufflecred/ciphertext-list/v1")
	var lenBuf [8]byte
	binary.BigEndian.PutUint64(lenBuf[:], uint64(len(list)))
	_, _ = h.Write(lenBuf[:])
	for _, c := range list {
		writeBigFrame(h, c.A)
		writeBigFrame(h, c.B)
	}
	var out [sha256.Size]byte
	copy(out[:], h.Sum(nil))
	return out
}

// DigestCiphertextsHex is DigestCiphertexts rendered as lowercase hex.
func DigestCiphertextsHex(list []Ciphertext) string {
	sum := DigestCiphertexts(list)
	return hex.EncodeToString(sum[:])
}

func writeDomain(w io.Writer, domain string) {
	var frame [4]byte
	binary.BigEndian.PutUint32(frame[:], uint32(len(domain)))
	_, _ = w.Write(frame[:])
	_, _ = w.Write([]byte(domain))
}

func writeBigFrame(w io.Writer, v *big.Int) {
	if v == nil {
		var frame [4]byte
		_, _ = w.Write(frame[:])
		return
	}
	b := v.Bytes()
	var frame [4]byte
	binary.BigEndian.PutUint32(frame[:], uint32(len(b)))
	_, _ = w.Write(frame[:])
	_, _ = w.Write(b)
}

func writeBytesFrame(buf *bytes.Buffer, b []byte) {
	var frame [4]byte
	binary.BigEndian.PutUint32(frame[:], uint32(len(b)))
	buf.Write(frame[:])
	buf.Write(b)
}

func writeUint64Frame(buf *bytes.Buffer, v uint64) {
	var frame [8]byte
	binary.BigEndian.PutUint64(frame[:], v)
	buf.Write(frame[:])
}

func writeInt64Frame(buf *bytes.Buffer, v int64) {
	var frame [8]byte
	binary.BigEndian.PutUint64(frame[:], uint64(v))
	buf.Write(frame[:])
}
