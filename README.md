# Bounded multi-channel frame reassembly

A small Go library that reassembles frames arriving as arbitrary byte
fragments over several logical channels, under a fixed payload-byte budget.

## Public API

```go
package reassembly

func New(capacity int) (*Receiver, error) // ErrInvalidCapacity for capacity <= 0
func (r *Receiver) Push(f Fragment) Result
func (r *Receiver) Capacity() int
func (r *Receiver) Usage() int
func (r *Receiver) IncompleteFrames() int
func (r *Receiver) ChannelUsage(channel uint32) int
```

### `Fragment`

| Field     | Meaning |
|-----------|---------|
| `Channel` | logical channel number |
| `Frame`   | frame number within the channel |
| `Offset`  | byte position of `Data[0]` inside the frame |
| `Data`    | fragment payload; may be empty |
| `Final`   | this fragment contains the frame's last byte, so the total length is `Offset + len(Data)`. A `Final` fragment with empty `Data` declares the total `Offset` without carrying bytes. |
| `Restart` | explicit new-generation marker; needed to make a reclaimed (or completed) frame usable again |

### `Result`

`Push` returns everything caused by that fragment:

- `Completed []CompletedFrame` — finished frames (`Channel`, `Frame`, `Total`,
  `Data`); `Data` is a fresh buffer owned by the caller.
- `Reclaimed []ReclaimEvent` — incomplete frames evicted under memory pressure
  (`Channel`, `Frame`, `BytesFreed`).
- `Discarded []DiscardEvent` — frames dropped whole (`Channel`, `Frame`,
  `BytesFreed`, `Reason`).
- `Ignored int` — fragments that carried nothing (no bytes, not `Final`, not
  `Restart`) or that targeted a closed frame without `Restart`.

`DiscardReason` values:

| Reason | Cause |
|--------|-------|
| `contradictory-overlap` | fragment bytes disagree with already-stored bytes |
| `out-of-bounds` | fragment lies outside a total already established, or `Offset+len` overflows `uint64` |
| `total-conflict` | a second `Final` declares a different total |
| `earlier-fragment-outside-total` | once a total is known, a previously stored fragment extends past it |
| `total-exceeds-capacity` | a declared total can never fit the byte budget |
| `cannot-fit-in-capacity` | the fragment cannot fit even after reclaiming every other incomplete frame |
| `restarted` | an active partial frame was deliberately abandoned by a `Restart` fragment |

## Semantics

- **Bounded storage.** `capacity` is a payload-byte budget covering all
  incomplete frames. Bytes are stored per frame as sorted, non-overlapping
  spans, so overlapping bytes (including re-sent duplicates) occupy storage
  once. Duplicate fragments are free and never extend a frame's lifetime.
- **Reassembly.** Fragments may arrive in any order and interleave freely
  across channels and frames. A frame completes when its total is known and
  every byte in `[0, total)` is present; the bytes are then copied into the
  `CompletedFrame` and the frame's storage is released.
- **Contradiction isolation.** A contradicting fragment discards only its own
  frame. Other frames on the same channel are untouched.
- **Totals.** The total may be unknown until a `Final` fragment arrives. When it
  arrives, stored fragments are checked against it; any fragment that would
  extend past the new total invalidates the frame. Later fragments must also
  stay inside it.
- **Eviction.** When new bytes do not fit, the receiver first picks the
  channel holding the most distinct bytes (smallest channel number breaks a
  channel-usage tie), then within that channel the frame that has gone longest
  without adding new bytes (frame number breaks a staleness tie). The frame
  currently being extended is never chosen as its own victim. It repeats until
  the bytes fit or no victim remains, in which case the incoming frame is
  discarded with `cannot-fit-in-capacity` without evicting anything for it.
- **Reclaim lock-out.** A frame that was reclaimed (or already completed) is
  closed. Fragments for it are ignored until a `Restart` fragment arrives;
  only then may it occupy space again. `Restart` on an active frame also
  starts a fresh generation and reports the abandoned bytes as `restarted`.

## Running

Requires Go 1.20.2 (module `example.com/boundedreassembly`).

```sh
go test ./...
go test -race ./...
```

## Verification scope

The tests in `reassembly_test.go` use locally generated synthetic data only.
They cover:

- capacity validation (`New` rejects non-positive budget) and exact-budget fits;
- out-of-order completion and interleaved channels;
- overlapping bytes stored once, with a duplicate-flood test proving storage
  stays pinned;
- contradictory overlaps discarding exactly one frame while neighbours
  survive;
- total established late validating earlier fragments (both compatible and
  out-of-bounds cases), fragments outside a known total, conflicting totals,
  and totals larger than the budget;
- reclaim ordering by channel usage, staleness and frame-number tie-break,
  including repeated eviction until a fragment fits and the fallback when the
  most occupied channel holds only the frame being extended;
- a 500-iteration duplicate flood that pins no extra bytes and evicts nobody;
- reclaimed frames ignored until `Restart`, then reassembled;
- no-op fragments ignored while empty `Final` declares a total;
- `Offset+len` overflow;
- oversized single frames refusing to evict smaller neighbours;
- randomized documents (20 seeds, duplicate-heavy, shuffled, interleaved) with
  byte-exact reassembly and bounded usage;
- randomized contradictions; and
- concurrent `Push` from many goroutines (also run under `-race`).

Not covered: network transport, authentication, persistence, and real-world
traffic captures. No external services, credentials or network access are
used.
