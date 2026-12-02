// Package merklesigner implements an offline Merkle-tree signer with a
// crash-resilient two-medium state:
//
//   - a non-revertible counter that reserves one-time signature leaf numbers,
//   - an ordinary record area that stores sealed request receipts.
//
// The two media may lose power independently. Recovery never reuses a leaf
// number whose reservation was committed on the counter, and never invokes the
// per-leaf signing callback more than once for any given leaf number.
package merklesigner

import (
	"crypto/sha256"
	"encoding/binary"
	"errors"
)

// DigestSize is the length in bytes of every digest handled by this package.
const DigestSize = sha256.Size

// Domain separation prefixes keep hashing contexts distinct.
const (
	domainLeaf = 0x00 // hash of a leaf public key
	domainNode = 0x01 // hash of an internal Merkle node
)

// Hash256 is the only hash function used by this package.
func Hash256(data ...[]byte) []byte {
	h := sha256.New()
	for _, part := range data {
		h.Write(part)
	}
	return h.Sum(nil)
}

func hashLeaf(pubKey []byte) []byte {
	return Hash256([]byte{domainLeaf}, pubKey)
}

func hashNode(left, right []byte) []byte {
	return Hash256([]byte{domainNode}, left, right)
}

func encodeIndex(index int) []byte {
	buf := make([]byte, 8)
	binary.BigEndian.PutUint64(buf, uint64(index))
	return buf
}

// PathNode is one level of a Merkle authentication path: the sibling digest
// and the side on which the sibling sits relative to the authenticated node.
type PathNode struct {
	// Side is SideLeft when the sibling is the left child (the authenticated
	// node is the right child), and SideRight otherwise.
	Side byte
	// Sibling is the digest of the sibling node.
	Sibling []byte
}

// Sibling side markers.
const (
	SideLeft  byte = 0
	SideRight byte = 1
)

// Tree is an immutable, fixed-size complete binary Merkle tree whose leaves
// authenticate one-time signature public keys.
type Tree struct {
	leafCount int
	// leafPubKeys are the original 32-byte public key identifiers.
	leafPubKeys [][]byte
	// levels[0] holds leaf hashes, levels[h] holds the hashes at height h;
	// the last level contains exactly one digest, the tree root.
	levels [][][]byte
}

// NewTree builds a complete binary Merkle tree over leafCount public keys.
// leafCount must be a positive power of two and every key must be DigestSize
// bytes long.
func NewTree(leafPubKeys [][]byte) (*Tree, error) {
	n := len(leafPubKeys)
	if n <= 0 {
		return nil, errors.New("merklesigner: tree needs at least one leaf")
	}
	if n&(n-1) != 0 {
		return nil, errors.New("merklesigner: leaf count must be a power of two")
	}
	for _, key := range leafPubKeys {
		if len(key) != DigestSize {
			return nil, errors.New("merklesigner: leaf public key has wrong digest length")
		}
	}

	levelCount := 0
	for size := n; size > 1; size >>= 1 {
		levelCount++
	}
	levels := make([][][]byte, levelCount+1)
	levels[0] = make([][]byte, n)
	for i, key := range leafPubKeys {
		levels[0][i] = hashLeaf(key)
	}
	prev := levels[0]
	for h := 1; h <= levelCount; h++ {
		next := make([][]byte, len(prev)/2)
		for i := range next {
			next[i] = hashNode(prev[2*i], prev[2*i+1])
		}
		levels[h] = next
		prev = next
	}
	storedKeys := make([][]byte, n)
	for i, key := range leafPubKeys {
		storedKeys[i] = cloneDigest(key)
	}
	return &Tree{leafCount: n, leafPubKeys: storedKeys, levels: levels}, nil
}

// LeafCount returns the number of leaves.
func (t *Tree) LeafCount() int { return t.leafCount }

// Root returns a copy of the tree root digest.
func (t *Tree) Root() []byte {
	rootLevel := t.levels[len(t.levels)-1][0]
	out := make([]byte, len(rootLevel))
	copy(out, rootLevel)
	return out
}

// LeafDigest returns a copy of the on-tree digest for leaf index.
func (t *Tree) LeafDigest(index int) ([]byte, error) {
	if index < 0 || index >= t.leafCount {
		return nil, errors.New("merklesigner: leaf index out of range")
	}
	out := make([]byte, DigestSize)
	copy(out, t.levels[0][index])
	return out, nil
}

// LeafPublicKey returns a copy of the one-time public key identifier committed
// at leaf index (the pre-image of LeafDigest).
func (t *Tree) LeafPublicKey(index int) ([]byte, error) {
	if index < 0 || index >= t.leafCount {
		return nil, errors.New("merklesigner: leaf index out of range")
	}
	return cloneDigest(t.leafPubKeys[index]), nil
}

// AuthPath returns the sibling digests and their sides from leaf index up to
// (but not including) the root.
func (t *Tree) AuthPath(index int) ([]PathNode, error) {
	if index < 0 || index >= t.leafCount {
		return nil, errors.New("merklesigner: leaf index out of range")
	}
	path := make([]PathNode, 0, len(t.levels)-1)
	pos := index
	for h := 0; h < len(t.levels)-1; h++ {
		if pos&1 == 0 {
			// pos is the left child: sibling sits on the right.
			path = append(path, PathNode{Side: SideRight, Sibling: cloneDigest(t.levels[h][pos+1])})
		} else {
			// pos is the right child: sibling sits on the left.
			path = append(path, PathNode{Side: SideLeft, Sibling: cloneDigest(t.levels[h][pos-1])})
		}
		pos >>= 1
	}
	return path, nil
}

func cloneDigest(in []byte) []byte {
	out := make([]byte, len(in))
	copy(out, in)
	return out
}
