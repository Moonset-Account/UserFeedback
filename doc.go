// Package auditexport implements a defensive, case-scoped streaming export
// library for audit events.
//
// The library projects nested JSON-like objects through field-path rules that
// are authorized by range-bearing unsealing receipts bound to a case and an
// event occurrence time. Its guarantees, which are exercised by the tests in
// this module, are:
//
//   - Authorization is decided exclusively against the ORIGINAL source path
//     (including original array indices). Indices assigned in the public
//     export are renumbered compactly and are never fed back into matching.
//   - A sealed parent may still expose individually unsealed descendants; the
//     projected output contains only the containers strictly required to reach
//     allowed fields, with no sealed siblings.
//   - Arrays keep the relative order of allowed elements, drop disallowed
//     elements without null holes, and renumber public indices from zero, so
//     the public shape cannot reveal the original array length.
//   - Every export produces an internal SourceMap linking each public field
//     back to its original source path and the grant that authorized it.
//   - Receipts and revocations are bound to a case ID; grants from another
//     case can never authorize an export, and a revocation for one case cannot
//     target another case's receipt.
//   - Applying one revocation receipt and re-running the case export yields a
//     new public payload and source map with the revoked grant removed.
//
// The core entry point is Export; Exporter is an optional in-memory case
// registry used to demonstrate ingestion, revocation and re-export. The
// package depends only on the Go standard library.
package auditexport
