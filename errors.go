// Package encryptedindex implements a stateful, encrypted keyword index with
// forward-only append chains and point-in-time query capabilities.
//
// Threat model and protocol summary
// ---------------------------------
//
// For every keyword the storage layer keeps a hash chain of encrypted links.
// Each association change (add or revoke a document) allocates an independent
// fresh 32-byte link secret. The storage location of the new record and the
// AES-256-GCM key that seals it are both derived from that secret with
// domain-separated HKDF-SHA256. The authenticated record plaintext carries the
// previous link secret, the keyword, a contiguous sequence number, the
// document code and the operation.
//
// A query token is a signed bearer capability containing the authorized head
// secret. Querying walks from that head towards the past: derive the location
// and record key from the current secret, authenticate and open the record,
// then continue with the previous secret embedded in the authenticated
// plaintext. Because every later link uses an independent secret that is only
// referenced by the link after it, a token minted at an older head can never
// reach records appended afterwards.
//
// The writer persists the encrypted record first and only then atomically
// commits the new head together with the idempotency intent. A crash in the
// window between those two steps leaves an unreachable orphan record; the
// committed head and all old tokens keep their previous view.
package encryptedindex

import (
	"errors"
	"fmt"
)

// Protocol-level sentinel errors. Callers should use errors.Is to classify
// failures; Query also reports incompleteness through QueryResult.Complete and
// QueryResult.Fault.
var (
	// ErrNotFound is returned by the Store when a record, head or intent does
	// not exist.
	ErrNotFound = errors.New("encryptedindex: not found")

	// ErrAuthenticationFailed wraps an AEAD authentication failure (tampered
	// or mis-keyed record).
	ErrAuthenticationFailed = errors.New("encryptedindex: record authentication failed")

	// ErrMalformedRecord means a stored blob or decoded record is structurally
	// invalid.
	ErrMalformedRecord = errors.New("encryptedindex: malformed record")

	// ErrChainBroken means traversal cannot continue because a link is missing
	// or the chained metadata (sequence / genesis marker) is inconsistent.
	ErrChainBroken = errors.New("encryptedindex: chain broken")

	// ErrIncompleteQuery is returned by Query when the traversal hit an
	// authentication or chain fault. The returned QueryResult still contains
	// every document state recovered before the fault.
	ErrIncompleteQuery = errors.New("encryptedindex: query result incomplete")

	// ErrInvalidToken means a query token is malformed, fails its integrity
	// check, or carries impossible metadata.
	ErrInvalidToken = errors.New("encryptedindex: invalid query token")

	// ErrTokenConsumed is returned by QueryOnce when a one-time token has
	// already been presented.
	ErrTokenConsumed = errors.New("encryptedindex: query token already consumed")

	// ErrRequestConflict means the same idempotency request id was reused with
	// a different mutation fingerprint.
	ErrRequestConflict = errors.New("encryptedindex: request id reused with different payload")

	// ErrHeadConflict means the committed head did not match the expected
	// predecessor (concurrent committed mutation). The client retries with a
	// fresh link secret.
	ErrHeadConflict = errors.New("encryptedindex: keyword head conflict")

	// ErrSimulatedPowerLoss is returned by fault-injection hooks to model an
	// instantaneous power loss. It is only used by tests and simulation code.
	ErrSimulatedPowerLoss = errors.New("encryptedindex: simulated power loss")
)

// Op is the association operation encoded in a record.
type Op byte

const (
	// OpAdd associates a document with the keyword.
	OpAdd Op = 1
	// OpRevoke removes a previously established association.
	OpRevoke Op = 2
)

// Valid reports whether the operation is one of the supported values.
func (o Op) Valid() bool { return o == OpAdd || o == OpRevoke }

// String returns the canonical lowercase operation name.
func (o Op) String() string {
	switch o {
	case OpAdd:
		return "add"
	case OpRevoke:
		return "revoke"
	default:
		return fmt.Sprintf("op(%d)", byte(o))
	}
}

// QueryFaultKind classifies why a query result is incomplete.
type QueryFaultKind string

const (
	FaultInvalidToken    QueryFaultKind = "invalid_token"
	FaultAuthentication  QueryFaultKind = "authentication_failed"
	FaultMalformedRecord QueryFaultKind = "malformed_record"
	FaultMissingRecord   QueryFaultKind = "missing_record"
	FaultChainGap        QueryFaultKind = "chain_gap"
	FaultKeywordMismatch QueryFaultKind = "keyword_mismatch"
)

// QueryFault describes the first point at which backward traversal could not
// be trusted or continued.
type QueryFault struct {
	// Kind is the machine-readable fault class.
	Kind QueryFaultKind
	// Seq is the sequence number expected at the failing link (0 if unknown).
	Seq uint64
	// Location is the storage location that was looked up for the link.
	Location [32]byte
	// Err is the underlying error, if any.
	Err error
}

// Error implements error.
func (f *QueryFault) Error() string {
	if f == nil {
		return "encryptedindex: query fault"
	}
	if f.Err != nil {
		return fmt.Sprintf("encryptedindex: incomplete query at seq=%d loc=%x: %s", f.Seq, f.Location[:8], f.Err)
	}
	return fmt.Sprintf("encryptedindex: incomplete query at seq=%d loc=%x: %s", f.Seq, f.Location[:8], f.Kind)
}

// Unwrap exposes the underlying sentinel so errors.Is works on the fault.
func (f *QueryFault) Unwrap() error {
	if f == nil {
		return nil
	}
	return f.Err
}

// Keyword is the search keyword the index is built for.
type Keyword string

// DocCode is the document代号 (document code / identifier).
type DocCode string
