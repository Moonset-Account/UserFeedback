package encryptedindex

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"io"
)

const (
	// secretSize is the length of every independent link secret and of the
	// token signing key.
	secretSize = 32
	// aesKeySize is the AES-256 key length.
	aesKeySize = 32
	// gcmNonceSize is the standard AES-GCM nonce length.
	gcmNonceSize = 12
	// gcmTagSize is the AES-GCM authentication tag length.
	gcmTagSize = 16

	// protocolVersion is the record/token wire protocol version implemented
	// by this package.
	protocolVersion byte = 1

	recordBlobMagic = "EIR1" // Encrypted Index Record v1
	tokenPrefix     = "eidx1t."
	tokenPayloadTag = "EIT1" // Encrypted Index Token payload v1
)

// LinkSecret is the independent 256-bit secret assigned to one chain link.
// The same secret derives both the record location and the record key, but
// through distinct HKDF info labels so the two namespaces are separated.
type LinkSecret [secretSize]byte

// IsZero reports whether s is the all-zero genesis marker.
func (s LinkSecret) IsZero() bool {
	for _, b := range s {
		if b != 0 {
			return false
		}
	}
	return true
}

// Bytes returns the raw secret bytes.
func (s LinkSecret) Bytes() []byte { return s[:] }

// newLinkSecret draws a fresh independent secret from crypto/rand.
func newLinkSecret() (LinkSecret, error) {
	var s LinkSecret
	if _, err := io.ReadFull(rand.Reader, s[:]); err != nil {
		return LinkSecret{}, fmt.Errorf("encryptedindex: generate link secret: %w", err)
	}
	return s, nil
}

// newTokenKey draws a fresh 32-byte HMAC key for token integrity.
func newTokenKey() ([]byte, error) {
	k := make([]byte, tokenKeySize)
	if _, err := io.ReadFull(rand.Reader, k); err != nil {
		return nil, fmt.Errorf("encryptedindex: generate token key: %w", err)
	}
	return k, nil
}

// hkdfSHA256 implements RFC 5869 HKDF using HMAC-SHA-256. A nil/empty salt
// is replaced by a hash-length zero salt as required by the RFC.
func hkdfSHA256(inputKeyMaterial, salt, info []byte, length int) ([]byte, error) {
	if length <= 0 || length > 255*sha256.Size {
		return nil, fmt.Errorf("encryptedindex: invalid HKDF output length %d", length)
	}
	if len(salt) == 0 {
		salt = make([]byte, sha256.Size)
	}
	extract := hmac.New(sha256.New, salt)
	extract.Write(inputKeyMaterial)
	prk := extract.Sum(nil)

	out := make([]byte, 0, length)
	var previous []byte
	var counter byte = 1
	for len(out) < length {
		expand := hmac.New(sha256.New, prk)
		expand.Write(previous)
		expand.Write(info)
		expand.Write([]byte{counter})
		previous = expand.Sum(nil)
		out = append(out, previous...)
		counter++
	}
	return out[:length], nil
}

// deriveRecordKey derives the AES-256-GCM key for a link record.
func deriveRecordKey(s LinkSecret) ([]byte, error) {
	return hkdfSHA256(s[:], []byte("encryptedindex/v1/hkdf-salt"),
		[]byte("encryptedindex/v1/record-aes-256-gcm-key"), aesKeySize)
}

// Location derives the private storage location (a 256-bit key in the store
// namespace) of the record belonging to a link secret.
func Location(s LinkSecret) [32]byte {
	out, err := hkdfSHA256(s[:], []byte("encryptedindex/v1/hkdf-salt"),
		[]byte("encryptedindex/v1/record-location"), secretSize)
	if err != nil {
		// The requested length is a legal HKDF length; this is unreachable.
		panic(fmt.Sprintf("encryptedindex: location derivation failed: %v", err))
	}
	var loc [32]byte
	copy(loc[:], out)
	return loc
}

// recordAAD builds the additional authenticated data: a protocol label and
// the storage location. Binding the location into the GCM AAD prevents a
// ciphertext from being relocated to another key slot without detection.
func recordAAD(loc [32]byte) []byte {
	aad := make([]byte, 0, len("encryptedindex/v1/record-aad")+secretSize)
	aad = append(aad, "encryptedindex/v1/record-aad"...)
	aad = append(aad, loc[:]...)
	return aad
}

// sealRecord authenticates and encrypts the canonical record plaintext under
// the key derived from the link secret. The returned blob is the complete
// storage value: magic | nonce length | nonce | ciphertext(with tag).
func sealRecord(s LinkSecret, loc [32]byte, plaintext []byte) ([]byte, error) {
	key, err := deriveRecordKey(s)
	if err != nil {
		return nil, err
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, fmt.Errorf("encryptedindex: create AES cipher: %w", err)
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return nil, fmt.Errorf("encryptedindex: create GCM: %w", err)
	}
	nonce := make([]byte, gcmNonceSize)
	if _, err := io.ReadFull(rand.Reader, nonce); err != nil {
		return nil, fmt.Errorf("encryptedindex: generate nonce: %w", err)
	}
	sealed := gcm.Seal(nil, nonce, plaintext, recordAAD(loc))

	blob := make([]byte, 0, 4+1+len(nonce)+len(sealed))
	blob = append(blob, recordBlobMagic...)
	blob = append(blob, byte(len(nonce)))
	blob = append(blob, nonce...)
	blob = append(blob, sealed...)
	return blob, nil
}

// openRecord verifies and decrypts a stored blob. It returns
// ErrAuthenticationFailed (wrapped) when the GCM tag check fails.
func openRecord(s LinkSecret, loc [32]byte, blob []byte) ([]byte, error) {
	if len(blob) < len(recordBlobMagic)+1+gcmNonceSize+gcmTagSize {
		return nil, fmt.Errorf("%w: blob too short (%d bytes)", ErrMalformedRecord, len(blob))
	}
	if string(blob[:len(recordBlobMagic)]) != recordBlobMagic {
		return nil, fmt.Errorf("%w: bad magic", ErrMalformedRecord)
	}
	nonceLen := int(blob[len(recordBlobMagic)])
	if nonceLen != gcmNonceSize {
		return nil, fmt.Errorf("%w: unsupported nonce length %d", ErrMalformedRecord, nonceLen)
	}
	header := len(recordBlobMagic) + 1
	nonce := blob[header : header+nonceLen]
	ciphertext := blob[header+nonceLen:]
	if len(ciphertext) < gcmTagSize {
		return nil, fmt.Errorf("%w: ciphertext too short", ErrMalformedRecord)
	}

	key, err := deriveRecordKey(s)
	if err != nil {
		return nil, err
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, fmt.Errorf("encryptedindex: create AES cipher: %w", err)
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return nil, fmt.Errorf("encryptedindex: create GCM: %w", err)
	}
	plaintext, err := gcm.Open(nil, nonce, ciphertext, recordAAD(loc))
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrAuthenticationFailed, err)
	}
	return plaintext, nil
}

// recordData is the authenticated plaintext of one chain link.
type recordData struct {
	Version   byte
	Keyword   string
	Seq       uint64
	Prev      LinkSecret
	Doc       string
	Op        Op
	Timestamp int64 // Unix nanoseconds, informational and authenticated
}

// encodeRecordData serializes recordData in a length-prefixed canonical form.
func encodeRecordData(d *recordData) []byte {
	b := make([]byte, 0, 1+4+len(d.Keyword)+8+secretSize+4+len(d.Doc)+1+8)
	b = append(b, d.Version)
	b = appendLPString(b, d.Keyword)
	b = appendUint64(b, d.Seq)
	b = append(b, d.Prev[:]...)
	b = appendLPString(b, d.Doc)
	b = append(b, byte(d.Op))
	b = appendUint64(b, uint64(d.Timestamp))
	return b
}

// decodeRecordData parses and validates the canonical record plaintext.
func decodeRecordData(b []byte) (*recordData, error) {
	r := &cursor{b: b}
	version, err := r.byte()
	if err != nil {
		return nil, err
	}
	if version != protocolVersion {
		return nil, fmt.Errorf("%w: unsupported record version %d", ErrMalformedRecord, version)
	}
	keyword, err := r.lpString()
	if err != nil {
		return nil, fmt.Errorf("%w: keyword: %v", ErrMalformedRecord, err)
	}
	seq, err := r.uint64()
	if err != nil {
		return nil, fmt.Errorf("%w: seq: %v", ErrMalformedRecord, err)
	}
	prevBytes, err := r.take(secretSize)
	if err != nil {
		return nil, fmt.Errorf("%w: prev secret: %v", ErrMalformedRecord, err)
	}
	var prev LinkSecret
	copy(prev[:], prevBytes)
	doc, err := r.lpString()
	if err != nil {
		return nil, fmt.Errorf("%w: doc: %v", ErrMalformedRecord, err)
	}
	opByte, err := r.byte()
	if err != nil {
		return nil, fmt.Errorf("%w: op: %v", ErrMalformedRecord, err)
	}
	op := Op(opByte)
	if !op.Valid() {
		return nil, fmt.Errorf("%w: unknown operation %d", ErrMalformedRecord, opByte)
	}
	ts, err := r.uint64()
	if err != nil {
		return nil, fmt.Errorf("%w: timestamp: %v", ErrMalformedRecord, err)
	}
	if r.remaining() != 0 {
		return nil, fmt.Errorf("%w: %d trailing bytes", ErrMalformedRecord, r.remaining())
	}
	if keyword == "" {
		return nil, fmt.Errorf("%w: empty keyword", ErrMalformedRecord)
	}
	if doc == "" {
		return nil, fmt.Errorf("%w: empty document code", ErrMalformedRecord)
	}
	if seq == 0 {
		return nil, fmt.Errorf("%w: zero sequence", ErrMalformedRecord)
	}
	return &recordData{
		Version:   version,
		Keyword:   keyword,
		Seq:       seq,
		Prev:      prev,
		Doc:       doc,
		Op:        op,
		Timestamp: int64(ts),
	}, nil
}

// cursor is a bounds-checked big-endian decoder.
type cursor struct {
	b []byte
	i int
}

func (c *cursor) remaining() int { return len(c.b) - c.i }

func (c *cursor) take(n int) ([]byte, error) {
	if n < 0 || c.i+n > len(c.b) {
		return nil, fmt.Errorf("short read: want %d bytes at offset %d, have %d", n, c.i, len(c.b))
	}
	out := c.b[c.i : c.i+n]
	c.i += n
	return out, nil
}

func (c *cursor) byte() (byte, error) {
	b, err := c.take(1)
	if err != nil {
		return 0, err
	}
	return b[0], nil
}

func (c *cursor) uint64() (uint64, error) {
	b, err := c.take(8)
	if err != nil {
		return 0, err
	}
	return binary.BigEndian.Uint64(b), nil
}

func (c *cursor) lpString() (string, error) {
	lb, err := c.take(4)
	if err != nil {
		return "", err
	}
	n := int(binary.BigEndian.Uint32(lb))
	if n > c.remaining() {
		return "", fmt.Errorf("length-prefixed string length %d exceeds remaining %d", n, c.remaining())
	}
	b, err := c.take(n)
	if err != nil {
		return "", err
	}
	return string(b), nil
}

func appendUint64(b []byte, v uint64) []byte {
	var buf [8]byte
	binary.BigEndian.PutUint64(buf[:], v)
	return append(b, buf[:]...)
}

func appendLPString(b []byte, s string) []byte {
	var lenBuf [4]byte
	binary.BigEndian.PutUint32(lenBuf[:], uint32(len(s)))
	b = append(b, lenBuf[:]...)
	return append(b, s...)
}
