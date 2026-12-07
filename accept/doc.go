// Package accept implements a deterministic, offline acceptance library for
// temporary-identity issuance policies.
//
// The problem domain (see README.md for the full formalization) is:
//
//   - Several independent operators (运营方) jointly approve a temporary
//     identity. One sign-off sheet (签认单) in one round can sign exactly one
//     of two mutually exclusive identity claims.
//   - A policy carries several weighted thresholds that are effective in
//     parallel: a legal signature group must satisfy EVERY active threshold
//     (conjunction).
//   - Each member (签认成员) belongs to exactly one operator; one operator may
//     control several members. A member's signature only counts inside the
//     member's declared signing domains (签认域).
//   - The caller supplies operator combinations that are permitted to betray as
//     a whole (允许整组失信的运营方组合). Operators that occur in none of these
//     combinations are treated as necessarily independent and honest.
//
// The library exhaustively enumerates the inclusion-minimal legal signature
// groups for the two claims at small scale, pairs them, and checks the
// operator-level intersection rule from the task:
//
//	A pair of groups can realize a double issuance iff its operator
//	intersection contains no necessarily-independent-honest operator.
//
// When a conflict is possible the library returns the two signature groups and
// the covering betrayal-group witness. When the policy is safe it returns the
// weakest intersection guarantee (the smallest set of necessarily honest
// operators that every conflicting attempt must cross). During a policy
// rotation, CrossCheckRotation analyzes the old set, the new set and the
// combined overlap-window set and cross-checks verdicts, guarantees and witness
// portability.
//
// This package only implements the defensive policy-acceptance reasoning
// described by the task. It does not implement cryptographic signatures, and
// it never performs any attack or exploitation. All inputs in tests and in
// cmd/acceptance-demo are synthetic local data.
package accept
