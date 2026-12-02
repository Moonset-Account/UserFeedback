package merklesigner

import (
	"bytes"
	"errors"
	"sort"
	"sync"
)

// This file contains the SAMPLE per-leaf one-time signature primitive.
//
// It is a compact Winternitz-style hash-chain one-time signature (W-OTS,
// w=16 over a 256-bit message digest with a 3-nibble checksum). It exists to
// demonstrate the LeafSigner/LeafVerifier callbacks and to let the test suite
// prove that every leaf number is used at most once. It is deliberately small
// and dependency-free; it is not an audited production signature scheme.

const (
	otsW            = 16 // Winternitz parameter: nibbles
	otsChainLen     = 15 // f is applied at most 15 times
	otsMsgNibbles   = 64 // 32 message-digest bytes
	otsCksumNibbles = 3  // ceil(log16(64*15+1))
	otsChains       = otsMsgNibbles + otsCksumNibbles
)

// LeafSignature is the opaque per-leaf signature produced by a LeafSigner and
// checked by a LeafVerifier. The sample implementation fills every field;
// alternative implementations may treat the whole structure as an opaque
// carrier as long as both callbacks agree on its contents.
type LeafSignature struct {
	// Nibbles are the signed base-16 message digits, checksum included.
	Nibbles []byte
	// Values are the revealed hash-chain values, one per chain.
	Values [][]byte
	// Public is the full public chain-end bundle needed by a verifier that
	// holds only the tree root.
	Public [][]byte
}

// LeafSigner is the per-leaf signing callback supplied by the caller.
// Implementations MUST refuse to sign twice with the same leaf number: the
// whole scheme relies on each one-time key being used at most once.
type LeafSigner interface {
	SignLeaf(leafIndex int, msgDigest []byte) (LeafSignature, error)
}

// LeafVerifier checks a per-leaf signature against the 32-byte public key
// committed by the corresponding Merkle leaf.
type LeafVerifier interface {
	VerifyLeaf(leafPubKey, msgDigest []byte, sig LeafSignature) error
}

// LeafKeySource is an optional capability of a LeafSigner: exposing the
// public key committed at a leaf so the Signer can construct its tree.
type LeafKeySource interface {
	LeafPublicKey(leafIndex int) ([]byte, error)
}

// ErrLeafAlreadyUsed is returned when a one-time leaf is asked to sign twice.
var ErrLeafAlreadyUsed = errors.New("merklesigner: one-time leaf has already been used")

// SampleLeafSigner is the demonstration LeafSigner. All one-time key material
// is derived deterministically from a single seed, so the same seed always
// rebuilds the same tree and the same public keys.
//
// In addition to signing it records every leaf number it was actually invoked
// with (Usage / CallCount), which the tests use to assert the at-most-once
// rule across crash recovery.
type SampleLeafSigner struct {
	mu        sync.Mutex
	seed      []byte
	leafCount int
	used      map[int]struct{}
}

// NewSampleLeafSigner creates a sample signer for leafCount leaves.
func NewSampleLeafSigner(seed []byte, leafCount int) (*SampleLeafSigner, error) {
	if len(seed) != DigestSize {
		return nil, errors.New("merklesigner: seed must be DigestSize bytes")
	}
	if leafCount <= 0 {
		return nil, errors.New("merklesigner: leaf count must be positive")
	}
	seedCopy := make([]byte, len(seed))
	copy(seedCopy, seed)
	return &SampleLeafSigner{
		seed:      seedCopy,
		leafCount: leafCount,
		used:      make(map[int]struct{}),
	}, nil
}

// LeafPublicKey returns the 32-byte public key identifier committed at the
// given leaf.
func (s *SampleLeafSigner) LeafPublicKey(index int) ([]byte, error) {
	if index < 0 || index >= s.leafCount {
		return nil, errors.New("merklesigner: leaf index out of range")
	}
	bundle := s.publicBundle(index)
	parts := make([][]byte, 0, len(bundle)+1)
	parts = append(parts, []byte("OTS-PUBKEY"))
	parts = append(parts, bundle...)
	return Hash256(parts...), nil
}

// SignLeaf signs msgDigest with the one-time key at leafIndex.
func (s *SampleLeafSigner) SignLeaf(leafIndex int, msgDigest []byte) (LeafSignature, error) {
	if leafIndex < 0 || leafIndex >= s.leafCount {
		return LeafSignature{}, errors.New("merklesigner: leaf index out of range")
	}
	if len(msgDigest) != DigestSize {
		return LeafSignature{}, errors.New("merklesigner: message digest must be DigestSize bytes")
	}

	s.mu.Lock()
	if _, ok := s.used[leafIndex]; ok {
		s.mu.Unlock()
		return LeafSignature{}, ErrLeafAlreadyUsed
	}
	s.used[leafIndex] = struct{}{}
	s.mu.Unlock()

	digits := otsDigits(msgDigest)
	values := make([][]byte, otsChains)
	for i := 0; i < otsChains; i++ {
		secret := otsSecret(s.seed, leafIndex, i)
		values[i] = otsChain(secret, int(digits[i]))
	}
	return LeafSignature{
		Nibbles: digits,
		Values:  values,
		Public:  s.publicBundle(leafIndex),
	}, nil
}

// Usage returns the sorted list of leaf numbers this callback has signed with.
func (s *SampleLeafSigner) Usage() []int {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := make([]int, 0, len(s.used))
	for idx := range s.used {
		out = append(out, idx)
	}
	sort.Ints(out)
	return out
}

// CallCount returns how many times SignLeaf was invoked for leafIndex.
func (s *SampleLeafSigner) CallCount(leafIndex int) int {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.used[leafIndex]; ok {
		return 1
	}
	return 0
}

func (s *SampleLeafSigner) publicBundle(index int) [][]byte {
	bundle := make([][]byte, otsChains)
	for i := 0; i < otsChains; i++ {
		secret := otsSecret(s.seed, index, i)
		bundle[i] = otsChain(secret, otsChainLen)
	}
	return bundle
}

// SampleLeafVerifier is the stateless counterpart of SampleLeafSigner. It
// needs no secret material: everything required is carried in the signature
// and authenticated by the tree root.
type SampleLeafVerifier struct{}

// VerifyLeaf checks the hash-chain ends, the checksum and the public-key
// identifier against leafPubKey.
func (SampleLeafVerifier) VerifyLeaf(leafPubKey, msgDigest []byte, sig LeafSignature) error {
	if len(leafPubKey) != DigestSize || len(msgDigest) != DigestSize {
		return errors.New("merklesigner: digest arguments have wrong length")
	}
	if len(sig.Nibbles) != otsChains || len(sig.Values) != otsChains || len(sig.Public) != otsChains {
		return errors.New("merklesigner: malformed one-time signature")
	}
	for i := 0; i < otsChains; i++ {
		if int(sig.Nibbles[i]) >= otsW {
			return errors.New("merklesigner: signature digit out of range")
		}
		if len(sig.Values[i]) != DigestSize || len(sig.Public[i]) != DigestSize {
			return errors.New("merklesigner: malformed chain value")
		}
	}

	// Bind the signature to the exact presented message digest: the first 64
	// digits must be its nibbles.
	msgNibbles := messageNibbles(msgDigest)
	for i := 0; i < otsMsgNibbles; i++ {
		if sig.Nibbles[i] != msgNibbles[i] {
			return errors.New("merklesigner: signature does not cover the presented digest")
		}
	}

	// Recompute and compare the checksum digits.
	var checksum int
	for i := 0; i < otsMsgNibbles; i++ {
		checksum += otsChainLen - int(sig.Nibbles[i])
	}
	want := otsBase16(checksum, otsCksumNibbles)
	for i := 0; i < otsCksumNibbles; i++ {
		if sig.Nibbles[otsMsgNibbles+i] != want[i] {
			return errors.New("merklesigner: one-time signature checksum mismatch")
		}
	}

	// Every revealed chain value must hash forward to its committed chain end.
	for i := 0; i < otsChains; i++ {
		got := otsChain(sig.Values[i], otsChainLen-int(sig.Nibbles[i]))
		if !bytes.Equal(got, sig.Public[i]) {
			return errors.New("merklesigner: one-time chain verification failed")
		}
	}

	parts := make([][]byte, 0, len(sig.Public)+1)
	parts = append(parts, []byte("OTS-PUBKEY"))
	parts = append(parts, sig.Public...)
	if !bytes.Equal(Hash256(parts...), leafPubKey) {
		return errors.New("merklesigner: leaf public key mismatch")
	}
	return nil
}

// otsDigits expands a message digest into 64 message nibbles followed by a
// 3-nibble checksum.
func otsDigits(msgDigest []byte) []byte {
	msgNibbles := messageNibbles(msgDigest)
	digits := make([]byte, 0, otsChains)
	digits = append(digits, msgNibbles...)
	var checksum int
	for _, d := range msgNibbles {
		checksum += otsChainLen - int(d)
	}
	digits = append(digits, otsBase16(checksum, otsCksumNibbles)...)
	return digits
}

// messageNibbles splits a 32-byte digest into 64 big-endian nibbles.
func messageNibbles(msgDigest []byte) []byte {
	out := make([]byte, 0, otsMsgNibbles)
	for _, b := range msgDigest {
		out = append(out, b>>4, b&0x0f)
	}
	return out
}

// otsBase16 renders n as exactly count big-endian base-16 digits.
func otsBase16(n, count int) []byte {
	out := make([]byte, count)
	for i := count - 1; i >= 0; i-- {
		out[i] = byte(n % otsW)
		n /= otsW
	}
	return out
}

// otsChain applies the chain function f steps times.
func otsChain(start []byte, steps int) []byte {
	cur := make([]byte, len(start))
	copy(cur, start)
	for i := 0; i < steps; i++ {
		cur = Hash256([]byte("OTS-CHAIN"), cur)
	}
	return cur
}

// otsSecret derives the secret starting value of one hash chain.
func otsSecret(seed []byte, leafIndex, chainIndex int) []byte {
	return Hash256([]byte("OTS-SEED"), seed, encodeIndex(leafIndex), []byte{byte(chainIndex)})
}
