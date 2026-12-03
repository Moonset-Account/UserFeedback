// Package edgeimager implements an offline container image pruning library for
// edge registries that can only store content for a fixed set of target
// devices/platforms.
//
// The content model is a simplified, content-addressable subset of the OCI
// image layout:
//
//   - blobs (manifests, configs, layers, artifact attachments) are retrieved by
//     digest;
//   - the root is an image index that may contain platform descriptors and
//     nested child indexes;
//   - image manifests reference a config and an ordered list of layers;
//   - artifact attachments reference their target manifest through a subject
//     pointer.
//
// The package performs only defensive validation: every fetched blob is
// verified against its claimed digest and reported as corruption when it does
// not match or is missing.
package edgeimager

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"strings"
)

// Digest is a content digest in the canonical "algorithm:hex" form.
type Digest string

// SHA256Digest computes the SHA-256 digest of data.
func SHA256Digest(data []byte) Digest {
	sum := sha256.Sum256(data)
	return Digest("sha256:" + hex.EncodeToString(sum[:]))
}

// String returns the canonical string representation of the digest.
func (d Digest) String() string { return string(d) }

// Algorithm returns the algorithm component (for example "sha256").
func (d Digest) Algorithm() string {
	if i := strings.IndexByte(string(d), ':'); i >= 0 {
		return string(d)[:i]
	}
	return ""
}

// Encoded returns the hex-encoded component after the algorithm separator.
func (d Digest) Encoded() string {
	if i := strings.IndexByte(string(d), ':'); i >= 0 {
		return string(d)[i+1:]
	}
	return ""
}

// Validate checks that the digest uses a known algorithm and a well-formed
// lowercase hex payload.
func (d Digest) Validate() error {
	algo, encoded, ok := strings.Cut(string(d), ":")
	if !ok || algo == "" || encoded == "" {
		return fmt.Errorf("edgeimager: malformed digest %q", string(d))
	}
	if algo != "sha256" {
		return fmt.Errorf("edgeimager: unsupported digest algorithm %q", algo)
	}
	if len(encoded) != 64 {
		return fmt.Errorf("edgeimager: digest %q has unexpected length %d", string(d), len(encoded))
	}
	if _, err := hex.DecodeString(encoded); err != nil {
		return fmt.Errorf("edgeimager: digest %q is not valid hex: %w", string(d), err)
	}
	for _, r := range encoded {
		if r >= 'A' && r <= 'F' {
			return fmt.Errorf("edgeimager: digest %q must use lowercase hex", string(d))
		}
	}
	return nil
}

// Verify reports whether data hashes to the digest.
func (d Digest) Verify(data []byte) bool {
	if err := d.Validate(); err != nil {
		return false
	}
	return SHA256Digest(data) == d
}

// VerifyReader streams r to completion and checks its content against the
// digest.
func (d Digest) VerifyReader(r io.Reader) error {
	if err := d.Validate(); err != nil {
		return err
	}
	h := sha256.New()
	if _, err := io.Copy(h, r); err != nil {
		return fmt.Errorf("edgeimager: reading content for digest %s: %w", d, err)
	}
	got := Digest("sha256:" + hex.EncodeToString(h.Sum(nil)))
	if got != d {
		return fmt.Errorf("%w: expected %s, computed %s", ErrDigestMismatch, d, got)
	}
	return nil
}

// Sentinel errors shared by store implementations.
var (
	// ErrNotFound indicates that a digest is unknown to the store.
	ErrNotFound = errors.New("edgeimager: blob not found")
	// ErrDigestMismatch indicates that the stored content does not hash to the
	// claimed digest.
	ErrDigestMismatch = errors.New("edgeimager: content digest mismatch")
)
