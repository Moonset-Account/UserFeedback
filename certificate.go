package certassoc

import (
	"crypto/sha256"
	"crypto/x509"
	"encoding/hex"
	"errors"
	"fmt"
)

// NewCertificate wraps a DER-encoded X.509 certificate and extracts its
// SubjectPublicKeyInfo encoding so that public-key selectors work without the
// caller supplying SPKI separately. The input byte slice is copied.
func NewCertificate(der []byte) (*Certificate, error) {
	if len(der) == 0 {
		return nil, errors.New("certassoc: empty certificate DER")
	}
	parsed, err := x509.ParseCertificate(der)
	if err != nil {
		return nil, fmt.Errorf("certassoc: parse certificate DER: %w", err)
	}
	return &Certificate{
		DER:  cloneBytes(der),
		SPKI: cloneBytes(parsed.RawSubjectPublicKeyInfo),
	}, nil
}

// MustNewCertificate wraps NewCertificate and panics on error. It is intended
// for synthetic fixtures and tests.
func MustNewCertificate(der []byte) *Certificate {
	c, err := NewCertificate(der)
	if err != nil {
		panic(err)
	}
	return c
}

// Fingerprint returns the lowercase hex SHA-256 fingerprint of the
// certificate DER bytes. It returns "" for a nil/empty certificate.
func (c *Certificate) Fingerprint() string {
	if c == nil || len(c.DER) == 0 {
		return ""
	}
	sum := sha256.Sum256(c.DER)
	return hex.EncodeToString(sum[:])
}

// FingerprintBytes returns the raw 32-byte SHA-256 fingerprint of the
// certificate DER bytes.
func (c *Certificate) FingerprintBytes() []byte {
	if c == nil || len(c.DER) == 0 {
		return nil
	}
	sum := sha256.Sum256(c.DER)
	return sum[:]
}

// AssociationEncoding returns the encoded bytes that a record selector asks
// for from cert: the complete DER certificate (SelectorWholeCert) or the DER
// SubjectPublicKeyInfo (SelectorPublicKey).
func AssociationEncoding(cert *Certificate, selector Selector) ([]byte, error) {
	if cert == nil {
		return nil, errors.New("certassoc: nil certificate")
	}
	switch selector {
	case SelectorWholeCert:
		if len(cert.DER) == 0 {
			return nil, errors.New("certassoc: certificate has empty DER")
		}
		return cert.DER, nil
	case SelectorPublicKey:
		if len(cert.SPKI) > 0 {
			return cert.SPKI, nil
		}
		parsed, err := x509.ParseCertificate(cert.DER)
		if err != nil {
			return nil, fmt.Errorf("certassoc: extract SubjectPublicKeyInfo: %w", err)
		}
		if len(parsed.RawSubjectPublicKeyInfo) == 0 {
			return nil, errors.New("certassoc: certificate has no SubjectPublicKeyInfo")
		}
		return parsed.RawSubjectPublicKeyInfo, nil
	default:
		return nil, fmt.Errorf("certassoc: unknown selector %d", int(selector))
	}
}

// MatchAssociation reports whether rec matches cert according to the
// record's selector and match mode. It returns an error when the record is
// malformed (unknown enum or a SHA-256 value that is not exactly 32 raw
// bytes) or the certificate encoding cannot be obtained.
func MatchAssociation(rec AssociationRecord, cert *Certificate) (bool, error) {
	if err := ValidateRecord(rec); err != nil {
		return false, err
	}
	encoding, err := AssociationEncoding(cert, rec.Selector)
	if err != nil {
		return false, err
	}
	switch rec.Match {
	case MatchRaw:
		return bytesEqual(rec.Value, encoding), nil
	case MatchSHA256:
		sum := sha256.Sum256(encoding)
		return bytesEqual(rec.Value, sum[:]), nil
	default:
		// ValidateRecord already rejects this; kept for completeness.
		return false, fmt.Errorf("certassoc: unknown match mode %d", int(rec.Match))
	}
}

// ValidateRecord checks that all record fields use known enumerations and
// that the matching value has the shape required by the match mode.
func ValidateRecord(rec AssociationRecord) error {
	switch rec.Usage {
	case UsagePublicPKIX, UsageSelfAnchor:
	default:
		return fmt.Errorf("certassoc: invalid record usage %d", int(rec.Usage))
	}
	switch rec.Target {
	case TargetLeaf, TargetAnchor:
	default:
		return fmt.Errorf("certassoc: invalid record target %d", int(rec.Target))
	}
	switch rec.Selector {
	case SelectorWholeCert, SelectorPublicKey:
	default:
		return fmt.Errorf("certassoc: invalid record selector %d", int(rec.Selector))
	}
	switch rec.Match {
	case MatchRaw, MatchSHA256:
	default:
		return fmt.Errorf("certassoc: invalid record match mode %d", int(rec.Match))
	}
	if len(rec.Value) == 0 {
		return errors.New("certassoc: association record has empty matching value")
	}
	if rec.Match == MatchSHA256 && len(rec.Value) != sha256.Size {
		return fmt.Errorf("certassoc: SHA-256 matching value must be %d raw bytes, got %d", sha256.Size, len(rec.Value))
	}
	return nil
}

// NewRawRecord builds a MatchRaw record whose Value is an exact copy of
// encoding (the caller passes either certificate DER or SPKI DER matching
// selector).
func NewRawRecord(usage Usage, target TargetKind, selector Selector, encoding []byte) AssociationRecord {
	return AssociationRecord{
		Usage:    usage,
		Target:   target,
		Selector: selector,
		Match:    MatchRaw,
		Value:    cloneBytes(encoding),
	}
}

// NewSHA256Record builds a MatchSHA256 record whose Value is the raw 32-byte
// SHA-256 digest of encoding (the caller passes the selected encoding).
func NewSHA256Record(usage Usage, target TargetKind, selector Selector, encoding []byte) AssociationRecord {
	sum := sha256.Sum256(encoding)
	return AssociationRecord{
		Usage:    usage,
		Target:   target,
		Selector: selector,
		Match:    MatchSHA256,
		Value:    sum[:],
	}
}

// RecordFromCertificate builds a record whose published value is derived from
// cert using selector and match mode. It is a convenience for synthetic
// fixtures and for callers that hold the exact certificate material.
func RecordFromCertificate(usage Usage, target TargetKind, selector Selector, match MatchMode, cert *Certificate) (AssociationRecord, error) {
	encoding, err := AssociationEncoding(cert, selector)
	if err != nil {
		return AssociationRecord{}, err
	}
	rec := AssociationRecord{
		Usage:    usage,
		Target:   target,
		Selector: selector,
		Match:    match,
	}
	if match == MatchSHA256 {
		sum := sha256.Sum256(encoding)
		rec.Value = sum[:]
	} else {
		rec.Value = cloneBytes(encoding)
	}
	return rec, nil
}

func cloneBytes(in []byte) []byte {
	if len(in) == 0 {
		return nil
	}
	out := make([]byte, len(in))
	copy(out, in)
	return out
}

func bytesEqual(a, b []byte) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
