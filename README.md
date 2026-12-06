# Envelope Migration

An offline Go implementation of an **envelope-encryption master-key rotation
state machine** for a block store.

A data block's ciphertext is encrypted under a *data key*. That data key is
*wrapped* (enveloped) under a *master key*, producing envelopes. Snapshots of a
block reference the wrapped envelope they were created with, so rotating the
master key never has to rewrite the block's ciphertext.

The package migrates a block from an old master key to a new one in a
crash-safe, ordered sequence, and only removes the old envelopes after an
independent read confirms the new envelope recovers the same data key.

> The key module shipped here (`SyntheticKeyModule`) is **deterministic
> synthetic cryptography for tests and offline demos only**. It is not
> production cryptography and must never protect real data.

## The safety ordering

For each block the migrator performs exactly these persisted phases:

1. **trial** (`new` → `created`) — try to unwrap the old envelope set. If no
   envelope yields the data key the block is `blocked` as **unreadable**. If
   two working envelopes yield different keys the block is `blocked` as
   **inconsistent**. Otherwise the recovered key's SHA-256 fingerprint is
   stored, the data key is wrapped under the new master, and the new envelope
   is persisted.
2. **verify** (`created` → `verified`) — **re-read the record from the store**
   (an independent read path), unwrap the persisted new envelope, and compare
   against the stored fingerprint. Only an exact match advances. A failure
   leaves the record in `created` with the old envelopes intact.
3. **retire** (`verified` → `retired`) — remove the old envelopes from the
   active read path. Only reachable after a successful independent verify.

The block's ciphertext digest is fixed at `Begin` and never modified; the
engine only carries it across phases and re-checks it on demand.

Every phase is saved before the next runs, so a new process (restart) resumes
from the persisted state. Because `verify` compares against the *persisted*
fingerprint rather than re-reading old envelopes, resuming works even if the
old master key is already unavailable.

## Public API

Package import path: `envelope-migration`.

### Types

| Type | Purpose |
| --- | --- |
| `BlockID`, `DataKeyID`, `MasterKeyID`, `EnvelopeID` | Typed identifiers |
| `Digest` | SHA-256 of a block's ciphertext (fixed across migration) |
| `Envelope` | One wrapped copy of a data key (`ID`, `MasterKeyID`, `DataKeyID`, `Wrapped`) |
| `EnvelopeRef` | Auditable, non-secret reference (`BlockID`, `EnvelopeID`, masters, data key) |
| `Input` | Everything needed to start a block migration |
| `Record` | Persisted migration state (phase, old/new envelopes, fingerprint, revision) |
| `Snapshot` | Point-in-time block reference pinned to a confirmed envelope path |
| `StepResult` | Per-step report: outcome, state, working/corrupt envelopes, reachable flag, reason |
| `RetirementReport` | Whether a master can be retired, plus blocking refs and blocked blocks |

### Constructor / interface

- `KeyModule` — injectable interface with `Wrap(master, dataKeyID, key)` and
  `TryUnwrap(envelope)`.
- `New(keys KeyModule, store Store) *Migrator`
- `Store` — `Load(block)`, `Save(record)`, `List()`; `NewMemoryStore()` provides
  a concurrency-safe in-memory implementation that deep-copies records so the
  store acts as a genuine independent read path.
- `NewSyntheticKeyModule()` — deterministic offline `KeyModule` with `AddMaster`,
  `RemoveMaster`, `CorruptEnvelope`, `ClearCorruption`, `FailNextWrap` for
  testing.

### Migrator methods

- `Begin(Input) error` — persist the initial record. Idempotent on equal input;
  returns `ErrInputConflict` on divergent digest / data key / master ids;
  validates every supplied old envelope's data-key and master binding.
- `Advance(block) (StepResult, error)` — perform exactly one persisted phase.
- `Run(block) ([]StepResult, error)` — drive a block to `retired` or `blocked`,
  returning the steps taken. This is the restart-friendly entry point.
- `RegenerateNewEnvelope(block) error` — discard an unverified new envelope and
  re-wrap; recovery from a persistently corrupt new envelope (only in `created`).
- `CreateSnapshot(id, block) (Snapshot, error)` — pin a snapshot to the block's
  **confirmed** read path, serialized per block so concurrent creators agree.
- `Snapshot(id) (Snapshot, bool)`, `Snapshots() []Snapshot`,
  `ReadThroughSnapshot(id) ([]byte, Snapshot, error)`.
- `RetirementReport(master) (RetirementReport, error)` — can this master be
  retired, and which block/envelope references block it.
- `VerifyCiphertextDigest(block, ciphertext) error` — enforce the invariant
  that the data ciphertext is unchanged.

### Errors

`ErrBlockUnreadable`, `ErrDigestMismatch`, `ErrInputConflict`,
`ErrVerification`, `ErrKeyInconsistent`, `ErrUnknownBlock`,
`ErrInvalidInput`, `ErrSnapshotNotFound`, `ErrCorruptedEnvelope` (sentinel
wrapped by key modules). All are comparable with `errors.Is`.

## Semantics worth calling out

- **Corrupt vs unreadable.** A damaged envelope is reported in
  `StepResult.CorruptEnvelopes` even when other envelopes keep the block
  readable; only when *no* path remains does the block become
  `blocked`/unreadable. Since a blocked record re-probes its retained
  envelopes, the report also surfaces the inconsistent-but-readable case
  (`DataKeyReachable == true`, `Err == ErrKeyInconsistent`).
- **Snapshots and retirement.** A snapshot taken before verification pins the
  working old envelopes; when the new envelope is verified, those snapshots
  are **rebound** to the confirmed new envelope (the fingerprints prove the
  same data key). A snapshot's block is pinned under the same per-block lock
  that retirement uses, so racing snapshot creation cannot capture an
  envelope that is about to disappear.
- **Blocking refs.** The retirement report counts only envelopes still on the
  active read path (`Record.Old`). Retired blocks hold none; blocked blocks
  retain theirs — that is why a blocked block keeps its master un-retirable.

## Running

Requires Go 1.20.2. From the workspace root:

```
go test ./...            # full suite
go test -race ./...      # suite under the race detector
go run ./cmd/demo        # one offline migration walk, printed step by step
```

`go run ./cmd/demo` uses only synthetic keys and in-memory storage. In the
environment where this was built, `go run` required an approval that was not
granted, so the demo was **compiled but not executed** here; `go test ./...`
confirms it builds (the `cmd/demo` package appears with `[no test files]`). The
migration walk it prints is exercised end-to-end by the test suite.

## Verification scope (what the tests actually exercise)

The suite is entirely offline and uses synthetic keys and in-memory stores.
It covers, with assertions on real execution:

- **Happy path** — trial → created → verified → retired, asserting the new
  envelope is not the path before verification and is the only path after
  retirement; the recovered key equals the original; the ciphertext digest is
  unchanged.
- **Restart after each persisted phase** — a fresh `Migrator` over the same
  store resumes from `new`, `created`, and `verified` and reaches `retired` with
  the digest intact; resumption from `created` still verifies after the old
  master is removed.
- **Damage handling** — one corrupt envelope among two keeps the block
  readable (`OutcomeCorruptNoted`); all-corrupt blocks the block as unreadable
  and retains its envelopes for audit; the same corrupt envelope is reported
  as unreadable for a single-envelope block but readable when a healthy sibling
  exists.
- **Inconsistent envelopes** — two readable envelopes yielding different
  data keys block as `ErrKeyInconsistent` while reporting reachability.
- **Verification failure** — a corrupt new envelope fails independent
  verification, keeps the record in `created`, retains the old envelopes, and
  completes after `RegenerateNewEnvelope`.
- **Digest invariant** — tampering with the ciphertext is detected before and
  after migration.
- **Wrap failure** — a failing wrap leaves the record in `new` and a retry
  succeeds.
- **Concurrency** — dozens of concurrent snapshot creations all pin the same
  confirmed envelope; snapshots racing the retire step remain readable; verified
  by `go test -race`.
- **Retirement reporting** — the verdict flips from `CANNOT` to `CAN` only after
  every block retires; a blocked block keeps the master un-retirable and lists
  its blocking refs; an empty store is trivially retirable; multiple old
  envelopes are counted correctly.
- **Input validation** — empty ids, equal masters, missing/duplicate/ mis-bound
  envelopes, and ciphertext/digest mismatch are all rejected.

## Non-goals

This package implements only the defensive state-machine logic described above.
It contains no exploit, attack, or bypass payload and contacts no external
system. The synthetic key module is a test double, not a cryptographic
implementation.
