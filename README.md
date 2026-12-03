# localauth — a shared on-device authenticator (Go)

`localauth` is a small, dependency-free, in-process model of a local
authenticator that several accounts on one device can share. It keeps resident
credentials, answers discovery requests, and produces one assertion signature
for the credential the user selects. It contains **no network code and no
credential transport**; the caller injects a `Signer`, so tests can observe
exactly when a signature happens.

## Public API (module `example.com/localauthenticator`, package `localauth`)

### Types

| Type | Meaning |
| --- | --- |
| `SiteID`, `AccountID`, `CredentialID`, `DiscoveryID`, `Cursor`, `Receipt` | Opaque string identifiers; the package generates `CredentialID` and `DiscoveryID`. |
| `Method` + `MethodPresence`, `MethodPIN`, `MethodBiometric` | Allowed verification methods. `Method.Valid()` reports whether the value is understood. |
| `Candidate` | One discoverable credential: `CredentialID`, `Site`, `Account`, `Methods`. |
| `DiscoveryStatus` + `DiscoveryWaiting`, `DiscoveryReady` | Round state. |
| `DiscoveryPage` | `Status`, `Candidates`, `NextCursor`. |
| `SignRequest` / `Signer` | Complete signer input (`CredentialID`, `Site`, `Account`, `Method`, `Challenge`) and the injected interface. |
| `SelectRequest` | `DiscoveryID`, `CredentialID`, `Method`, `Challenge`, `Receipt`. |
| `SelectionResult` | Cached assertion: `Receipt`, `CredentialID`, `Site`, `Account`, `Method`, `Signature`. |

### `Authenticator`

| Method | Behaviour |
| --- | --- |
| `New(signer Signer) *Authenticator` | A `nil` signer is allowed; `Select` then fails closed with `ErrSignerUnavailable`. |
| `Register(site, account, methods...) (CredentialID, error)` | Stores a resident credential bound to a site, an account and at least one valid method. Rejects empty site/account, zero methods, unknown methods. |
| `Remove(id) bool` | Revokes a credential immediately. Returns `false` for unknown IDs. |
| `StartDiscovery(site) (DiscoveryID, DiscoveryPage, error)` | Opens a round; the returned page is always `DiscoveryWaiting`. A new round supersedes the previous one. |
| `VerifyDevice(id) error` | Marks this round's device verification complete and freezes the candidate list and its order. Idempotent. |
| `Discover(id, cursor, pageSize) (DiscoveryPage, error)` | Pre-verification: always `DiscoveryWaiting` with no candidates and no cursor (uniform for sites with and without credentials). Post-verification: a page from the frozen snapshot; `pageSize <= 0` uses `DefaultPageSize` (4). |
| `NextPage(id, cursor)` | `Discover` with `DefaultPageSize`. |
| `Select(SelectRequest) (SelectionResult, error)` | Asserts exactly one frozen-snapshot credential whose `Method` is allowed; calls the injected `Signer` once per distinct receipt. |

### Sentinel errors

`ErrInvalidSite`, `ErrInvalidRegistration`, `ErrInvalidMethod`,
`ErrDiscoveryNotFound`, `ErrDiscoveryNotVerified`, `ErrInvalidCursor`,
`ErrCredentialRemoved`, `ErrCredentialNotCandidate`, `ErrMethodNotAllowed`,
`ErrChallengeRequired`, `ErrReceiptRequired`, `ErrReceiptConflict`,
`ErrSignerUnavailable`, `ErrSignFailed`. All are wrapped with context and
testable through `errors.Is`.

## Behavioural guarantees

1. **Uniform waiting gate.** Before `VerifyDevice`, `StartDiscovery` and
   `Discover` return only `Status == DiscoveryWaiting`, with zero candidates
   and no cursor — including when the site has no credentials. No signer call
   happens during discovery.
2. **Frozen round.** `VerifyDevice` snapshots the site's credentials and their
   registration order. Later registrations never join that round; the next
   verified round picks them up.
3. **Revocation wins over stale pages.** A credential that has since been
   removed still appears on an already-read page, but a *new* selection of it
   returns `ErrCredentialRemoved` and the signer is not called. A replay of an
   already-issued receipt returns that receipt's first result instead, because
   it is not a fresh attestation.
4. **One signature per selection.** Discovery never signs. `Select` signs only
   a live, in-snapshot, site-matching credential whose frozen method list
   allows the requested method. Other candidates are never signed.
5. **Idempotent receipts.** The `(DiscoveryID, Receipt)` pair is the
   idempotency key. Repeating an identical selection returns the first result
   (success or failure) without a second signer call. Reusing a receipt with
   different parameters returns `ErrReceiptConflict`. Receipts are scoped per
   round.
6. **Cursor lifetime.** A cursor is bound to one round and its site. Starting a
   new round retires the old round, so its cursors fail with
   `ErrDiscoveryNotFound`; replaying an old cursor against a different round
   fails with `ErrInvalidCursor`. Forged cursors are rejected the same way.
7. **Concurrency.** All methods take an internal lock; `Select` holds it across
   the signer call, so concurrent replays of one receipt still produce one
   signature. The race detector is clean.

## Running the tests

```
go test ./...
go test -race ./...
```

Requires Go 1.20.2 (see `go.mod`). No third-party modules are used.

## Verification scope (what the tests actually assert)

All tests use synthetic, in-memory data; no real site, network or credential
is touched. `localauth_test.go` covers:

- uniform waiting state before verification, for a site with credentials and
  for one with none, plus the ready-but-empty page for an empty site;
- stable, registration-ordered pagination across several page sizes, a repeated
  independent read producing identical pages, and a removal mid-round not
  renaming or shrinking the frozen snapshot;
- post-verification registration staying out of the current round and
  appearing in the next;
- several accounts (and a foreign-site account) sharing one authenticator, with
  only same-site selected accounts signed;
- removal blocking a signature from a stale page while a sibling credential
  still signs, and a post-removal replay of an existing receipt returning the
  cached result without re-signing;
- exactly one signer call for the selected candidate, none for discovery or
  rejected selections;
- idempotent receipt replay (success and failure cached), receipt conflict, and
  the same receipt text being independent across rounds;
- missing receipt/challenge rejected before any signature;
- old cursors failing after switching sites, against a retired round, and
  forged cursors;
- registration validation, nil signer fail-closed, and concurrent replay
  signing once.

`go test ./...` and `go test -race ./...` pass in this workspace.
