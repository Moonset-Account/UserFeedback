package securepage

import (
	"encoding/hex"
	"fmt"
	"math/bits"
)

// ProofStep is one sibling node on the path from a leaf to the root. Steps
// are ordered from the leaf upward.
type ProofStep struct {
	// Side is the position of Node relative to the path node at this level.
	Side Side

	// Node is the sibling hash.
	Node Hash
}

// Proof is a read/inclusion proof for one fixed-length page at one committed
// Merkle root.
type Proof struct {
	// Version is the committed store version that produced this proof.
	Version uint64

	// Root is the Merkle root for Version. A verifier should compare it with
	// the root it independently confirmed.
	Root Hash

	// Index is the zero-based page number.
	Index uint64

	// NumPages is the power-of-two leaf count.
	NumPages uint64

	// PageSize is the exact fixed page length in bytes.
	PageSize int

	// Depth is log2(NumPages) and equals len(Steps).
	Depth int

	// Steps are bottom-up sibling hashes.
	Steps []ProofStep
}

// RootHex returns the root as lowercase hexadecimal text.
func (p *Proof) RootHex() string {
	if p == nil {
		return ""
	}
	return hex.EncodeToString(p.Root[:])
}

// Verify checks the proof against trustedRoot and the supplied page bytes.
// The verifier does not need access to the terminal or its storage; it only
// needs the root it previously confirmed and the page content being read.
func (p *Proof) Verify(trustedRoot Hash, page []byte) error {
	if p == nil {
		return fmt.Errorf("%w: nil proof", ErrProofInvalid)
	}
	return VerifyProof(trustedRoot, p.Index, page, p)
}

// VerifyProof independently recomputes the leaf hash from page and pageIndex,
// walks the proof steps, and compares the resulting root with trustedRoot.
func VerifyProof(trustedRoot Hash, pageIndex uint64, page []byte, proof *Proof) error {
	if proof == nil {
		return fmt.Errorf("%w: nil proof", ErrProofInvalid)
	}
	if proof.Index != pageIndex {
		return fmt.Errorf("%w: proof index %d does not match requested index %d",
			ErrProofInvalid, proof.Index, pageIndex)
	}
	if proof.Root != trustedRoot {
		return fmt.Errorf("%w: proof root does not match externally confirmed root",
			ErrProofInvalid)
	}
	if proof.PageSize != len(page) {
		return fmt.Errorf("%w: page length %d does not match proof page size %d",
			ErrProofInvalid, len(page), proof.PageSize)
	}
	if proof.NumPages == 0 || proof.NumPages&(proof.NumPages-1) != 0 {
		return fmt.Errorf("%w: leaf count %d is not a power of two",
			ErrProofInvalid, proof.NumPages)
	}

	depth := bits.TrailingZeros64(proof.NumPages)
	if proof.Depth != depth || len(proof.Steps) != depth {
		return fmt.Errorf("%w: expected %d proof steps, got depth=%d steps=%d",
			ErrProofInvalid, depth, proof.Depth, len(proof.Steps))
	}
	if pageIndex >= proof.NumPages {
		return fmt.Errorf("%w: index %d is outside %d pages",
			ErrProofInvalid, pageIndex, proof.NumPages)
	}

	current := LeafHash(pageIndex, page)
	for level, step := range proof.Steps {
		switch step.Side {
		case SideRight:
			// Current path node is the left child; the supplied sibling is right.
			current = InternalHash(current, step.Node)
		case SideLeft:
			// Supplied sibling is left; current path node is the right child.
			current = InternalHash(step.Node, current)
		default:
			return fmt.Errorf("%w: unknown sibling side %d at level %d",
				ErrProofInvalid, step.Side, level)
		}
	}

	if current != trustedRoot {
		return fmt.Errorf("%w: recomputed root %x does not match trusted root %x",
			ErrProofInvalid, current, trustedRoot)
	}
	return nil
}
