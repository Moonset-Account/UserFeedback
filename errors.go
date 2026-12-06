package auditexport

import "errors"

// Sentinel errors returned by the library. Callers can use errors.Is to
// classify validation and authorization-state failures.
var (
	// ErrInvalidPath indicates a malformed field path rule.
	ErrInvalidPath = errors.New("auditexport: invalid field path")
	// ErrInvalidRule indicates a malformed field path rule definition.
	ErrInvalidRule = errors.New("auditexport: invalid field path rule")
	// ErrEmptyCaseID indicates that a case id was required but empty.
	ErrEmptyCaseID = errors.New("auditexport: case id must not be empty")
	// ErrDuplicateRule indicates that two rules share an id.
	ErrDuplicateRule = errors.New("auditexport: duplicate rule id")
	// ErrDuplicateReceipt indicates that two receipts share an id.
	ErrDuplicateReceipt = errors.New("auditexport: duplicate receipt id")
	// ErrDuplicateRevocation indicates that two revocation receipts share an id.
	ErrDuplicateRevocation = errors.New("auditexport: duplicate revocation id")
	// ErrUnknownRule indicates that a receipt references a rule that was not
	// registered.
	ErrUnknownRule = errors.New("auditexport: unknown rule id")
	// ErrUnknownReceipt indicates that a revocation references a receipt that
	// does not exist.
	ErrUnknownReceipt = errors.New("auditexport: unknown receipt id")
	// ErrCaseMismatch indicates that a revocation names a different case than
	// the receipt it targets (cross-case authorization is forbidden).
	ErrCaseMismatch = errors.New("auditexport: case id mismatch between revocation and receipt")
	// ErrInvalidReceipt indicates a malformed unsealing receipt.
	ErrInvalidReceipt = errors.New("auditexport: invalid unsealing receipt")
	// ErrInvalidRevocation indicates a malformed revocation receipt.
	ErrInvalidRevocation = errors.New("auditexport: invalid revocation receipt")
	// ErrUnknownCase indicates that an export was requested for a case that has
	// no ingested events.
	ErrUnknownCase = errors.New("auditexport: unknown case")
	// ErrNilPolicy indicates that a projection was started without a policy.
	ErrNilPolicy = errors.New("auditexport: policy is nil")
	// ErrNilWriter indicates that no output writer was provided.
	ErrNilWriter = errors.New("auditexport: writer is nil")
)
