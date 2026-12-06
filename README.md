# mailbox — deterministic selective receive with a pausable scan cursor

A small, dependency-free (standard library only) Go 1.20 package implementing a
FIFO message queue whose receives are *selective*: a receive examines messages in
enqueue order and takes the first one that matches any of its patterns, leaving
every non-matching message exactly where it is. One message may match several
patterns; the earliest-declared matching pattern is the reported reason.

The mailbox also exposes a **pausable scan cursor**. Instead of waiting for a
whole receive to finish, a caller can advance a scan by at most N examinations
per call and inspect, after every step, exactly why the step stopped and a
complete snapshot of the remaining mailbox. Pattern changes, appends, and
cancellation during an in-progress scan all have defined semantics.

Registered **waiters** are served in registration order by an explicit delivery
pass, so that a later waiter never observes a message an earlier waiter already
removed during the same pass.

## Public API

### Types

```go
type Message struct {
    Seq  uint64  // mailbox-wide enqueue number, starts at 1, never reused
    Body string
}
func (m Message) String() string        // "#3 \"hello\""

type Pattern struct {
    Name  string
    Match func(Message) bool            // must be pure; nil never matches
}
func Exact(name, body string) Pattern
func Prefix(name, prefix string) Pattern
func Contains(name, substr string) Pattern
func Predicate(name string, match func(Message) bool) Pattern
```

### Mailbox

```go
func New() *Mailbox

func (m *Mailbox) Append(body string) Message
func (m *Mailbox) AppendAll(bodies ...string) []Message

func (m *Mailbox) Snapshot() []Message   // defensive copy, enqueue order
func (m *Mailbox) Len() int

// One-shot blocking-style receive. Returns the taken message, the name of the
// earliest-declared matching pattern, and ok=false if nothing matched.
func (m *Mailbox) Receive(patterns ...Pattern) (Message, string, bool)

// Start a pausable receive attempt. Patterns are copied; declaration order is
// priority order for a message that matches several.
func (m *Mailbox) BeginScan(patterns ...Pattern) *Scan

// Waiter registration and delivery.
func (m *Mailbox) NewWaiter(patterns ...Pattern) *Waiter
func (m *Mailbox) Waiters() []*Waiter        // still-pending, registration order
func (m *Mailbox) Deliver() []Delivery
func (m *Mailbox) AppendAndDeliver(body string) (Message, []Delivery)
```

### Scan (pausable cursor)

```go
type ScanStatus int                       // ScanActive, ScanTaken, ScanCanceled
type StepReason string                    // StepMatched, StepBudgetExhausted,
                                          // StepQueueExhausted, StepClosed

type StepInfo struct {
    Reason        StepReason
    Examined      int      // examined by this step
    TotalExamined int      // examined by this scan so far
    Cursor        uint64   // sequence number the next examination starts at
    Taken         bool
    Message       Message
    Pattern       string   // earliest-declared matching pattern
    Remaining     []Message // full snapshot right after the step
}

func (s *Scan) Status() ScanStatus
func (s *Scan) Cursor() uint64
func (s *Scan) Examined() int
func (s *Scan) Patterns() []Pattern
func (s *Scan) Step(maxMessages int) (StepInfo, error)   // negative = unlimited
func (s *Scan) SetPatterns(patterns ...Pattern) error
func (s *Scan) Cancel() error
```

### Waiter and Delivery

```go
type WaiterStatus int                     // WaiterPending, WaiterTaken, WaiterCanceled

func (w *Waiter) ID() uint64              // registration number, starts at 1
func (w *Waiter) Status() WaiterStatus
func (w *Waiter) Patterns() []Pattern
func (w *Waiter) SetPatterns(patterns ...Pattern) error
func (w *Waiter) Cancel() error
func (w *Waiter) Result() (Message, string, bool)

type Delivery struct {
    Waiter         *Waiter
    WaiterID       uint64
    Message        Message
    Pattern        string
    Reason         StepReason             // always StepMatched
    Examined       int
    RemainingAfter []Message              // snapshot immediately after removal
}
func (d Delivery) String() string
```

### Errors

- `ErrScanClosed` — a scan already took its message; it can no longer be
  stepped, reconfigured, or canceled.
- `ErrScanCanceled` — a scan was canceled; it can no longer be stepped or
  reconfigured (a second cancel also returns this).
- `ErrWaiterClosed` — a waiter was already served or canceled.

## Semantics

### Order and selection

- Messages are examined in enqueue order; the first message matching **any**
  pattern is taken. Declaration order of patterns decides only *which pattern is
  reported* for a message that matches several.
- Non-matching messages are never moved or removed. Their `Seq` values keep
  their original order after removals.
- `Seq` is a lifetime counter: a removed message leaves a gap that is never
  reused, so no new message can appear "behind" a cursor.

### The scan cursor

- `Step(n)` examines at most `n` messages (`0` examines nothing, a negative
  number means unlimited). The cursor is a sequence-number watermark: after
  examining a message the cursor advances past it, so a normal continuation does
  not re-examine messages it already skipped.
- Pausing never removes anything. Removal happens only on the step that reports
  `StepMatched`.
- `StepBudgetExhausted`: exactly `n` messages were examined and at least one
  message remains at or after the cursor. The scan stays active.
- `StepQueueExhausted`: the scan reached the tail of the queue without a match.
  The scan stays active; a message appended later is examined by a later step
  (the cursor is already past the old tail, so the new message is simply newer).
  When a step used its whole budget *and* consumed the last message, the reason
  is `StepQueueExhausted`, not `StepBudgetExhausted`: there is nothing left to
  continue over.
- Appending during a scan never inserts a message before the cursor and never
  disturbs already-skipped messages; new messages land at the tail.
- `SetPatterns` rewinds the cursor to the oldest message currently stored and
  installs the new pattern list. Messages previously skipped therefore become
  eligible again under the new patterns. This applies to a paused scan; on an
  already-taken scan it returns `ErrScanClosed` and on a canceled scan
  `ErrScanCanceled`, leaving the mailbox untouched.
- `Cancel` abandons the scan without removing anything; whatever the scan
  already removed stays removed. Stepping a canceled scan returns
  `ErrScanCanceled` with `Reason == StepClosed` and `Examined == 0`.

### Waiters and delivery

- A delivery pass visits pending waiters strictly by registration order, not by
  which waiter became satisfiable first. Each waiter scans the mailbox from its
  head using its own patterns and takes the first match.
- Removals take effect immediately within the pass, so a later waiter sees only
  what earlier waiters left behind. A message taken by an earlier waiter is
  never visible to a later one. `Delivery.RemainingAfter` is the mailbox right
  after that waiter's removal.
- A waiter that cannot match anything stays pending and keeps its registration
  position for later passes; waiters that were served or canceled drop out.
- `Deliver()` only serves; it never appends. `AppendAndDeliver` appends and then
  serves under one lock acquisition, so an append-triggered wakeup cannot be
  lost between the two steps.
- `SetPatterns`/`Cancel` on a waiter return `ErrWaiterClosed` once it has been
  served or canceled. A pending waiter always rescans from the head, so pattern
  changes make previously skipped messages eligible.

### Concurrency

Each public operation takes the mailbox's internal mutex, so appends, scans,
waiter mutations, and delivery passes are serialized and individually atomic.
Pattern predicates run while that mutex is held: they must be pure and must not
call back into the mailbox or they will deadlock.

## Running the tests

```sh
go test ./...          # all unit and interleaving tests
go test -race ./...    # same tests under the race detector
```

Module: `module mailbox`, `go 1.20`. Standard library only; no dependencies, no
network access. All tests use locally synthesized messages and patterns.

## What the tests verify

`mailbox_test.go`
- `Seq` assignment stays strictly increasing; `AppendAll` order.
- `Snapshot` is a defensive copy that cannot mutate the mailbox.
- Receive chooses by enqueue order, not pattern order.
- Earliest-declared pattern wins when one message matches several.
- Non-matching messages stay in place (bodies and sequence gaps).
- A receive with no match, an empty pattern list, or a nil predicate changes
  nothing.
- `Len` and `Snapshot` after removals.

`scan_test.go`
- A scan is lazy until the first `Step`; a zero budget examines nothing.
- Budget pauses preserve every message and report the exact cursor/total.
- Queue exhaustion, then a later append, is picked up by a later step.
- Appending while paused adds at the tail without re-examination or reordering.
- A skipped earlier message is not re-examined by a normal continuation.
- The first match in enqueue order is taken with the correct pattern.
- Stepping after a match returns `ErrScanClosed`; cancel leaves the mailbox
  intact and returns `ErrScanCanceled` afterwards.
- `SetPatterns` rewinds so a previously skipped message becomes takeable, uses
  the new priority order, and behaves correctly on an empty mailbox.
- Sequence numbers of removed messages are skipped without being counted as
  examinations.

`waiter_test.go`
- Registration order, not satisfiability order, drives one delivery pass.
- A later waiter never sees a message taken by an earlier waiter.
- Unserved waiters stay pending and keep their position.
- Pattern priority and enqueue order for a waiter.
- `SetPatterns` on a pending waiter makes a previously skipped message takeable.
- Canceling a pending waiter removes it and makes its messages available to
  others; operations on served/canceled waiters return `ErrWaiterClosed`.
- `AppendAndDeliver` has no lost wakeup; `Deliver` with no waiters changes
  nothing; each `Delivery` records the mailbox right after its removal.

`interleave_test.go`
- Two scans sharing a mailbox observe each other's removals: a paused scan's
  watermark skips a message removed by another receiver, whether the removal is
  behind or ahead of the cursor.
- A step-by-step walk asserts reason, examined counts, cursor, and remaining
  mailbox at every pause.
- Canceling a waiter between an append and the delivery pass leaves the message
  for others.
- A pattern change after another receive removed an intervening message makes a
  previously skipped message takeable again.
- A concurrent append/scan smoke test checks total taken+remaining equals all
  appends and that the surviving sequence stays strictly ordered; this test is
  also run under `-race`.

`accessor_test.go`
- Accessors and diagnostic formatting: `Message.String`, `Scan.Patterns`,
  `Scan.Status`/`Examined`, `Waiter.Patterns`, `Delivery.String`, `Reason`.
- `AppendAll()` with no bodies, `Contains("")` matching everything, and a scan
  rewinding on an already-empty mailbox.

`blackbox_test.go` (external `mailbox_test` package)
- Uses only the exported API: selective receive by enqueue order, a bounded
  step-by-step scan whose reasons and snapshots are checked, waiter ordering
  across two delivery passes, and monotonic sequence numbers across removals.

## Measured results

Run locally against Go 1.20.2 in this workspace:

```
$ go test ./...            ok   mailbox
$ go test -race ./...      ok   mailbox
$ go test -race -cover ./...   coverage: 99.5% of statements
```

`go test -count=5 -race -shuffle=on ./...` also passed. All checks are
local and offline; there is no network access and no external service involved.
`gofmt -l .` reports no files.

`go vet ./...` was not executed in this session: the environment requires an
interactive permission grant for that command and it was not approved, so no vet
result is claimed here.
