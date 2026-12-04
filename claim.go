package identityclaim

import (
	"crypto/sha256"
	"crypto/subtle"
)

// VerifyBytes is the one-shot convenience entry point: it feeds the complete
// original bytes to a streaming Decoder and finishes verification. For
// pause/resume delivery use NewDecoder + Feed + Finish directly.
func VerifyBytes(original []byte, exp Expectations) (*Claim, error) {
	d := NewDecoder(exp)
	if err := d.Feed(original); err != nil {
		return nil, err
	}
	return d.Finish()
}

// buildClaim runs canonicalization, conflict detection and digest checks and
// assembles the public Claim. It is called exactly once, after a complete
// parse; until then no attributes exist outside the decoder.
func (d *Decoder) buildClaim() *Claim {
	c := &Claim{
		Original:      append([]byte(nil), d.raw...),
		ReceivedBytes: d.recv,
		Root:          d.root,
	}
	copy(c.OriginalDigest[:], d.hash.Sum(nil))

	canonical, conflicts := CanonicalBytes(d.root)
	c.Canonical = canonical
	c.CanonicalDigest = sha256.Sum256(canonical)
	c.Conflicts = conflicts

	origOK := digestMatches(d.exp.OriginalSHA256, c.OriginalDigest[:])
	canonOK := digestMatches(d.exp.CanonicalSHA256, c.CanonicalDigest[:])

	if len(conflicts) > 0 {
		// The statement's rule: a canonical-name collision holds the ENTIRE
		// claim for review; no entry is kept and no attributes are published.
		c.Status = StatusPending
		c.Reason = ReasonDuplicateCanonical
		c.Reasons = append(c.Reasons, ReasonDuplicateCanonical)
	}

	if !origOK {
		c.Reasons = append(c.Reasons, ReasonOriginalDigest)
	}
	if !canonOK {
		c.Reasons = append(c.Reasons, ReasonCanonicalDigest)
	}

	if c.Status != StatusPending {
		switch {
		case !origOK && !canonOK:
			c.Status = StatusRejected
			c.Reason = ReasonOriginalDigest // primary; both are in Reasons
		case !origOK:
			c.Status = StatusRejected
			c.Reason = ReasonOriginalDigest
		case !canonOK:
			c.Status = StatusRejected
			c.Reason = ReasonCanonicalDigest
		default:
			c.Status = StatusVerified
			c.Reason = ReasonNone
			c.Attributes = buildAttributes(d.root)
		}
	}
	return c
}

func digestMatches(expected []byte, actual []byte) bool {
	if len(expected) != sha256.Size {
		return false
	}
	return subtle.ConstantTimeCompare(expected, actual) == 1
}

// buildAttributes projects the verified root map into login-layer attributes
// with original-stream segment positions. Wire order is preserved.
func buildAttributes(root *Node) []Attribute {
	if root == nil || root.Kind != KindMap {
		return nil
	}
	attrs := make([]Attribute, 0, len(root.Entries))
	for _, e := range root.Entries {
		attrs = append(attrs, Attribute{
			Name:      CanonicalKeyString(e.Key),
			WireName:  WireKeyName(e.Key),
			KeyKind:   e.Key.Kind,
			Key:       e.Key,
			Value:     e.Value,
			Span:      Span{Start: e.Key.Span.Start, End: e.Value.Span.End},
			KeySpan:   e.Key.Span,
			ValueSpan: e.Value.Span,
		})
	}
	return attrs
}
