// Package localauth implements a small, in-process authenticator that can be
// shared by several accounts on one device.
//
// The package deliberately contains no network code and no credential
// transport. It models the state machine a platform authenticator needs:
// resident credentials, a device-verification gate around discovery,
// stable per-round pagination, and idempotent assertion receipts.
package localauth

import "errors"

// SiteID identifies a relying party/site.
type SiteID string

// AccountID identifies an account at a site.
type AccountID string

// CredentialID identifies one resident credential.
type CredentialID string

// DiscoveryID identifies one discovery round.
type DiscoveryID string

// Cursor is an opaque, site- and round-bound pagination cursor.
type Cursor string

// Receipt is a caller-supplied idempotency key for one selection.
type Receipt string

// Signature is the opaque output of a Signer.
type Signature []byte

// Method is a verification method that may be bound to a credential.
type Method string

const (
	// MethodPresence is a local user-presence check.
	MethodPresence Method = "presence"
	// MethodPIN is a local PIN check.
	MethodPIN Method = "pin"
	// MethodBiometric is a local biometric check.
	MethodBiometric Method = "biometric"
)

// Valid reports whether m is one of the methods understood by this package.
func (m Method) Valid() bool {
	switch m {
	case MethodPresence, MethodPIN, MethodBiometric:
		return true
	default:
		return false
	}
}

// Candidate is one discoverable credential in a fixed round snapshot.
type Candidate struct {
	CredentialID CredentialID
	Site         SiteID
	Account      AccountID
	Methods      []Method
}

// DiscoveryStatus is the state of a discovery request.
type DiscoveryStatus string

const (
	// DiscoveryWaiting is the single uniform answer returned before the user
	// has completed device verification. It is identical for sites that have
	// credentials and for sites that do not.
	DiscoveryWaiting DiscoveryStatus = "waiting"
	// DiscoveryReady means the round snapshot is fixed and candidates may be
	// returned a page at a time.
	DiscoveryReady DiscoveryStatus = "ready"
)

// DiscoveryPage is one page of a discovery round.
//
// Before verification Status is DiscoveryWaiting and both Candidates and
// NextCursor are empty. Once the round is ready, Candidates may be empty when
// a verified site has no credentials, or when the last page has been read.
// An empty NextCursor on a ready page means the snapshot is exhausted.
type DiscoveryPage struct {
	Status     DiscoveryStatus
	Candidates []Candidate
	NextCursor Cursor
}

// SignRequest is the complete input handed to a Signer. It contains no secret
// material beyond what the caller selected.
type SignRequest struct {
	CredentialID CredentialID
	Site         SiteID
	Account      AccountID
	Method       Method
	Challenge    []byte
}

// Signer signs one selected assertion. Production callers should provide a
// platform-backed implementation; tests commonly inject a recording fake.
type Signer interface {
	Sign(req SignRequest) (Signature, error)
}

// SelectRequest asks the authenticator to assert one credential from an
// already verified discovery round.
type SelectRequest struct {
	DiscoveryID  DiscoveryID
	CredentialID CredentialID
	Method       Method
	Challenge    []byte
	Receipt      Receipt
}

// SelectionResult is the cached, idempotent result of a selection.
type SelectionResult struct {
	Receipt      Receipt
	CredentialID CredentialID
	Site         SiteID
	Account      AccountID
	Method       Method
	Signature    Signature
}

// Sentinel errors. Callers may use errors.Is to distinguish them.
var (
	ErrInvalidRegistration    = errors.New("localauth: site, account and at least one valid method are required")
	ErrInvalidMethod          = errors.New("localauth: unknown verification method")
	ErrInvalidSite            = errors.New("localauth: site is required")
	ErrDiscoveryNotFound      = errors.New("localauth: discovery round not found")
	ErrDiscoveryNotVerified   = errors.New("localauth: device verification has not completed for this round")
	ErrInvalidCursor          = errors.New("localauth: cursor is invalid or belongs to another site/round")
	ErrCredentialRemoved      = errors.New("localauth: credential has been removed")
	ErrCredentialNotCandidate = errors.New("localauth: credential is not part of this round snapshot")
	ErrMethodNotAllowed       = errors.New("localauth: method is not allowed for this credential")
	ErrChallengeRequired      = errors.New("localauth: challenge is required")
	ErrReceiptRequired        = errors.New("localauth: receipt is required")
	ErrReceiptConflict        = errors.New("localauth: receipt was already used for a different selection")
	ErrSignerUnavailable      = errors.New("localauth: no signer configured")
	ErrSignFailed             = errors.New("localauth: signer failed")
)
