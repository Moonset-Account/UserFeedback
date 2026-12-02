# semset — bounded counting-semaphore set (Go 1.20.2)

A small, dependency-free Go package implementing a guarded set of bounded
counting semaphores that can be acquired and released in one all-or-nothing
multi-resource request.

## Model in one paragraph

`Service` owns named counters; each counter has a capacity and a current
value in `[0, capacity]` (the value is the number of units currently
committed/held). A `Request` is an ordered list of operations evaluated on a
temporary snapshot, in order. If every step can complete, the whole request
commits atomically and no client ever observes a partial state. Otherwise the
request fails immediately (`Request.Wait == false`) or is appended to a FIFO
waiter queue (`Wait == true`). After any value change the queue is scanned in
arrival order; the first satisfiable request commits and the scan restarts
from the head, so one change may admit several waiters one after another.
Zero conditions participate in the same scan. Revoke-marked deltas are
attributed to the session; when the session disconnects, the net delta is
refunded exactly once and clamped to `[0, capacity]`.

## Public API

```go
cfg := semset.Config{
    Capacity: map[string]int64{"cpu": 4, "gpu": 2},
    Initial:  map[string]int64{"cpu": 1}, // optional
}
svc, err := semset.New(cfg)

sess, err := svc.OpenSession("worker")     // identity + ledger
err = svc.Submit(sess, semset.Request{...}) // blocking commit or immediate error
err = svc.SubmitContext(ctx, sess, req)     // same, cancellable while queued
err = svc.CloseSession(sess)                // disconnect + refund

v, err := svc.Value("cpu")   // current committed value
snap := svc.Snapshot()       // copy of all values
n := svc.Pending()           // queued request count
err = svc.Close()            // fail queued requests, reject new work
sess.ID(), sess.Name(), sess.Ledger() // ledger is a copy of net deltas
```

Operations (builders are conveniences over the `Op` struct):

| Builder | Op form | Meaning |
|---|---|---|
| `Add(name, n)` | `Delta: +n, Revoke: true` | add `n` units; ledger +n |
| `Sub(name, n)` | `Delta: -n, Revoke: true` | subtract `n` units; ledger -n |
| `AddPlain(name, n)` | `Delta: +n` | add without ledger entry |
| `SubPlain(name, n)` | `Delta: -n` | subtract without ledger entry |
| `Zero(name)` | `Zero: true` | require value == 0 at this step |

`Op{Counter, Delta, Zero, Revoke}` can also be built directly. A single
request may repeat a counter any number of times; each step sees the effect
of earlier steps of the same request.

### Semantics and rules

- **Bounds.** Every step must leave the counter in `[0, capacity]`; a step
  that would cross either bound makes the request unable to complete
  (`ErrInsufficient`). Arithmetic is checked; overflow yields `ErrOverflow`.
- **Atomicity.** Values and ledger entries are installed together under one
  lock. Observers using `Value`/`Snapshot` see only pre- or post-commit
  values.
- **Failure modes.** `Wait == false` returns the error and changes nothing.
  `Wait == true` queues the cloned request; it later commits, or returns
  `ErrSessionClosed` / `ErrClosed` / `context.Canceled`.
- **FIFO scanning.** On every value change the queue is walked from the
  head; satisfiable requests commit in arrival order and the walk restarts.
  An unsatisfiable head does not block a satisfiable request behind it.
- **Zero conditions.** Evaluated at their position in the request and may be
  satisfied transiently by earlier steps of the same request.
- **Session ledger.** Only `Revoke` deltas are recorded, net per counter.
  Net-zero entries are dropped.
- **Disconnect refund.** `CloseSession` withdraws the session's queued
  requests and applies `value - net` clamped to `[0, capacity]` for every
  ledger counter, then rescans the queue. It is idempotent and never undoes
  already committed requests.
- **Errors** all support `errors.Is`: `ErrUnknownCounter`, `ErrBadOperation`,
  `ErrInvalidConfig`, `ErrOverflow`, `ErrInsufficient`, `ErrNotZero`,
  `ErrClosed`, `ErrUnknownSession`, `ErrSessionClosed`.

## Run

```sh
go test ./...
go test -race ./...
go vet ./...
```

The module requires Go 1.20.2 and has no external dependencies.

## Verification scope

All tests use local synthetic data only; nothing touches the network, files
outside the module, or credentials.

Covered by `service_test.go`:

- config validation (nil/negative capacity, unknown or out-of-range initial
  values, unknown counter lookup);
- basic acquire/release with ledger accounting;
- repeated counters in one request with an ordered zero condition satisfied
  mid-request, and net-zero ledger;
- immediate `ErrNotZero`, and rollback of a partially successful group
  (including revoke deltas);
- plain (non-ledgered) operations;
- bound violations at both ends, int64 overflow, and structural operation
  validation (`Wait` and non-`Wait`);
- session lifecycle errors (nil, foreign, closed sessions).

Covered by `wait_test.go`:

- immediate failure vs. queued wait when `Wait` is false;
- queue-then-release FIFO admission, one unit at a time;
- one change admitting two waiters sequentially via rescan;
- arrival order preferring the earlier waiter (take before zero);
- zero waiter woken by a release, and a zero inside a group keeping the
  entire group invisible until it can commit;
- same session queueing then disconnecting (with held units) — withdrawn
  request plus exact net refund;
- disconnect refund waking a waiter; clamping refunds at the upper and lower
  bounds; refund applied once (idempotent `CloseSession`); net-zero ledger
  not touching values;
- cancelled queued request withdrawn and never committing later;
- service `Close` failing waiters and rejecting new work;
- concurrent atomic snapshots (invariant `a == b` never torn) and concurrent
  sessions/waiters all progressing.

Covered by `interleave_test.go`:

- same session queues after already holding units, then disconnects;
- disconnect refunds the net of mixed add/sub rather than replaying requests;
- refund wakes a zero waiter;
- an unsatisfiable head does not starve a later satisfiable waiter;
- one change admits a take waiter and then a zero waiter one after another;
- a queued request is insulated from later mutation of the caller's op
  slice;
- 500 transient 0→1 round trips never expose an intermediate value.

Verified by execution: `go test ./...`, `go test -race ./...` (repeated
`-count=10`), and `gofmt` cleanliness. `go vet` was not executed successfully
in this environment because the tool call required an approval that was not
granted; it is therefore **not** claimed as verified here.
