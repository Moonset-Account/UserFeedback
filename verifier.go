package merklesigner

import (
	"bytes"
	"errors"
)

// Verifier-side sentinel errors.
var (
	// ErrBadPosition means a leaf index is outside the tree or inconsistent
	// with its authentication path depth.
	ErrBadPosition = errors.New("merklesigner: bad leaf position")
	// ErrBadPath means a sibling marker is invalid or the path does not
	// recompute the trusted root.
	ErrBadPath = errors.New("merklesigner: bad authentication path")
	// ErrBadSignature means the per-leaf signature does not verify against the
	// committed leaf public key and message digest.
	ErrBadSignature = errors.New("merklesigner: bad leaf signature")
	// ErrBadRoot means the receipt is bound to a different tree root.
	ErrBadRoot = errors.New("merklesigner: receipt root mismatch")
	// ErrBadInput means an argument has an invalid length or form.
	ErrBadInput = errors.New("merklesigner: malformed verifier input")
)

// Verifier holds nothing secret: the trusted tree root, the fixed leaf count
// and the per-leaf signature verification callback.
type Verifier struct {
	root       []byte
	leafCount  int
	leafVerify LeafVerifier
}

// NewVerifier creates a root-only verifier for a tree with leafCount leaves.
func NewVerifier(root []byte, leafCount int, leafVerifier LeafVerifier) (*Verifier, error) {
	if len(root) != DigestSize {
		return nil, ErrBadInput
	}
	if leafCount <= 0 || leafCount&(leafCount-1) != 0 {
		return nil, ErrBadInput
	}
	if leafVerifier == nil {
		return nil, ErrBadInput
	}
	return &Verifier{
		root:       cloneDigest(root),
		leafCount:  leafCount,
		leafVerify: leafVerifier,
	}, nil
}

// Verify checks a receipt end to end:
//
//  1. the leaf position is in range and matches the path depth;
//  2. the left/right sibling digests recompute the trusted root from the
//     digest of the committed one-time public key;
//  3. the per-leaf signature verifies against that public key and the message
//     digest;
//  4. the receipt is bound to this verifier's tree root.
func (v *Verifier) Verify(receipt Receipt) error {
	if len(receipt.Root) != DigestSize {
		return ErrBadInput
	}
	if !bytes.Equal(receipt.Root, v.root) {
		return ErrBadRoot
	}
	return verifyReceiptGeometry(v.leafCount, v.leafVerify, v.root, receipt)
}

// verifyReceipt is the signer-side self-check using its full tree. Structural
// failures are surfaced as-is so the same error taxonomy applies on both the
// signing and verifying sides.
func verifyReceipt(tree *Tree, leafVerifier LeafVerifier, receipt Receipt) error {
	return verifyReceiptGeometry(tree.LeafCount(), leafVerifier, tree.Root(), receipt)
}

func verifyReceiptGeometry(leafCount int, leafVerifier LeafVerifier, trustedRoot []byte, receipt Receipt) error {
	if len(receipt.MsgDigest) != DigestSize ||
		len(receipt.LeafPubKey) != DigestSize ||
		len(trustedRoot) != DigestSize {
		return ErrBadInput
	}
	if receipt.LeafIndex < 0 || receipt.LeafIndex >= leafCount {
		return ErrBadPosition
	}
	depth := 0
	for size := leafCount; size > 1; size >>= 1 {
		depth++
	}
	if len(receipt.AuthPath) != depth {
		return ErrBadPosition
	}

	// Recompute the root from the leaf public key digest, honouring each
	// recorded left/right adjacency.
	current := hashLeaf(receipt.LeafPubKey)
	pos := receipt.LeafIndex
	for _, node := range receipt.AuthPath {
		if len(node.Sibling) != DigestSize {
			return ErrBadInput
		}
		// The recorded side must agree with the binary position at this height.
		wantSide := SideRight
		if pos&1 == 1 {
			wantSide = SideLeft
		}
		switch node.Side {
		case SideLeft:
			if wantSide != SideLeft {
				return ErrBadPath
			}
			current = hashNode(cloneDigest(node.Sibling), current)
		case SideRight:
			if wantSide != SideRight {
				return ErrBadPath
			}
			current = hashNode(current, cloneDigest(node.Sibling))
		default:
			return ErrBadPath
		}
		pos >>= 1
	}
	if !bytes.Equal(current, trustedRoot) {
		return ErrBadPath
	}
	if !bytes.Equal(receipt.Root, trustedRoot) {
		return ErrBadRoot
	}
	if err := leafVerifier.VerifyLeaf(receipt.LeafPubKey, receipt.MsgDigest, receipt.Signature); err != nil {
		return ErrBadSignature
	}
	return nil
}
