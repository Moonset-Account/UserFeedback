# secalloc — replayable secret-tenant arena allocator

A small Go 1.20 library that manages one arena of fixed-size pages and hands
variable-length buffers to mutually distrusting tenants ("secret tenants").

Every byte of the arena carries the tag of the tenant that last wrote it.
Virgin memory carries tag `Virgin` (0), which is not a valid tenant.
Freeing or shrinking a buffer **never clears tags**, so a released interval
keeps its byte-by-byte previous-tenant markers (residue):

- A tenant re-allocated over its own residue may read that residue back
  (`Action.Recovered`), and nothing is wiped.
- Before a buffer is handed to a different tenant, every byte of readable
  foreign residue inside it must be wiped. Because zeroing is only allowed on
  whole `Align`-width segments, the allocator wipes the aligned *hull* of that
  residue: `[floor(first/Align)*Align, ceil((last+1)/Align)*Align)`.
- If the hull would touch another live buffer, that placement is rejected.
  The placement search is free to choose any other start offset (see
  `Solve`), and `Plan`/`run` record the chosen start so the schedule is
  replayable.

## Public API

```go
type Config struct {
    ArenaSize      int // total arena bytes; multiple of PageSize
    PageSize       int // page granularity of the arena
    Align          int // width in bytes of a zeroable segment
    MaxSearchNodes int // exact-search bound; 0 selects the default
}

type Tenant int // 0 == Virgin, otherwise a tenant id
type OpKind uint8 // OpAlloc, OpShrink, OpFree, OpZero

type Request struct {
    Kind   OpKind
    Tenant Tenant // OpAlloc
    ID     int    // OpAlloc / OpShrink / OpFree
    Size   int    // OpAlloc / OpShrink
    Start  int    // OpZero
    Length int    // OpZero
}

type Segment struct { Tenant Tenant; Start, Length int }
type BufferView struct { ID int; Tenant Tenant; Start, Size int }

type Action struct {
    Index int
    Request Request
    Success bool
    Reason  string      // failure reason, empty on success

    Start, Size int     // allocation result
    Visible   []Segment // byte-by-byte tags visible BEFORE any wipe
    Recovered []Segment // runs of the tenant's own residue, kept unwiped
    EraseStart, EraseLen int // aligned wipe actually performed (-1 / 0 if none)

    ZeroStart, ZeroLen int // executed background zero range
}

type Run struct {
    Config   Config
    Requests []Request
    Starts   []int
    Actions  []Action
    Owners   []Tenant    // byte-by-byte tag map after the last request
    Live     []BufferView
    Successes int    // honored requests
    ZeroBytes int    // total bytes written to zero (wipes + successful zero requests)
}

func NewPlan(cfg Config, reqs []Request, starts []int) (*Plan, error)
func (p *Plan) Execute() (*Run, error) // replay from an all-virgin arena
func (p *Plan) Starts() []int
func (p *Plan) Requests() []Request

func Solve(cfg Config, reqs []Request) (*Plan, *Run, error)
```

Request semantics (a request that cannot be honored is recorded as a failed
`Action` with a `Reason`; it never becomes a partial write):

| Kind      | Fields                | Rules |
|-----------|----------------------|-------|
| `OpAlloc` | `Tenant`,`ID`,`Size` | positive tenant/size, fits in arena, no overlap with live buffers, ID not already live, aligned hull of foreign residue must not cross a live buffer |
| `OpShrink`| `ID`,`Size`          | buffer must be live, `1 <= Size <= current`; tail keeps its tags |
| `OpFree`  | `ID`                 | buffer must be live; tags are left untouched |
| `OpZero`  | `Start`,`Length`     | `Start` and `Start+Length` multiple of `Align`, inside arena, no overlap with live buffers |

Alignment rule: wipes and background zero requests only ever cover whole
`Align`-width segments. `Config.PageSize` is the arena page granularity;
buffers may span page boundaries and are themselves byte-granular.

`Solve` chooses, for the whole trace, the schedule that lexicographically
first **maximizes honored requests** and then **minimizes `ZeroBytes`**. The
search is exhaustive over start offsets and bounded by
`Config.MaxSearchNodes`; if the bound is hit before the optimum is proven,
`Solve` returns `ErrSearchBudget` rather than a possibly sub-optimal plan.
The same trace and plan always replay to the same `Action`s and `Owners`.

## Running

```
go test ./...            # full suite
go test -race ./...      # plus race detector
go vet ./...             # (requires an approval in this sandbox)
```

## Verification coverage (all locally synthesized)

`secalloc_test.go` drives the package only through the public API and a
`checkRun` helper that **independently re-derives** the tag map and live set
from each action, asserting:

1. **Normal lifecycle**: virgin hand-out (no wipe), same-tenant residue
   recovery (`EraseLen == 0`, `Recovered` non-empty), cross-tenant hand-over
   (wipe performed, no foreign residue survives inside the buffer, padding
   bytes zeroed).
2. **Alignment**: every erase/zero range is `Align`-aligned; the wipe hull
   can be wider than the buffer (e.g. a 2-byte buffer erased as `[0,4)`).
3. **Isolation**: a placement whose aligned hull would cover a live buffer is
   rejected with a reason and does not mutate the arena; `Solve` instead picks
   an alternative start that succeeds at zero cost.
4. **Zero requests**: free aligned ranges succeed; misaligned, live-buffer
   covering, and out-of-arena ranges fail; failed zeroes cost 0 bytes.
5. **Invalid requests**: unknown IDs, double free, grow-shrink, tenant 0, zero
   or oversized buffers, duplicate live IDs, and shape/config validation.
6. **Optimality**: `Solve` is cross-checked against an independent exhaustive
   `bruteForce` replay for a small arena, and targeted tests show success
   count dominates zero bytes and that equal-success plans pick the cheapest
   wipes.
7. **Shrink/recover**: shrinking keeps residue reusable by the same tenant.
8. **Replayability**: repeated `Execute` yields identical actions and owners;
   `Plan.Starts()` matches the replayed `Run.Starts`.
9. **Interleaved synthesis**: 40 random short traces mix allocations of several
   tenants, shrinks, frees and aligned background zeroes; both `Solve` output
   and deliberately tampered start schedules (including negative starts) are
   replayed and checked against all safety invariants above.
10. **Budget**: a tiny `MaxSearchNodes` returns `ErrSearchBudget`
    (`errors.Is`) instead of a silently sub-optimal plan.

Any limitation observed during verification is recorded here; none was found
in the synthesized scenarios above.
