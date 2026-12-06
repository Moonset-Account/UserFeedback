package printercache

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"time"
)

// ErasureReceipt is the durable proof that a physical buffer generation was
// actually zeroed. A maintenance endpoint checks it by (SlotID, Generation):
// the pair identifies the exact physical buffer incarnation that was wiped.
//
// The receipt carries ZeroDigest, the SHA-256 of the buffer read back after
// the zeroing write. For a region of Length bytes that digest must equal the
// digest of Length zero bytes; this is the "did clearing really execute"
// evidence. DataDigest binds the pre-erasure content (synthetic raster in the
// local model) to the operation for audit.
type ErasureReceipt struct {
	ReceiptID  string    `json:"receipt_id"`
	SlotID     string    `json:"slot_id"`
	Generation uint64    `json:"generation"`
	Length     int       `json:"length"`
	ZeroDigest string    `json:"zero_digest"`
	DataDigest string    `json:"data_digest,omitempty"`
	LogSeq     uint64    `json:"log_seq"`
	IssuedAt   time.Time `json:"issued_at"`
}

// ErrReceiptInvalid is returned when a receipt fails structural or
// cryptographic self-checks.
var ErrReceiptInvalid = errors.New("printercache: invalid erasure receipt")

// ZeroDigestFor returns the SHA-256 hex digest of n zero bytes.
func ZeroDigestFor(n int) string {
	z := make([]byte, n)
	sum := sha256.Sum256(z)
	return hex.EncodeToString(sum[:])
}

// DigestBytes returns the SHA-256 hex digest of b.
func DigestBytes(b []byte) string {
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

// SelfCheck verifies that the receipt is internally consistent: the recorded
// post-wipe digest really is the digest of an all-zero region of the claimed
// length, and identifiers are present. It does not consult the durable journal;
// Cache.VerifyReceipt additionally checks the receipt against the persistent
// erasure record keyed by physical generation.
func (r *ErasureReceipt) SelfCheck() error {
	if r == nil {
		return fmt.Errorf("%w: nil receipt", ErrReceiptInvalid)
	}
	if r.ReceiptID == "" || r.SlotID == "" {
		return fmt.Errorf("%w: missing receipt or slot id", ErrReceiptInvalid)
	}
	if r.Generation == 0 {
		return fmt.Errorf("%w: generation must be positive", ErrReceiptInvalid)
	}
	if r.Length <= 0 {
		return fmt.Errorf("%w: length must be positive", ErrReceiptInvalid)
	}
	if r.ZeroDigest != ZeroDigestFor(r.Length) {
		return fmt.Errorf("%w: zero digest mismatch for slot %s gen %d",
			ErrReceiptInvalid, r.SlotID, r.Generation)
	}
	return nil
}

// Key returns the physical-generation lookup key used by maintenance checks.
func (r *ErasureReceipt) Key() SlotGeneration {
	return SlotGeneration{SlotID: r.SlotID, Generation: r.Generation}
}

// SlotGeneration identifies one physical incarnation of a buffer slot.
type SlotGeneration struct {
	SlotID     string `json:"slot_id"`
	Generation uint64 `json:"generation"`
}

func (k SlotGeneration) String() string {
	return fmt.Sprintf("%s#gen%d", k.SlotID, k.Generation)
}
