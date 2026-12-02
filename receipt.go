package sigcard

import (
	"crypto/ed25519"
	"encoding/binary"
	"time"
)

// ReceiptSigningBytes returns the deterministic byte payload signed by a
// receipt. The receipt's signature and public key fields are intentionally
// excluded. Every variable-length string is encoded with a uint32 big-endian
// length prefix to avoid ambiguous delimiter parsing.
func ReceiptSigningBytes(receipt Receipt) []byte {
	var payload []byte
	payload = append(payload, "SIGCARD-RECEIPT/1\n"...)
	payload = appendReceiptString(payload, receipt.ID)
	payload = appendReceiptString(payload, receipt.EventID)
	payload = appendReceiptString(payload, string(receipt.Channel))
	payload = appendReceiptString(payload, string(receipt.DisplayCode))
	payload = appendReceiptString(payload, receipt.MessageDigest)
	payload = appendReceiptString(payload, receipt.Fields.Payee)
	payload = appendReceiptString(payload, receipt.Fields.Amount)
	payload = appendReceiptString(payload, receipt.Fields.Currency)
	payload = appendReceiptString(payload, receipt.SignedAt.UTC().Format(time.RFC3339Nano))
	return payload
}

func appendReceiptString(dst []byte, value string) []byte {
	var length [4]byte
	binary.BigEndian.PutUint32(length[:], uint32(len(value)))
	dst = append(dst, length[:]...)
	dst = append(dst, value...)
	return dst
}

// Verify checks the receipt's Ed25519 signature against the supplied public
// key. It returns false for a wrong key, malformed key or modified receipt.
func (r Receipt) Verify(publicKey ed25519.PublicKey) bool {
	if len(publicKey) != ed25519.PublicKeySize {
		return false
	}
	return ed25519.Verify(publicKey, ReceiptSigningBytes(r), r.Signature)
}
