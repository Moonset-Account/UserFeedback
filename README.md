# wsteal — deterministic work-stealing deque model

`wsteal` is a single-package Go model of a work-stealing double-ended queue
built for *runtime-style testing*: nothing executes concurrently, and every
operation is explicit. A steal is split into three separately callable
phases, so a test can replay an exact interleaving — read the cursors, read a
slot, then commit later, after any number of owner pushes/pops and growths
have happened in between.

- Module: `wsteal` (std lib only, no dependencies)
- Go version: 1.20.2 (`go 1.20` in `go.mod`)

## The model

Two ends with different owners:

| end | cursor | who | operation |
|-----|--------|-----|-----------|
| bottom | `hi` | single owner | `Push` (LIFO), `Pop` (newest) |
| top | `lo` | many thieves | steal the oldest task |

Positions are logical and monotonic; slot access is `pos & (capacity-1)`
(power-of-two capacity), so the ring wraps without renumbering.

### Three-phase steal

1. **`BeginSteal`** (cursor read) — snapshots `lo` and `hi`, computes the
   target logical position/slot, and takes a **lease** on the current
   backing-array *generation*.
2. **`Ticket.ReadSlot`** (slot read) — reads the slot the ticket captured and
   returns a `Candidate` snapshot. The value observed may already be stale: the
   task can be claimed by someone else, the slot can be emptied, or the same
   slot can be reused after wrap.
3. **`Ticket.Commit`** (commit) — revalidates against current state, claims
   the task at most once, and releases the lease. On conflict the ticket is
   finished and the caller starts a new steal to retry.

`Ticket.Abort` is the fourth way to end a ticket: drop it without claiming.

### Exactly-one-winner for the last task

The owner `Pop` and a thief `Commit` race for the last element; only one can
succeed:

- thief commits first → `Pop` reports empty;
- owner pops first → the thief's commit returns `OutcomeConflict` (the slot
  no longer holds that task, or `lo` moved), and the thief retries with a
  fresh ticket.

The model never hands the same task out twice: task objects carry a `claimed`
flag, and Commit checks both the task identity (pointer) and the logical
position (so a recycled slot after wraparound is a conflict, not a steal).

### Growth, generations, and lease-gated release

`Push` into a full deque doubles the capacity, **copies the surviving tasks**
into a fresh array (all surviving tasks fit; new capacity is double), and
retires the old
generation. A retired generation is *frozen* immediately but its storage is
**released only when the last ticket that started against it has left**
(commit or abort) — an in-flight steal may still be reading the old array.
Until then `Gen(old).Slots` still shows the old contents; afterwards it is
`nil` and the generation is no longer live.

A ticket that read on an old generation can still succeed if the very same
task object survived the copy and is the oldest task in the current
generation; otherwise it conflicts.

### Event log

Every operation increments `Step` and appends an `Event`; growth emits both a
`grow` and the `push` that triggered it on the same step. Two identical
scenarios produce identical histories, which is what tests assert on.

## Public API

```go
package wsteal

func New(opts ...Option) *Deque
func WithCapacity(n int) Option          // min 2, rounded up to a power of two

type Task struct{ ID int; Value string }
func (Task) String() string
func (Task) Claimed() bool               // was this stored object already handed out

type Deque
func (*Deque) Push(Task)                 // owner end (bottom), grows on overflow
func (*Deque) Pop() (Task, bool)         // owner end, newest first
func (*Deque) BeginSteal() Ticket        // phase 1
func (*Deque) Len() int
func (*Deque) Capacity() int
func (*Deque) GenerationNo() int
func (*Deque) Step() int
func (*Deque) Stats() Stats
func (*Deque) History() []Event
func (*Deque) ResetHistory()
func (*Deque) Gen(no int) (GenInfo, bool)
func (*Deque) LiveGenerations() []int
func (*Deque) ReleasedGenerations() []int

type Ticket
func (Ticket) ReadSlot() (Candidate, bool)   // phase 2
func (Ticket) Commit() (Task, Outcome)       // phase 3
func (Ticket) Abort()
func (Ticket) GenNo() int
func (Ticket) LoRead() int
func (Ticket) HiRead() int
func (Ticket) Pos() int
func (Ticket) Slot() int
func (Ticket) Read() bool
func (Ticket) Finished() bool

type Candidate
func (Candidate) HasTask() bool
func (Candidate) TaskID() int             // -1 if empty
func (Candidate) Task() (Task, bool)
func (Candidate) String() string          // fields Gen, Pos, Slot

type Outcome int                          // String()-able
    OutcomeStolen    // task returned
    OutcomeEmpty     // deque was empty at cursor read
    OutcomeConflict  // lost the race or slot recycled; ticket finished, retry
    OutcomeRetired   // Commit on an already finished ticket
    OutcomeNotReady  // Commit before ReadSlot; ticket still open

type EventKind int                        // push, pop, grow, steal-begin,
                                          // steal-read, steal-commit,
                                          // steal-abort, release
type Event struct{ Step, Kind, Gen, PrevGen, Pos, Slot, TaskID, Outcome }
func (Event) String() string

type SlotInfo struct{ Index, Pos, TaskID int; Claimed bool }
type GenInfo struct{ No, Capacity, Lo, Hi, Size, Leases int; Frozen, Released bool; Slots []SlotInfo }
type Stats struct{ Pushes, Pops, EmptyPops, StealBegins, StealReads, Steals,
                   EmptySteals, Conflicts, Aborts, Growths,
                   GenerationsReleased, PeakLeases, PeakLiveGenerations int }
```

### Semantics worth pinning

- `OutcomeNotReady` does **not** finish the ticket or advance its state; a
  later `ReadSlot`/`Commit` still works and no step is consumed.
- Rejected calls (read on a finished/empty/already-read ticket, second
  `Abort`, repeated `Commit`) are no-ops that consume no step.
- Once `Commit` or `Abort` finishes a ticket, `releaseLease` decrements the
  generation's lease; if it was a retired generation and this was the last
  lease, storage is released at that step.
- `Push` copies survivors into positions `0..n-1` of the new generation, resetting
  `lo` to 0 and `hi` to `n`; stealing stays FIFO across the copy.
- `Gen(no).Slots` is a snapshot, `nil` once released; `Pos`/`TaskID` are `-1`
  for empty slots.

## Run

```sh
go test ./...            # 24 test functions + one verified Example
go test -race ./...      # same, under the race detector (no goroutines used)
go vet ./...             # static check
gofmt -l .               # formatting
```

No network, no dependencies, no external services.

## Verification scope (what the tests actually assert)

Tests were run locally; last full run passed (`go test ./...` → `ok wsteal`,
`go test -race ./...` → `ok`). They use only synthetic in-memory tasks.

- **Normal paths**: owner LIFO pop, thief FIFO steal, empty deque behavior,
  capacity normalization (min 2 / round-up), growth copies survivors in order,
  round-trip after growth.
- **Last-element races (interleaved)**: thief-wins-then-owner-empty,
  owner-wins-then-thief-conflict-and-retry, owner pops newest while a thief
  still claims the oldest, and a stale read rejected once the slot was reused.
  Plus a contention test with five thieves reading the same front task where
  exactly one commit wins.
- **Growth + pause interleavings**: a ticket paused across growth keeps the
  old generation alive and its `Slots` readable; release is stamped on the
  step that drains the last lease; multiple growths release unleased
  generations immediately and lease-pinned ones only after their last ticket;
  aborted tickets free the generation without claiming; a ticket that lost
  its task and then saw a growth conflicts against the new array.
- **Slot wraparound / same-slot reuse**: a stale ticket rejected when its slot
  now holds a different task at the same position, and when the ring wrapped
  and the slot reappeared at a different logical position; steal order remains
  FIFO across several full turns of the ring.
- **Explicit-stepping semantics**: `OutcomeNotReady` leaves the ticket open;
  retired/aborted commits and reads are no-ops that don't advance the step;
  ticket getters report the captured geometry.
- **Determinism**: the same scripted interleaving yields byte-identical
  histories; `Example` prints and `go test` verifies the exact event trace of
  a grow-while-paused replay.
- **Conservation fuzz**: 60 deterministic seeds × 400 random steps mixing
  pushes, pops, paused/fresh/aborted steals, retries, and growths assert
  every issued task is returned exactly once, `Len` stays within capacity,
  released generations hold no leases, older live generations are frozen and
  lease-pinned, and the sum of leases equals the number of in-flight tickets.
