package cabinet

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"sync"
)

// Crypto constants.
const (
	// AES-256-GCM is used for every segment.
	aesKeySize = 32
	// GCM standard nonce length is 12 bytes.
	nonceSize = 12
	// GCM authentication tag length.
	gcmTagSize = 16
	// Recommended HMAC-SHA256 key length for directory authentication.
	manifestKeySize = 32
	// Minimum accepted key length (the generated keys are 32 bytes).
	minKeySize = 16
)

// Sentinel errors allow callers to classify failures with errors.Is.
var (
	ErrInvalidArgument  = errors.New("cabinet: invalid argument")
	ErrInvalidKey       = errors.New("cabinet: invalid key material")
	ErrInvalidContainer = errors.New("cabinet: invalid or unreadable container")
	ErrDirectoryAuth    = errors.New("cabinet: directory authentication failed")
	ErrSegmentAuth      = errors.New("cabinet: segment authentication failed")
	ErrRangeOutOfBounds = errors.New("cabinet: byte range out of bounds")
	ErrVersionNotFound  = errors.New("cabinet: requested version does not exist")
	ErrStore            = errors.New("cabinet: storage failure")
)

// ArchiveID is the stable, caller-assigned identifier of an archive cabinet.
// It is bound into every segment's AAD and into every authenticated directory.
type ArchiveID string

// KeySet holds the two independent secrets used by a cabinet:
//
//   - ManifestKey authenticates every version directory with HMAC-SHA256.
//   - MasterKey is the root key from which a fresh, independent AES-256-GCM
//     data key is derived for each sealed version (HKDF-SHA256).
//
// The two keys must be distinct and must never be transmitted to any external
// service. The library only uses them locally.
type KeySet struct {
	ManifestKey []byte
	MasterKey   []byte
}

// NewKeySet validates and copies the supplied key material. Keys shorter than
// 16 bytes are rejected; GenerateKeySet produces 32-byte keys.
func NewKeySet(manifestKey, masterKey []byte) (*KeySet, error) {
	if len(manifestKey) < minKeySize {
		return nil, fmt.Errorf("%w: manifest key must be at least %d bytes, got %d",
			ErrInvalidKey, minKeySize, len(manifestKey))
	}
	if len(masterKey) < minKeySize {
		return nil, fmt.Errorf("%w: master data key must be at least %d bytes, got %d",
			ErrInvalidKey, minKeySize, len(masterKey))
	}
	return &KeySet{
		ManifestKey: append([]byte(nil), manifestKey...),
		MasterKey:   append([]byte(nil), masterKey...),
	}, nil
}

// GenerateKeySet creates a fresh KeySet using crypto/rand. If r is nil the
// system random source is used. It is intended for local synthetic testing and
// for applications that manage their own key storage.
func GenerateKeySet(r io.Reader) (*KeySet, error) {
	if r == nil {
		r = rand.Reader
	}
	manifestKey := make([]byte, manifestKeySize)
	masterKey := make([]byte, aesKeySize)
	if _, err := io.ReadFull(r, manifestKey); err != nil {
		return nil, fmt.Errorf("generate manifest key: %w", err)
	}
	if _, err := io.ReadFull(r, masterKey); err != nil {
		return nil, fmt.Errorf("generate master key: %w", err)
	}
	return NewKeySet(manifestKey, masterKey)
}

// hmacSHA256 returns HMAC-SHA256(key, msg).
func hmacSHA256(key, msg []byte) []byte {
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write(msg)
	return mac.Sum(nil)
}

// hkdfSHA256 implements HKDF (RFC 5869) with SHA-256. Go 1.20 has no
// crypto/hkdf package, so the small standard construction is included here.
func hkdfSHA256(secret, salt, info []byte, length int) []byte {
	if length <= 0 {
		panic("cabinet: hkdf length must be positive")
	}
	if len(salt) == 0 {
		salt = make([]byte, sha256.Size)
	}
	prk := hmacSHA256(salt, secret)

	okm := make([]byte, 0, length)
	var previous []byte
	for counter := byte(1); len(okm) < length; counter++ {
		mac := hmac.New(sha256.New, prk)
		_, _ = mac.Write(previous)
		_, _ = mac.Write(info)
		_, _ = mac.Write([]byte{counter})
		previous = mac.Sum(nil)
		okm = append(okm, previous...)
	}
	return okm[:length]
}

// keyDerivationInfo is the domain-separated HKDF info that binds the derived
// data key to the archive identity and the concrete version number.
func keyDerivationInfo(id ArchiveID, version uint64) []byte {
	info := make([]byte, 0, len("cabinet/aes-gcm-data-key/v1")+2+len(id)+8)
	info = append(info, "cabinet/aes-gcm-data-key/v1"...)
	var lenBuf [2]byte
	binary.BigEndian.PutUint16(lenBuf[:], uint16(len(id)))
	info = append(info, lenBuf[:]...)
	info = append(info, id...)
	var verBuf [8]byte
	binary.BigEndian.PutUint64(verBuf[:], version)
	info = append(info, verBuf[:]...)
	return info
}

// deriveDataKey returns the independent AES-256 key for one archive version.
// Each version gets a distinct key even when the root MasterKey is reused.
func deriveDataKey(masterKey []byte, id ArchiveID, version uint64) ([]byte, error) {
	if len(masterKey) < minKeySize {
		return nil, fmt.Errorf("%w: master key too short", ErrInvalidKey)
	}
	salt := []byte("cabinet/hkdf-sha256/salt/v1")
	return hkdfSHA256(masterKey, salt, keyDerivationInfo(id, version), aesKeySize), nil
}

// aadFor builds the canonical Additional Authenticated Data for a segment.
// It binds the archive identifier, the version, the segment sequence number
// and the exact plaintext length. Length-prefixing the variable-length
// identifier makes the encoding unambiguous.
func aadFor(id ArchiveID, version, seq, plainLen uint64) []byte {
	aad := make([]byte, 0, len("cabinet/aad/v1")+2+len(id)+24)
	aad = append(aad, "cabinet/aad/v1"...)
	var buf [8]byte
	binary.BigEndian.PutUint16(buf[:2], uint16(len(id)))
	aad = append(aad, buf[:2]...)
	aad = append(aad, id...)
	binary.BigEndian.PutUint64(buf[:], version)
	aad = append(aad, buf[:]...)
	binary.BigEndian.PutUint64(buf[:], seq)
	aad = append(aad, buf[:]...)
	binary.BigEndian.PutUint64(buf[:], plainLen)
	aad = append(aad, buf[:]...)
	return aad
}

// encryptionContext is the independent cryptographic context for exactly one
// sealed version. It owns the version-specific AES-GCM AEAD and a guard set
// that guarantees a random nonce is never reused under this context's key.
//
// A new context is created for every SealVersion call; contexts are never
// shared between versions, so the same root key material never produces two
// versions under the same data key.
type encryptionContext struct {
	id      ArchiveID
	version uint64
	aead    cipher.AEAD

	rand       io.Reader
	nonceMu    sync.Mutex
	usedNonces map[[nonceSize]byte]struct{}
}

func newEncryptionContext(id ArchiveID, version uint64, masterKey []byte) (*encryptionContext, error) {
	dataKey, err := deriveDataKey(masterKey, id, version)
	if err != nil {
		return nil, err
	}
	block, err := aes.NewCipher(dataKey)
	if err != nil {
		return nil, fmt.Errorf("create AES cipher: %w", err)
	}
	aead, err := cipher.NewGCM(block)
	if err != nil {
		return nil, fmt.Errorf("create AES-GCM: %w", err)
	}
	return &encryptionContext{
		id:         id,
		version:    version,
		aead:       aead,
		rand:       rand.Reader,
		usedNonces: make(map[[nonceSize]byte]struct{}),
	}, nil
}

// newNonce draws a fresh 96-bit random nonce and rejects (and retries) any
// value already used by this context. The guard makes the no-reuse property
// enforced by construction rather than relying only on birthday odds.
func (c *encryptionContext) newNonce() ([nonceSize]byte, error) {
	c.nonceMu.Lock()
	defer c.nonceMu.Unlock()
	for attempt := 0; attempt < 8; attempt++ {
		var nonce [nonceSize]byte
		if _, err := io.ReadFull(c.rand, nonce[:]); err != nil {
			return [nonceSize]byte{}, fmt.Errorf("read GCM nonce: %w", err)
		}
		if _, used := c.usedNonces[nonce]; !used {
			c.usedNonces[nonce] = struct{}{}
			return nonce, nil
		}
	}
	return [nonceSize]byte{}, errors.New("cabinet: failed to allocate a unique GCM nonce")
}

// sealSegment encrypts one segment. The returned frame is
//
//	nonce (12 bytes) || AES-GCM seal(plaintext) (ciphertext + 16-byte tag)
//
// The AAD binds archive id, version, sequence and plaintext length.
func (c *encryptionContext) sealSegment(seq uint64, plaintext []byte) ([]byte, error) {
	nonce, err := c.newNonce()
	if err != nil {
		return nil, err
	}
	aad := aadFor(c.id, c.version, seq, uint64(len(plaintext)))
	sealed := c.aead.Seal(nil, nonce[:], plaintext, aad)
	frame := make([]byte, 0, nonceSize+len(sealed))
	frame = append(frame, nonce[:]...)
	frame = append(frame, sealed...)
	return frame, nil
}

// openSegment authenticates and decrypts one frame. expectedPlainLen comes
// from the HMAC-verified directory layout, so the AAD length binding is
// checked against the committed layout.
func (c *encryptionContext) openSegment(seq uint64, expectedPlainLen int64, frame []byte) ([]byte, error) {
	if expectedPlainLen < 0 {
		return nil, fmt.Errorf("%w: negative plaintext length", ErrInvalidContainer)
	}
	wantFrameLen := nonceSize + int(expectedPlainLen) + gcmTagSize
	if len(frame) != wantFrameLen {
		return nil, fmt.Errorf("segment %d: frame length %d does not match committed layout %d",
			seq, len(frame), wantFrameLen)
	}
	nonce := frame[:nonceSize]
	sealed := frame[nonceSize:]
	aad := aadFor(c.id, c.version, seq, uint64(expectedPlainLen))
	plaintext, err := c.aead.Open(nil, nonce, sealed, aad)
	if err != nil {
		return nil, fmt.Errorf("segment %d: AES-GCM authentication failed: %w", seq, ErrSegmentAuth)
	}
	if int64(len(plaintext)) != expectedPlainLen {
		return nil, fmt.Errorf("segment %d: decrypted length %d != committed %d",
			seq, len(plaintext), expectedPlainLen)
	}
	return plaintext, nil
}
