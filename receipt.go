package shufflecred

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
)

// ReceiptSchema is the version tag for public receipts.
const ReceiptSchema = "shufflecred-receipt/v1"

// ErrReceiptInvalid means a public receipt failed self-verification.
var ErrReceiptInvalid = errors.New("shufflecred: invalid public receipt")

// GroupInfo is the public group fingerprint embedded in a receipt.
type GroupInfo struct {
	P      string `json:"p"`
	G      string `json:"g"`
	Y      string `json:"y"`
	Digest string `json:"params_digest"`
}

// RoundReceipt is the scrubbed per-round conclusion stored in a receipt.
// It contains no permutation and no random exponents.
type RoundReceipt struct {
	RoundID       string `json:"round_id"`
	Seq           uint64 `json:"seq"`
	Side          string `json:"side"`
	Attempts      int    `json:"attempts"`
	Accepted      bool   `json:"accepted"`
	Code          string `json:"code"`
	WitnessDigest string `json:"witness_digest,omitempty"`
}

// SideReceipt summarizes coverage of one required leg.
type SideReceipt struct {
	Side          string `json:"side"`
	Verified      bool   `json:"verified"`
	RoundID       string `json:"round_id,omitempty"`
	WitnessDigest string `json:"witness_digest,omitempty"`
}

// PublicReceipt is the only public record produced by a confirmed batch.
// By construction it never contains a position permutation or randomness;
// it carries list digests, per-round conclusions and witness commitments.
type PublicReceipt struct {
	Schema        string         `json:"schema"`
	BatchID       string         `json:"batch_id"`
	Group         GroupInfo      `json:"group"`
	N             int            `json:"n"`
	InputDigest   string         `json:"input_digest"`
	MiddleDigest  string         `json:"middle_digest"`
	OutputDigest  string         `json:"output_digest"`
	RequiredSides []string       `json:"required_sides"`
	Sides         []SideReceipt  `json:"sides"`
	Rounds        []RoundReceipt `json:"rounds"`
	Confirmed     bool           `json:"confirmed"`
	ReceiptDigest string         `json:"receipt_digest"`
}

// Digest computes the canonical SHA-256 digest of all receipt fields except
// ReceiptDigest itself.
func (r *PublicReceipt) Digest() string {
	view := *r
	view.ReceiptDigest = ""
	b, err := json.Marshal(view)
	if err != nil {
		// All fields are JSON-safe basic types; a failure here is a bug.
		panic(fmt.Sprintf("shufflecred: cannot canonicalize receipt: %v", err))
	}
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

// Verify recomputes the receipt digest and checks the internal coverage
// invariants. It does not re-run the cryptographic leg checks (that
// requires the private opening); it establishes that the public summary was
// not tampered with after issuance.
func (r *PublicReceipt) Verify() error {
	if r == nil {
		return fmt.Errorf("%w: nil receipt", ErrReceiptInvalid)
	}
	if r.Schema != ReceiptSchema {
		return fmt.Errorf("%w: unexpected schema %q", ErrReceiptInvalid, r.Schema)
	}
	want := r.Digest()
	if r.ReceiptDigest != want {
		return fmt.Errorf("%w: digest mismatch (stored=%s computed=%s)",
			ErrReceiptInvalid, r.ReceiptDigest, want)
	}
	verified := map[string]bool{}
	for _, s := range r.Sides {
		if s.Verified {
			verified[s.Side] = true
			if s.WitnessDigest == "" || s.RoundID == "" {
				return fmt.Errorf("%w: verified side %s lacks round/witness reference", ErrReceiptInvalid, s.Side)
			}
		}
	}
	if r.Confirmed {
		if len(r.RequiredSides) == 0 {
			return fmt.Errorf("%w: confirmed receipt lists no required sides", ErrReceiptInvalid)
		}
		for _, code := range r.RequiredSides {
			if !verified[code] {
				return fmt.Errorf("%w: confirmed but side %s has no verified witness", ErrReceiptInvalid, code)
			}
		}
	}
	for _, rr := range r.Rounds {
		if rr.Accepted && rr.WitnessDigest == "" {
			return fmt.Errorf("%w: accepted round %s lacks witness digest", ErrReceiptInvalid, rr.RoundID)
		}
	}
	return nil
}

// JSON renders the receipt as indented JSON. The output is safe to publish:
// it contains no permutation arrays and no random exponents.
func (r *PublicReceipt) JSON() ([]byte, error) {
	return json.MarshalIndent(r, "", "  ")
}

// ParseReceiptJSON decodes a public receipt and verifies its self-digest.
func ParseReceiptJSON(b []byte) (*PublicReceipt, error) {
	var r PublicReceipt
	if err := json.Unmarshal(b, &r); err != nil {
		return nil, fmt.Errorf("shufflecred: parse receipt: %w", err)
	}
	if err := r.Verify(); err != nil {
		return nil, err
	}
	return &r, nil
}
