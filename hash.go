package securepage

import (
	"crypto/sha256"
	"encoding/binary"
)

// Hash is a SHA-256 Merkle node digest.
type Hash [sha256.Size]byte

// Side identifies the position of a proof sibling relative to the path from
// the leaf to the root.
type Side uint8

const (
	// SideLeft means the sibling node is the left child.
	SideLeft Side = iota
	// SideRight means the sibling node is the right child.
	SideRight
)

const (
	leafHashDomain     byte = 0x10
	internalHashDomain byte = 0x20
)

// LeafHash binds a fixed-length page's content to its zero-based page
// number. The length is included as well so that calls with different page
// sizes cannot produce an ambiguous leaf preimage.
func LeafHash(pageIndex uint64, page []byte) Hash {
	h := sha256.New()
	h.Write([]byte{leafHashDomain})

	var length [8]byte
	binary.BigEndian.PutUint64(length[:], pageIndex)
	h.Write(length[:])
	binary.BigEndian.PutUint64(length[:], uint64(len(page)))
	h.Write(length[:])
	h.Write(page)

	var out Hash
	copy(out[:], h.Sum(nil))
	return out
}

// InternalHash binds two ordered child hashes. The order is part of the
// preimage: swapping the left and right subtrees changes the parent hash.
func InternalHash(left, right Hash) Hash {
	h := sha256.New()
	h.Write([]byte{internalHashDomain})
	h.Write(left[:])
	h.Write(right[:])

	var out Hash
	copy(out[:], h.Sum(nil))
	return out
}

// MerkleRoot returns the root of a complete power-of-two leaf vector.
func MerkleRoot(leaves []Hash) Hash {
	if len(leaves) == 0 {
		panic("securepage: Merkle root requires at least one leaf")
	}
	if len(leaves)&(len(leaves)-1) != 0 {
		panic("securepage: Merkle tree leaf count must be a power of two")
	}

	level := leaves
	for len(level) > 1 {
		next := make([]Hash, len(level)/2)
		for i := 0; i < len(level); i += 2 {
			next[i/2] = InternalHash(level[i], level[i+1])
		}
		level = next
	}
	return level[0]
}

// merkleProof builds a bottom-up inclusion proof for leaves[index].
func merkleProof(leaves []Hash, index uint64) (*Proof, error) {
	n := uint64(len(leaves))
	if index >= n {
		return nil, ErrPageIndexOutOfRange
	}
	if n&(n-1) != 0 {
		return nil, ErrInvalidTreeSize
	}

	proof := &Proof{
		Index:    index,
		NumPages: n,
		Steps:    make([]ProofStep, 0, depthForCount(n)),
	}

	pos := int(index)
	level := leaves
	for len(level) > 1 {
		siblingPos := pos ^ 1
		step := ProofStep{Node: level[siblingPos]}
		if pos&1 == 0 {
			// The current node is the left child, so its sibling is on the right.
			step.Side = SideRight
		} else {
			// The current node is the right child, so its sibling is on the left.
			step.Side = SideLeft
		}
		proof.Steps = append(proof.Steps, step)

		next := make([]Hash, len(level)/2)
		for i := 0; i < len(level); i += 2 {
			next[i/2] = InternalHash(level[i], level[i+1])
		}
		level = next
		pos /= 2
	}

	proof.Root = level[0]
	proof.Depth = len(proof.Steps)
	return proof, nil
}

func depthForCount(n uint64) int {
	depth := 0
	for n > 1 {
		n >>= 1
		depth++
	}
	return depth
}
