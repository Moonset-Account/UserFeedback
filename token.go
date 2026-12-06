package encryptedindex

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"fmt"
	"io"
	"strings"
	"time"
)

const (
	// tokenKeySize is the required HMAC key length for token integrity.
	tokenKeySize = 32
	// tokenIDSize is the random token identifier length.
	tokenIDSize = 16
	// tokenTagSize is the full HMAC-SHA256 tag length.
	tokenTagSize = sha256.Size
)

// Token is the authorized head capability handed to the querying party.
//
// It is a bearer capability: whoever presents a correctly encoded and
// integrity-checked token can traverse the chain prefix ending at Head. The
// tokenKey only protects the token metadata (keyword / sequence / id) from
// tampering; the chain secrets themselves are the actual capability.
type Token struct {
	// Keyword is the keyword this token is scoped to.
	Keyword Keyword
	// Seq is the sequence number of the committed head link.
	Seq uint64
	// Head is the independent secret of the head link; it derives the head
	// record location and key.
	Head LinkSecret
	// ID is the unique token identifier used for one-time consumption.
	ID [tokenIDSize]byte
	// IssuedAt is the issuance Unix time (seconds), informational.
	IssuedAt int64
}

// newTokenID draws a random token identifier.
func newTokenID() ([tokenIDSize]byte, error) {
	var id [tokenIDSize]byte
	if _, err := io.ReadFull(rand.Reader, id[:]); err != nil {
		return id, fmt.Errorf("encryptedindex: generate token id: %w", err)
	}
	return id, nil
}

// NewToken mints a token for a committed head state.
func NewToken(keyword Keyword, seq uint64, head LinkSecret, issuedAt time.Time) (*Token, error) {
	id, err := newTokenID()
	if err != nil {
		return nil, err
	}
	if issuedAt.IsZero() {
		issuedAt = time.Now()
	}
	return &Token{
		Keyword:  keyword,
		Seq:      seq,
		Head:     head,
		ID:       id,
		IssuedAt: issuedAt.Unix(),
	}, nil
}

// tokenPayload encodes the authenticated token body:
// magic(4) | version(1) | keyword(len-prefixed) | seq(8) | head(32) | id(16) | issuedAt(8).
func (t *Token) encodePayload() []byte {
	b := make([]byte, 0, 4+1+4+len(t.Keyword)+8+secretSize+tokenIDSize+8)
	b = append(b, tokenPayloadTag...)
	b = append(b, protocolVersion)
	b = appendLPString(b, string(t.Keyword))
	b = appendUint64(b, t.Seq)
	b = append(b, t.Head[:]...)
	b = append(b, t.ID[:]...)
	b = appendUint64(b, uint64(t.IssuedAt))
	return b
}

func decodeTokenPayload(b []byte) (*Token, error) {
	r := &cursor{b: b}
	magic, err := r.take(len(tokenPayloadTag))
	if err != nil {
		return nil, fmt.Errorf("%w: token too short", ErrInvalidToken)
	}
	if string(magic) != tokenPayloadTag {
		return nil, fmt.Errorf("%w: bad token magic", ErrInvalidToken)
	}
	version, err := r.byte()
	if err != nil {
		return nil, fmt.Errorf("%w: missing version", ErrInvalidToken)
	}
	if version != protocolVersion {
		return nil, fmt.Errorf("%w: unsupported token version %d", ErrInvalidToken, version)
	}
	kw, err := r.lpString()
	if err != nil {
		return nil, fmt.Errorf("%w: keyword: %v", ErrInvalidToken, err)
	}
	seq, err := r.uint64()
	if err != nil {
		return nil, fmt.Errorf("%w: seq: %v", ErrInvalidToken, err)
	}
	headBytes, err := r.take(secretSize)
	if err != nil {
		return nil, fmt.Errorf("%w: head secret: %v", ErrInvalidToken, err)
	}
	var head LinkSecret
	copy(head[:], headBytes)
	idBytes, err := r.take(tokenIDSize)
	if err != nil {
		return nil, fmt.Errorf("%w: token id: %v", ErrInvalidToken, err)
	}
	var id [tokenIDSize]byte
	copy(id[:], idBytes)
	issued, err := r.uint64()
	if err != nil {
		return nil, fmt.Errorf("%w: issuedAt: %v", ErrInvalidToken, err)
	}
	if r.remaining() != 0 {
		return nil, fmt.Errorf("%w: %d trailing bytes", ErrInvalidToken, r.remaining())
	}
	t := &Token{
		Keyword:  Keyword(kw),
		Seq:      seq,
		Head:     head,
		ID:       id,
		IssuedAt: int64(issued),
	}
	if t.Keyword == "" {
		return nil, fmt.Errorf("%w: empty keyword", ErrInvalidToken)
	}
	if t.Seq == 0 {
		return nil, fmt.Errorf("%w: zero head sequence", ErrInvalidToken)
	}
	if t.Head.IsZero() {
		return nil, fmt.Errorf("%w: zero head secret", ErrInvalidToken)
	}
	return t, nil
}

// tokenMAC computes the HMAC-SHA256 integrity tag over payload.
func tokenMAC(key, payload []byte) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write(payload)
	return mac.Sum(nil)
}

// Encode serializes and authenticates the token as an opaque URL-safe string
// of the form "eidx1t.<base64url(payload||mac)>".
func (t *Token) Encode(tokenKey []byte) (string, error) {
	if len(tokenKey) < 16 {
		return "", fmt.Errorf("encryptedindex: token key too short: need at least 16 bytes, got %d", len(tokenKey))
	}
	payload := t.encodePayload()
	tag := tokenMAC(tokenKey, payload)
	wire := make([]byte, 0, len(payload)+len(tag))
	wire = append(wire, payload...)
	wire = append(wire, tag...)
	return tokenPrefix + base64.RawURLEncoding.EncodeToString(wire), nil
}

// ParseToken verifies the HMAC and decodes a token string produced by Encode.
func ParseToken(wire string, tokenKey []byte) (*Token, error) {
	if len(tokenKey) < 16 {
		return nil, fmt.Errorf("encryptedindex: token key too short: need at least 16 bytes, got %d", len(tokenKey))
	}
	if !strings.HasPrefix(wire, tokenPrefix) {
		return nil, fmt.Errorf("%w: missing %q prefix", ErrInvalidToken, tokenPrefix)
	}
	raw, err := base64.RawURLEncoding.DecodeString(strings.TrimPrefix(wire, tokenPrefix))
	if err != nil {
		return nil, fmt.Errorf("%w: base64 decode: %v", ErrInvalidToken, err)
	}
	if len(raw) < len(tokenPayloadTag)+1+tokenTagSize {
		return nil, fmt.Errorf("%w: wire too short", ErrInvalidToken)
	}
	payload := raw[:len(raw)-tokenTagSize]
	tag := raw[len(raw)-tokenTagSize:]
	expected := tokenMAC(tokenKey, payload)
	if subtle.ConstantTimeCompare(tag, expected) != 1 {
		return nil, fmt.Errorf("%w: HMAC mismatch", ErrInvalidToken)
	}
	t, err := decodeTokenPayload(payload)
	if err != nil {
		return nil, err
	}
	return t, nil
}
