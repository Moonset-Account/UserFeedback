package shufflecred

import (
	"bytes"
	"crypto/ed25519"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
)

// Side identifies which of the two shuffle legs a challenge audits.
type Side uint8

const (
	// SideUnknown is the zero value and is never a valid challenge side.
	SideUnknown Side = 0
	// SideInputMiddle audits C0 (input) -> C1 (registered intermediate).
	SideInputMiddle Side = 1
	// SideMiddleOutput audits C1 (registered intermediate) -> C2 (output).
	SideMiddleOutput Side = 2
)

// Valid reports whether s is one of the two auditable legs.
func (s Side) Valid() bool { return s == SideInputMiddle || s == SideMiddleOutput }

// Code returns the stable machine-readable side token used in receipts.
func (s Side) Code() string {
	switch s {
	case SideInputMiddle:
		return "input_to_middle"
	case SideMiddleOutput:
		return "middle_to_output"
	default:
		return "unknown"
	}
}

// String returns the human-readable side name.
func (s Side) String() string {
	switch s {
	case SideInputMiddle:
		return "input -> intermediate"
	case SideMiddleOutput:
		return "intermediate -> output"
	default:
		return "unknown side"
	}
}

// ParseSideCode parses a Side.Code token.
func ParseSideCode(code string) (Side, error) {
	switch code {
	case SideInputMiddle.Code():
		return SideInputMiddle, nil
	case SideMiddleOutput.Code():
		return SideMiddleOutput, nil
	default:
		return SideUnknown, fmt.Errorf("shufflecred: unknown side code %q", code)
	}
}

// MarshalJSON encodes the side as its stable code token.
func (s Side) MarshalJSON() ([]byte, error) { return json.Marshal(s.Code()) }

// UnmarshalJSON accepts either a code token or the numeric side value.
func (s *Side) UnmarshalJSON(b []byte) error {
	var code string
	if err := json.Unmarshal(b, &code); err == nil {
		parsed, err := ParseSideCode(code)
		if err != nil {
			return err
		}
		*s = parsed
		return nil
	}
	var n uint8
	if err := json.Unmarshal(b, &n); err != nil {
		return err
	}
	*s = Side(n)
	return nil
}

// ErrBadChallengeSignature means a challenge's Ed25519 authentication did
// not verify against the configured challenger public key.
var ErrBadChallengeSignature = errors.New("shufflecred: challenge authentication failed")

// Challenge is the authenticated audit challenge received after the
// intermediate digest has been registered. It binds the batch, the round,
// the registered intermediate commitment and exactly one side. The
// Signature is an Ed25519 signature over Challenge.SigningBytes.
type Challenge struct {
	BatchID    string `json:"batch_id"`
	RoundID    string `json:"round_id"`
	Commitment string `json:"commitment"` // hex SHA-256 of the intermediate list
	Side       Side   `json:"side"`
	Nonce      []byte `json:"nonce"`
	Signature  []byte `json:"signature,omitempty"`
}

// SigningBytes returns the deterministic canonical byte string that is
// signed. The signature field itself is excluded.
func (c *Challenge) SigningBytes() []byte {
	var buf bytes.Buffer
	writeDomain(&buf, "shufflecred/challenge/v1")
	writeBytesFrame(&buf, []byte(c.BatchID))
	writeBytesFrame(&buf, []byte(c.RoundID))
	writeBytesFrame(&buf, []byte(c.Commitment))
	buf.WriteByte(byte(c.Side))
	writeBytesFrame(&buf, c.Nonce)
	return buf.Bytes()
}

// SignChallenge authenticates ch with the challenger's Ed25519 private key
// by filling ch.Signature.
func SignChallenge(priv ed25519.PrivateKey, ch *Challenge) error {
	if len(priv) != ed25519.PrivateKeySize {
		return fmt.Errorf("shufflecred: invalid Ed25519 private key")
	}
	if ch == nil {
		return fmt.Errorf("shufflecred: nil challenge")
	}
	if !ch.Side.Valid() {
		return fmt.Errorf("shufflecred: challenge side must be input_to_middle or middle_to_output")
	}
	if len(ch.Nonce) < 16 {
		return fmt.Errorf("shufflecred: challenge nonce must be at least 16 bytes")
	}
	ch.Signature = ed25519.Sign(priv, ch.SigningBytes())
	return nil
}

// VerifyChallengeSignature checks ch.Signature against pub.
func VerifyChallengeSignature(pub ed25519.PublicKey, ch *Challenge) bool {
	if len(pub) != ed25519.PublicKeySize || ch == nil {
		return false
	}
	if !ch.Side.Valid() || len(ch.Nonce) < 16 || len(ch.Signature) != ed25519.SignatureSize {
		return false
	}
	return ed25519.Verify(pub, ch.SigningBytes(), ch.Signature)
}

// NonceKey returns a stable string key for replay tracking.
func (c *Challenge) NonceKey() string { return hex.EncodeToString(c.Nonce) }
