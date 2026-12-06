package encryptedindex

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"strings"
	"testing"
	"time"
)

func testTokenKey(t *testing.T) []byte {
	t.Helper()
	key := make([]byte, tokenKeySize)
	if _, err := rand.Read(key); err != nil {
		t.Fatalf("generate key: %v", err)
	}
	return key
}

func TestHKDFDeterministicAndDomainSeparated(t *testing.T) {
	secret := LinkSecret{0x01, 0x02, 0x03}
	salt := []byte("salt")
	infoA := []byte("info/a")
	infoB := []byte("info/b")

	a1, err := hkdfSHA256(secret[:], salt, infoA, 32)
	if err != nil {
		t.Fatalf("hkdf a1: %v", err)
	}
	a2, err := hkdfSHA256(secret[:], salt, infoA, 32)
	if err != nil {
		t.Fatalf("hkdf a2: %v", err)
	}
	if !bytes.Equal(a1, a2) {
		t.Fatal("HKDF must be deterministic for identical inputs")
	}
	b, err := hkdfSHA256(secret[:], salt, infoB, 32)
	if err != nil {
		t.Fatalf("hkdf b: %v", err)
	}
	if bytes.Equal(a1, b) {
		t.Fatal("distinct info labels must yield distinct keys (domain separation)")
	}

	// Empty salt is accepted and behaves like the RFC zero salt.
	withEmpty, err := hkdfSHA256(secret[:], nil, infoA, 32)
	if err != nil {
		t.Fatalf("hkdf empty salt: %v", err)
	}
	zeroSalt := make([]byte, sha256.Size)
	withZero, err := hkdfSHA256(secret[:], zeroSalt, infoA, 32)
	if err != nil {
		t.Fatalf("hkdf zero salt: %v", err)
	}
	if !bytes.Equal(withEmpty, withZero) {
		t.Fatal("nil salt must equal hash-length zero salt")
	}

	if _, err := hkdfSHA256(secret[:], salt, infoA, 0); err == nil {
		t.Fatal("expected error for length 0")
	}
}

func TestLocationDerivedFromSecret(t *testing.T) {
	s1, err := newLinkSecret()
	if err != nil {
		t.Fatal(err)
	}
	s2, err := newLinkSecret()
	if err != nil {
		t.Fatal(err)
	}
	l1 := Location(s1)
	l1Again := Location(s1)
	if l1 != l1Again {
		t.Fatal("location derivation must be stable")
	}
	l2 := Location(s2)
	if l1 == l2 {
		t.Fatal("independent secrets must derive distinct locations")
	}
	// Location namespace must differ from the raw secret and from the record
	// key namespace.
	if bytes.Equal(l1[:], s1[:]) {
		t.Fatal("location must not equal the raw secret")
	}
	key, err := deriveRecordKey(s1)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Equal(l1[:], key) {
		t.Fatal("location and record key must be domain-separated")
	}
}

func TestSealOpenRecordRoundTrip(t *testing.T) {
	s, err := newLinkSecret()
	if err != nil {
		t.Fatal(err)
	}
	loc := Location(s)
	d := &recordData{
		Version:   protocolVersion,
		Keyword:   "档案合同",
		Seq:       7,
		Prev:      LinkSecret{0xaa},
		Doc:       "DOC-代号-001",
		Op:        OpRevoke,
		Timestamp: 123456789,
	}
	pt := encodeRecordData(d)
	blob, err := sealRecord(s, loc, pt)
	if err != nil {
		t.Fatalf("seal: %v", err)
	}
	gotPT, err := openRecord(s, loc, blob)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	got, err := decodeRecordData(gotPT)
	if err != nil {
		t.Fatalf("decode: %v", err)
	}
	if got.Keyword != d.Keyword || got.Doc != d.Doc || got.Seq != d.Seq ||
		got.Op != d.Op || got.Prev != d.Prev || got.Timestamp != d.Timestamp ||
		got.Version != d.Version {
		t.Fatalf("round-trip mismatch: %+v vs %+v", got, d)
	}
}

func TestOpenRecordRejectsWrongSecretAndTampering(t *testing.T) {
	s, _ := newLinkSecret()
	other, _ := newLinkSecret()
	loc := Location(s)
	blob, err := sealRecord(s, loc, encodeRecordData(&recordData{
		Version: protocolVersion, Keyword: "k", Seq: 1, Prev: LinkSecret{},
		Doc: "d", Op: OpAdd,
	}))
	if err != nil {
		t.Fatal(err)
	}

	// Wrong link secret derives a different key/location context.
	if _, err := openRecord(other, Location(other), blob); !errors.Is(err, ErrAuthenticationFailed) {
		t.Fatalf("wrong secret: expected ErrAuthenticationFailed, got %v", err)
	}

	// Tamper with a ciphertext byte.
	tampered := append([]byte(nil), blob...)
	tampered[len(tampered)-1] ^= 0x01
	if _, err := openRecord(s, loc, tampered); !errors.Is(err, ErrAuthenticationFailed) {
		t.Fatalf("tampered ciphertext: expected ErrAuthenticationFailed, got %v", err)
	}

	// Tamper with the nonce region.
	tamperedNonce := append([]byte(nil), blob...)
	tamperedNonce[len(recordBlobMagic)+1] ^= 0xFF
	if _, err := openRecord(s, loc, tamperedNonce); !errors.Is(err, ErrAuthenticationFailed) {
		t.Fatalf("tampered nonce: expected ErrAuthenticationFailed, got %v", err)
	}

	// Move the blob to a different location context (AAD binds location).
	otherLoc := Location(other)
	if _, err := openRecord(s, otherLoc, blob); !errors.Is(err, ErrAuthenticationFailed) {
		t.Fatalf("relocated record: expected ErrAuthenticationFailed, got %v", err)
	}

	// Structural corruption reports malformed rather than auth failure.
	if _, err := openRecord(s, loc, []byte("nope")); !errors.Is(err, ErrMalformedRecord) {
		t.Fatalf("short blob: expected ErrMalformedRecord, got %v", err)
	}
	badMagic := append([]byte(nil), blob...)
	copy(badMagic[:4], "XXXX")
	if _, err := openRecord(s, loc, badMagic); !errors.Is(err, ErrMalformedRecord) {
		t.Fatalf("bad magic: expected ErrMalformedRecord, got %v", err)
	}
}

func TestRecordCodecRejectsCorruption(t *testing.T) {
	d := &recordData{Version: protocolVersion, Keyword: "k", Seq: 1, Prev: LinkSecret{}, Doc: "d", Op: OpAdd}
	b := encodeRecordData(d)
	if _, err := decodeRecordData(b[:len(b)-1]); err == nil {
		t.Fatal("truncated record must fail decode")
	}
	bad := append([]byte(nil), b...)
	bad[0] = 99 // unsupported version
	if _, err := decodeRecordData(bad); !errors.Is(err, ErrMalformedRecord) {
		t.Fatalf("bad version: want ErrMalformedRecord, got %v", err)
	}
}

func TestTokenEncodeParseAndTamper(t *testing.T) {
	key := testTokenKey(t)
	head, _ := newLinkSecret()
	tok, err := NewToken("关键词", 3, head, time.Time{})
	if err != nil {
		t.Fatal(err)
	}
	wire, err := tok.Encode(key)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(wire, tokenPrefix) {
		t.Fatalf("token prefix missing: %q", wire[:20])
	}
	parsed, err := ParseToken(wire, key)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if parsed.Keyword != tok.Keyword || parsed.Seq != tok.Seq || parsed.Head != tok.Head || parsed.ID != tok.ID {
		t.Fatalf("token round-trip mismatch: %+v", parsed)
	}

	// Wrong key rejects the HMAC.
	otherKey := testTokenKey(t)
	if _, err := ParseToken(wire, otherKey); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("wrong key: want ErrInvalidToken, got %v", err)
	}

	// Flip one base64 payload character to a different alphabet character.
	tb := []byte(wire)
	idx := len(tokenPrefix) + 5
	if tb[idx] != 'A' {
		tb[idx] = 'A'
	} else {
		tb[idx] = 'B'
	}
	tampered := string(tb)
	if _, err := ParseToken(tampered, key); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("tampered token: want ErrInvalidToken, got %v", err)
	}

	// Garbage and bad prefix.
	if _, err := ParseToken("garbage", key); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("garbage token: want ErrInvalidToken, got %v", err)
	}
	if _, err := ParseToken("eidx1t.!!!", key); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("bad base64 token: want ErrInvalidToken, got %v", err)
	}

	// Weak key rejected.
	if _, err := tok.Encode([]byte("short")); err == nil {
		t.Fatal("short token key must be rejected")
	}
}
