// Package certassoc implements an offline decision maker for authenticated
// certificate association records (DANE/TLSA-style records) used by a mail
// delivery pipeline.
//
// The package is a pure, side-effect-free library: it performs no DNS
// queries, no network access and no cryptographic chain-signature
// verification. The DNS verification layer supplies a DNSResult (one of the
// four verification verdicts plus the published association records), and the
// handshake layer supplies already verified Chain values together with their
// verification metadata. Decide combines the two and returns exactly one of
// the three delivery conclusions — usable, defer delivery, or fall back to
// the ordinary delivery policy — and, on success, retains the selected chain
// and record in Decision.Selected.
//
// The decision table and the matching/usage rules are documented in README.md.
package certassoc

import "fmt"

// DNSStatus is the verdict produced by the DNS verification layer for the
// certificate-association record RRset of the delivery name.
type DNSStatus string

const (
	// DNSStatusSecure means the RRset passed authenticated verification
	// (DNSSEC secure) and the carried records are authentic published
	// association records.
	DNSStatusSecure DNSStatus = "secure"

	// DNSStatusProvenNoRecords means an authenticated NODATA/NXDOMAIN proof
	// establishes that no association records are published for the name.
	DNSStatusProvenNoRecords DNSStatus = "proven-no-records"

	// DNSStatusIndeterminate means verification could not be completed
	// (transient resolver failure, timeout, inconclusive/unsupported state).
	DNSStatusIndeterminate DNSStatus = "indeterminate"

	// DNSStatusInvalid means verification explicitly failed (for example a
	// bogus DNSSEC signature chain). Data carried with this status must never
	// be treated as authenticated.
	DNSStatusInvalid DNSStatus = "invalid"
)

// String returns the stable machine-readable status code.
func (s DNSStatus) String() string { return string(s) }

// Outcome is one of the three delivery conclusions returned by Decide.
type Outcome string

const (
	// OutcomeUsable means at least one authenticated association record
	// matched an eligible, already-verified chain; the delivery may rely on
	// the published certificate association.
	OutcomeUsable Outcome = "usable"

	// OutcomeDefer means delivery must be postponed (DNS verification
	// unavailable/invalid, or authenticated records existed but none could
	// be matched). The message should be retried later / handled by the
	// delivery queue rather than downgraded.
	OutcomeDefer Outcome = "defer"

	// OutcomeOrdinary means no authenticated association is in force (the
	// DNS layer proved absence of records, or a secure RRset was empty);
	// the delivery end should use its ordinary delivery/TLS policy.
	OutcomeOrdinary Outcome = "ordinary"
)

// String returns the stable machine-readable outcome code.
func (o Outcome) String() string { return string(o) }

// Reason explains why an Outcome was chosen. Reason codes are stable and safe
// to use in logs and metrics.
type Reason string

const (
	// ReasonMatched: a secure RRset contained a record that matched an
	// eligible chain.
	ReasonMatched Reason = "matched"

	// ReasonAuthenticatedNoRecords: the DNS layer returned an authenticated
	// proof that no association records exist.
	ReasonAuthenticatedNoRecords Reason = "authenticated-no-records"

	// ReasonSecureEmptyRRSet: the DNS verdict was secure but the record set
	// itself was empty (authenticated empty RRset).
	ReasonSecureEmptyRRSet Reason = "secure-empty-rrset"

	// ReasonDNSIndeterminate: DNS verification was indeterminate; records
	// cannot be relied upon this attempt.
	ReasonDNSIndeterminate Reason = "dns-indeterminate"

	// ReasonDNSInvalid: DNS verification explicitly failed; the carried data
	// is not authenticated.
	ReasonDNSInvalid Reason = "dns-invalid"

	// ReasonUnknownDNSStatus: an unrecognised DNS verdict was supplied; the
	// conservative choice is to defer.
	ReasonUnknownDNSStatus Reason = "dns-status-unknown"

	// ReasonAuthenticatedMismatch: the RRset was authenticated and contained
	// records, but every record failed to match an eligible chain. This is
	// deliberately distinct from an authenticated no-records result.
	ReasonAuthenticatedMismatch Reason = "authenticated-records-no-match"
)

// RecordStatus is the per-record evaluation result carried in
// RecordEvaluation.
type RecordStatus string

const (
	// RecordStatusMatched: the record matched at least one eligible chain.
	RecordStatusMatched RecordStatus = "matched"
	// RecordStatusNoMatch: the record is well-formed but no chain certificate
	// produced the expected encoded value.
	RecordStatusNoMatch RecordStatus = "no-match"
	// RecordStatusIneligible: the encoded value matched a chain certificate
	// but the record's usage trust condition was not satisfied.
	RecordStatusIneligible RecordStatus = "ineligible"
	// RecordStatusMalformed: the record fields or matching value are invalid.
	RecordStatusMalformed RecordStatus = "malformed"
)

// String returns the stable status code.
func (s RecordStatus) String() string { return string(s) }

// Usage is the trust usage class of an association record. The specification
// defines two behavioural classes:
//
//   - UsagePublicPKIX ("需公共信任"): the record may only select a chain that
//     fully passed public PKIX validation (Chain.PublicTrusted == true).
//   - UsageSelfAnchor ("自带锚"): the record asserts a self-supplied trust
//     anchor; the matching anchor certificate must be found on the same chain
//     and the handshake must have verified the delivery name under that
//     anchor (Chain.AnchorChecks).
type Usage int

const (
	// UsagePublicPKIX is the public-trust usage class (TLSA PKIX-TA/PKIX-EE
	// style constraints).
	UsagePublicPKIX Usage = iota + 1
	// UsageSelfAnchor is the self-anchored usage class (TLSA DANE-TA style).
	UsageSelfAnchor
)

// String returns the stable usage code.
func (u Usage) String() string {
	switch u {
	case UsagePublicPKIX:
		return "public-pkix"
	case UsageSelfAnchor:
		return "self-anchor"
	default:
		return fmt.Sprintf("Usage(%d)", int(u))
	}
}

// TargetKind identifies which certificate of a chain a record compares
// against.
type TargetKind int

const (
	// TargetLeaf compares against the leaf (end-entity) certificate, which is
	// Certs[0] in presentation order.
	TargetLeaf TargetKind = iota + 1
	// TargetAnchor compares against a trust-anchor certificate anywhere in
	// the same chain (the first byte-matching certificate is the matched
	// anchor).
	TargetAnchor
)

// String returns the stable target code.
func (t TargetKind) String() string {
	switch t {
	case TargetLeaf:
		return "leaf"
	case TargetAnchor:
		return "trust-anchor"
	default:
		return fmt.Sprintf("TargetKind(%d)", int(t))
	}
}

// Selector selects the encoding of the matched certificate.
type Selector int

const (
	// SelectorWholeCert uses the complete DER certificate encoding.
	SelectorWholeCert Selector = iota + 1
	// SelectorPublicKey uses the DER SubjectPublicKeyInfo encoding.
	SelectorPublicKey
)

// String returns the stable selector code.
func (s Selector) String() string {
	switch s {
	case SelectorWholeCert:
		return "whole-cert"
	case SelectorPublicKey:
		return "public-key"
	default:
		return fmt.Sprintf("Selector(%d)", int(s))
	}
}

// MatchMode selects how the published value is compared with the selected
// encoding.
type MatchMode int

const (
	// MatchRaw requires exact byte equality with the selected encoding.
	MatchRaw MatchMode = iota + 1
	// MatchSHA256 compares the 32-byte SHA-256 digest of the selected
	// encoding with the published value (Value must be the raw 32 digest
	// bytes, not its hexadecimal presentation).
	MatchSHA256
)

// String returns the stable match-mode code.
func (m MatchMode) String() string {
	switch m {
	case MatchRaw:
		return "raw-bytes"
	case MatchSHA256:
		return "sha256"
	default:
		return fmt.Sprintf("MatchMode(%d)", int(m))
	}
}

// Certificate is the certificate material supplied by the handshake layer.
// The decider does not verify signatures; it only compares encodings.
type Certificate struct {
	// DER is the complete DER encoding of the X.509 certificate (the
	// whole-certificate encoding).
	DER []byte

	// SPKI is the DER encoding of SubjectPublicKeyInfo (the public-key
	// encoding). If empty, AssociationEncoding extracts it by parsing DER
	// with crypto/x509.
	SPKI []byte
}

// AssociationRecord is one authenticated certificate association record as
// published by the DNS layer (a TLSA-style record).
type AssociationRecord struct {
	// Usage is the trust usage class governing chain eligibility.
	Usage Usage
	// Target selects leaf certificate or trust anchor as the comparison
	// object.
	Target TargetKind
	// Selector selects whole certificate or public-key (SPKI) encoding.
	Selector Selector
	// Match selects raw-byte equality or SHA-256 digest comparison.
	Match MatchMode
	// Value is the published matching data in wire form:
	// for MatchRaw it is the exact expected encoding; for MatchSHA256 it is
	// the 32 raw bytes of the SHA-256 digest.
	Value []byte
	// Tag is an optional opaque label for diagnostics (for example the
	// original record index or RDATA presentation). It is never used in
	// matching.
	Tag string
}

// DNSResult is the DNS verification layer's output for one association
// record lookup.
type DNSResult struct {
	// Status is the four-valued verification verdict.
	Status DNSStatus
	// Records are the association records delivered together with the
	// verdict. They are authoritative only when Status == DNSStatusSecure.
	Records []AssociationRecord
}

// AnchorVerification is the handshake layer's verified-name result for one
// trust anchor that appears in a Chain.
type AnchorVerification struct {
	// Anchor is the certificate that acted as the trust anchor. It must be
	// one of the Chain.Certs for the self-anchor rule to apply.
	Anchor *Certificate
	// VerifiedNames are the DNS names the handshake verified for the chain
	// under this anchor.
	VerifiedNames []string
}

// Chain is one certificate chain already processed and verified by the
// handshake side. Certs are in presentation order: leaf first, then issuing
// CAs; the trust anchor may be included as the last certificate.
type Chain struct {
	// ID is an optional stable identifier assigned by the handshake layer.
	ID string
	// Certs is the ordered certificate list (leaf first).
	Certs []*Certificate
	// PublicTrusted reports whether the handshake completed full PKIX path
	// validation against the public trust store, including validity and
	// name checks.
	PublicTrusted bool
	// AnchorChecks carries self-anchored verification results. Each entry
	// binds an anchor certificate (matched by its DER SHA-256 fingerprint)
	// to the names verified under it.
	AnchorChecks []AnchorVerification
}

// DecideInput bundles everything the offline decider needs.
type DecideInput struct {
	// DNS is the DNS verification layer verdict and records.
	DNS DNSResult
	// ServiceName is the DNS name of the delivery destination the handshake
	// connected to (the MX/TLS hostname). It is used for the self-anchor
	// verified-name check.
	ServiceName string
	// Chains are the certificate chains already verified by the handshake
	// side, in handshake presentation order.
	Chains []Chain
}

// Selection is the retained winning (record, chain) pair.
type Selection struct {
	// RecordIndex is the index of the selected record in DNSResult.Records.
	RecordIndex int
	// Record is the selected record (value copy; its byte slice is shared
	// read-only with the input).
	Record AssociationRecord
	// ChainIndex is the index of the selected chain in DecideInput.Chains.
	ChainIndex int
	// ChainID is Chain.ID of the selected chain.
	ChainID string
	// Chain is the selected chain (struct copy; certificate pointers are
	// shared read-only).
	Chain Chain
	// CertIndex is the index within Chain.Certs of the certificate that
	// satisfied the byte/digest match.
	CertIndex int
	// MatchedFingerprint is the lowercase hex SHA-256 fingerprint of the
	// matched certificate DER.
	MatchedFingerprint string
	// VerifiedName is the service name accepted by the self-anchor name
	// check; empty for public-trust usages (public validation already
	// covered names).
	VerifiedName string
}

// ChainEvaluation is the diagnostic result of trying one (record, chain).
type ChainEvaluation struct {
	// ChainIndex is the chain index.
	ChainIndex int
	// ChainID is the chain ID.
	ChainID string
	// ByteMatched reports whether an encoding comparison succeeded.
	ByteMatched bool
	// CertIndex is the first matching certificate index, or -1.
	CertIndex int
	// Eligible reports whether the usage trust condition was also satisfied.
	Eligible bool
	// VerifiedName is the service name covered by an anchor check.
	VerifiedName string
	// Reasons explains a non-match or ineligibility.
	Reasons []string
}

// RecordEvaluation is the diagnostic result of evaluating one record across
// all chains.
type RecordEvaluation struct {
	// RecordIndex is the record index.
	RecordIndex int
	// Status is the per-record aggregate status.
	Status RecordStatus
	// Detail is a human-readable summary.
	Detail string
	// Chains holds the per-chain evaluations.
	Chains []ChainEvaluation
}

// Decision is the decider's output.
type Decision struct {
	// Outcome is one of OutcomeUsable, OutcomeDefer or OutcomeOrdinary.
	Outcome Outcome
	// Reason is the stable machine-readable explanation.
	Reason Reason
	// Selected is the retained winning pair, non-nil only when
	// Outcome == OutcomeUsable.
	Selected *Selection
	// Evaluations retains per-record/per-chain diagnostics for the secure
	// path (including the all-mismatch case).
	Evaluations []RecordEvaluation
	// AuthenticatedRecordsPresent reports that the DNS verdict was secure and
	// at least one record was carried. This distinguishes an authenticated
	// mismatch from an authenticated absence.
	AuthenticatedRecordsPresent bool
}
