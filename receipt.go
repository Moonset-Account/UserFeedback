package merklesigner

import "bytes"

// Receipt is the sealed evidence returned for a completed request. It is
// self-contained: a verifier holding only the tree root can check it.
type Receipt struct {
	// RequestID is the stable, caller-chosen request identifier.
	RequestID string
	// MsgDigest is the 32-byte message digest that was signed.
	MsgDigest []byte
	// LeafIndex is the position of the one-time key in the Merkle tree.
	LeafIndex int
	// Root is the tree root this receipt is bound to.
	Root []byte
	// LeafPubKey is the one-time public key identifier committed at the leaf.
	LeafPubKey []byte
	// AuthPath are the sibling digests from the leaf up to the root.
	AuthPath []PathNode
	// Signature is the per-leaf one-time signature over MsgDigest.
	Signature LeafSignature
}

func (r Receipt) clone() Receipt {
	out := Receipt{
		RequestID:  r.RequestID,
		MsgDigest:  cloneDigest(r.MsgDigest),
		LeafIndex:  r.LeafIndex,
		Root:       cloneDigest(r.Root),
		LeafPubKey: cloneDigest(r.LeafPubKey),
		AuthPath:   make([]PathNode, len(r.AuthPath)),
		Signature:  cloneLeafSignature(r.Signature),
	}
	for i, node := range r.AuthPath {
		out.AuthPath[i] = PathNode{Side: node.Side, Sibling: cloneDigest(node.Sibling)}
	}
	return out
}

// Equal reports whether two receipts carry identical contents.
func (r Receipt) Equal(other Receipt) bool {
	if r.RequestID != other.RequestID || r.LeafIndex != other.LeafIndex {
		return false
	}
	if !equalBytes(r.MsgDigest, other.MsgDigest) ||
		!equalBytes(r.Root, other.Root) ||
		!equalBytes(r.LeafPubKey, other.LeafPubKey) {
		return false
	}
	if len(r.AuthPath) != len(other.AuthPath) {
		return false
	}
	for i := range r.AuthPath {
		if r.AuthPath[i].Side != other.AuthPath[i].Side ||
			!equalBytes(r.AuthPath[i].Sibling, other.AuthPath[i].Sibling) {
			return false
		}
	}
	return equalLeafSignature(r.Signature, other.Signature)
}

func cloneLeafSignature(s LeafSignature) LeafSignature {
	out := LeafSignature{
		Nibbles: append([]byte(nil), s.Nibbles...),
		Values:  make([][]byte, len(s.Values)),
		Public:  make([][]byte, len(s.Public)),
	}
	for i := range s.Values {
		out.Values[i] = cloneDigest(s.Values[i])
	}
	for i := range s.Public {
		out.Public[i] = cloneDigest(s.Public[i])
	}
	return out
}

func equalLeafSignature(a, b LeafSignature) bool {
	if !bytes.Equal(a.Nibbles, b.Nibbles) ||
		len(a.Values) != len(b.Values) ||
		len(a.Public) != len(b.Public) {
		return false
	}
	for i := range a.Values {
		if !bytes.Equal(a.Values[i], b.Values[i]) {
			return false
		}
	}
	for i := range a.Public {
		if !bytes.Equal(a.Public[i], b.Public[i]) {
			return false
		}
	}
	return true
}
