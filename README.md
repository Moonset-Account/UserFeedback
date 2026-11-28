# msgrecv — authenticated fragment reassembly for a dedicated line

`msgrecv` is a pure-Go (1.20) receiver module for an application that receives
batches of messages which the transport splits into independently authenticated
fragments. The application layer accepts a message only when the whole byte
range is present, every fragment is authenticated, and the assembled length
matches the separately authenticated total length.

It is a state machine over in-memory events: no I/O, no network, no
dependencies outside the standard library.

## Public API

All types live in package `msgrecv` (`receiver.go`).

```go
type Generation uint64
type MessageID uint64
type Key struct { Gen Generation; ID MessageID } // message identity

type Event struct {
    Kind   EventKind // EventTotal | EventFragment | EventConfirm
    Key    Key
    Offset int      // fragment start, or confirmation start
    Length int      // confirmation length
    Data   []byte   // fragment payload
    Total  uint64   // authenticated total length
    Seq    uint64   // monotonic confirmation sequence
}

type Outcome struct {
    Kind     OutcomeKind // Ignored | Buffered | Delivered | Quarantined | Rejected | Confirmed
    Key      Key
    Reason   string      // stable reason string (see constants)
    Delivery *Delivery   // non-nil on delivery
    Ack      *Ack        // non-nil when a fragment was accepted (even a duplicate)
    Evicted  []Key       // messages dropped to satisfy quota
}

type Limits struct {
    MaxMessageBytes  int // per-message total cap
    MaxBufferedBytes int // summed fragment bytes across in-flight messages
    MaxInFlight      int // number of in-flight messages
    MaxHistory       int // remembered delivered/quarantined/evicted keys + confirm sets
}

func NewReceiver(limits Limits) *Receiver
func (r *Receiver) Handle(ev Event) Outcome      // safe for concurrent use
func (r *Receiver) Inspect(k Key) MessageInfo    // per-key snapshot: state, bytes, total
func (r *Receiver) Stats() Stats                 // counters + gauges
```

`Stats` exposes `BufferedBytes`, `InFlight`, `DeliveredMessages`,
`QuarantinedMessages`, `EvictedMessages`, `Confirmations`.

Zero-value `Limits` fields fall back to defaults (1 MiB per message, 8 MiB
buffered, 1024 in-flight, 65536 history entries). Negative fields mean "no
limit".

## Rules implemented

- **Identity** is `(Generation, MessageID)`. The same numeric ID on two
  generations is two unrelated messages, asserted independently in both
  directions (`TestSameIDDifferentGenerationsAreIndependent`,
  `TestInterleavedGenerationsSameIDDeliverInIsolation`,
  `TestSameIDGenerationsCannotCrossContaminate`).
- **Identical resend merges**; overlapping identical bytes are not stored twice
  and are still acknowledged (`ReasonDuplicateIdentical`).
  `TestIdenticalDuplicateIsMerged`, `TestPartialOverlapIdenticalMergesOnlyNewBytes`.
- **One conflicting byte isolates the whole message.** The message is
  quarantined, its buffer is released, and later fragments — even consistent
  ones that would complete it — are ignored (`ReasonContentConflict`).
  `TestContentConflictQuarantinesWholeMessage`, `TestConflictAfterConflictStaysQuarantined`.
- **Conflicting totals** quarantine (`ReasonConflictingTotal`).
- **Range checking.** Fragments past a known total quarantine; a total that
  undercuts already-buffered data quarantines; negative offsets are rejected.
  A fragment seen before the total is held and re-validated when the total
  arrives.
- **Exact-length delivery.** The covered byte count must equal the
  authenticated total. Short-by-one does not deliver until the missing byte
  arrives (`TestExactByteCountRequired`). A single fragment spanning the whole
  message delivers on arrival without occupying the reassembly buffer.
- **Zero length.** `Total = 0` delivers an empty message immediately, with no
  fragments, exactly once (`TestZeroLengthMessageDeliveredOnTotal`). An empty
  fragment is ignored and creates no state (`TestEmptyFragmentIsIgnored`).
- **Quota.** Under `MaxBufferedBytes` / `MaxInFlight` pressure the oldest
  in-flight messages are evicted. A fragment that could never fit is rejected
  without sacrificing anyone (`TestOversizedFragmentRejectedWithoutEvicting`).
- **Stale confirmation cannot restore evicted data.** Confirmations are a
  per-key merged range ledger; they never create a message, allocate buffer, or
  complete a message. A confirmation for an evicted key leaves it evicted and
  restored bytes at zero; a later re-declaration starts empty
  (`TestEvictionUnderByteQuotaThenStaleConfirmCannotRestore`,
  `TestEvictionResetsPartialProgress`).
- **Out-of-order confirmations** are recorded regardless of sequence order and
  are idempotent by range coverage
  (`TestConfirmationsOutOfOrderAreLedgered`,
  `TestOverlappingConfirmationIsIdempotent`).
- **Delivered messages** release their buffer and ignore further fragments
  (`TestDeliveredMessageIgnoresLateFragments`).

## Run

```sh
go test ./...
go test -race ./...
go vet ./...
```

Uses only the Go standard library. Verified with `go1.20.2` on darwin/arm64.

## Verification scope

All tests drive synthetic in-memory event streams; there is no network,
filesystem, or external fixture. Coverage:

| Area | Tests |
| --- | --- |
| Happy path, out-of-order, total-first/last | `TestHappyPathThreeFragmentsAnyOrder`, `TestReassemblyOutOfOrderWithTotalFirst`, `TestTotalArrivesLastAndCompletes` |
| Half message held across interleaved traffic | `TestHalfMessageStaysInFlightAcrossEvents` |
| Zero / empty | `TestZeroLengthMessageDeliveredOnTotal`, `TestZeroLengthMessageViaEmptyFragmentAfterZeroTotal`, `TestEmptyFragmentIsIgnored`, `TestZeroLengthThenNonEmptyFragmentConflicts` |
| Boundaries | `TestExactByteCountRequired`, `TestFragmentBeyondTotalQuarantines`, `TestFragmentBeforeTotalOutOfRangeIsRejectedAtTotal`, `TestNegativeOffsetRejected`, `TestHugeOffsetRejected`, `TestTotalTooLargeQuarantines`, `TestOversizeTotalAfterFragmentQuarantines` |
| Duplicate / conflict | `TestIdenticalDuplicateIsMerged`, `TestPartialOverlapIdenticalMergesOnlyNewBytes`, `TestContentConflictQuarantinesWholeMessage`, `TestConflictAfterConflictStaysQuarantined`, `TestConflictingTotalQuarantines`, `TestDuplicateTotalIsIgnored` |
| Same ID across generations interleaved | `TestSameIDDifferentGenerationsAreIndependent`, `TestSameIDGenerationsCannotCrossContaminate`, `TestInterleavedGenerationsSameIDDeliverInIsolation` |
| Confirmations | `TestConfirmationsOutOfOrderAreLedgered`, `TestOverlappingConfirmationIsIdempotent`, `TestConfirmationIsIdempotentBySeq`, `TestConfirmationOutOfRangeRejected`, `TestConfirmationCappedWhenTotalUnknown`, `TestInvalidConfirmationRejected` |
| Quota / eviction | `TestEvictionUnderByteQuotaThenStaleConfirmCannotRestore`, `TestEvictionResetsPartialProgress`, `TestEvictionByCount`, `TestDeliveredEntriesAreNeverEvicted`, `TestOversizedFragmentRejectedWithoutEvicting` |
| Limits / protocol edges | `TestNegativeLimitsMeanUnlimited`, `TestSmallHistoryDoesNotBreakDelivery`, `TestUnknownEventKindIgnored` |
| Accounting regressions | `TestSingleFragmentFastPathDoesNotLeaveNegativeBuffer`, `TestQuarantineOfFastPathFragmentDoesNotCorruptAccounting` |
| Acks, concurrency, randomized invariants | `TestAckSequenceMonotonic`, `TestConcurrentUseIsRaceFree`, `TestRandomizedQuotaInvariants` |

46 top-level tests. `go test -cover` reports 95.8% statement coverage; the
remaining uncovered lines are defensive branches (nil-victim guards, empty
`cloneBytes`, the `coalesce` reallocation path) that normal event sequences do
not reach.

`TestRandomizedQuotaInvariants` runs 4000 deterministic pseudo-random events
over 18 keys in 3 generations against a 10-byte quota and a 4-message cap, over
11 seeds, asserting after every event that buffered bytes are never negative or
above quota, in-flight never exceeds its cap, and no key is delivered twice.

### What the tests actually assert, and their limits

- Tests assert on `Outcome.Kind`, `Outcome.Reason`, delivered bytes,
  `Inspect` state and `Stats` gauges — not internal fields.
- The unit tests use fixed event sequences with hand-computed expectations.
  The randomized test checks invariants (no negative/over-cap accounting, no
  double delivery), not a full independent oracle for every byte.
- No real transport, authentication primitive, or wire format is exercised:
  authentication is assumed to have happened before an `Event` is handed to
  `Handle`.
