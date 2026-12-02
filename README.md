# tape — replayable positioning layer for a tape archive backend

Go 1.20.2 implementation of a virtual tape whose items are variable-length
data records or file marks. The head always rests between two items; positions
are replayable through opaque tickets, and overwriting from the middle
invalidates the old tail while keeping earlier tickets usable.

## Run

```sh
go test ./...          # run the full suite
go test -v ./...       # verbose
```

Module: `example.com/tape`, Go 1.20 (`go.mod` at the repository root).

## Public API

### Writing

```go
w := tape.NewWriter()
w.AppendRecord(payload []byte) int64   // append a data record; returns head offset after it
w.AppendMark() int64                   // append a file mark
t := w.Commit()                        // seal into an immutable Tape
```

`AppendRecord(nil)` is a valid zero-length record and is **not** a file mark:
reading it reports a non-EOF result of length 0.

### Tape facts

```go
t.Size() int64        // physical extent
t.ItemCount() int        // records + marks
t.MarkCount() int        // file marks
```

The zero `Tape` is a valid empty tape.

### Reading

```go
r := t.Reader()          // head at the beginning
r, err := t.ReaderAt(pos int64, dir Direction)

res, err := r.Read(buf []byte)
res, err := r.ReadBackward(buf []byte)
```

`ReadResult` fields:

| field | meaning |
|---|---|
| `Data []byte` | prefix of the payload that fit in `buf`; nil for a mark |
| `Length int64` | **full** payload length, even when `buf` was too small |
| `EOF bool` | the item consumed was a file mark |

Semantics, exactly as required:

- At a **data record** `Read` returns as much of the payload as fits, the full
  length, and **moves the head past the whole record** — a short buffer never
  leaves the head inside a record, and the next read sees the next item.
- At a **file mark** `Read` consumes the mark, advances past it and reports
  `EOF == true` with `err == io.EOF`. A second read then enters the next
  file. **Consecutive marks therefore yield consecutive EOFs**: two adjacent
  marks are an empty file between them, three are two empty files.
- Reading at end of data returns `ErrEOD`; `ReadBackward` at the begin of
  data returns `ErrBOD`. `ReadBackward` is the mirror image (whole item to the
  left, same short-buffer rule).

### Positioning

```go
r.NextFileMark() error    // forward, head ends just *after* the next mark
r.PrevFileMark() error    // backward, head ends just *before* the previous mark
r.SeekMark(n int64, dir Direction) error
r.Seek(pos int64, dir Direction) error
r.SeekForward(pos int64) error   // == Seek(pos, SeekForward)
r.SeekBackward(pos int64) error  // == Seek(pos, SeekBackward)
r.Position() int64
r.Thread() int
```

Crossing file marks is direction-sensitive: **`SeekForward` stops after the
target mark, `SeekBackward` stops before it**, and a `SeekMark(n, …)` lands
n-th from the head. At a boundary where no mark ends, both directions
coincide.

Because file marks are zero-length, several marks can share one physical
offset. A head is therefore the pair *(item boundary index, physical offset)*:
`Position()` alone cannot distinguish "before the first of two adjacent
marks" from "after the second one". `Thread()` exposes the item index for
callers that need it; `Seek`/`ReaderAt` take a `Direction` to pick the right
thread. This is exactly what lets a rewind from two adjacent empty files fold
back and read the long record **before** them rather than one of the marks.

`ErrBadPosition` is returned for offsets that are not an item boundary (or out
of `[0, Size()]`); `ErrBadMarkCount` for n <= 0; `ErrBadDirection` for an
unknown `Direction`.

### Position tickets

```go
tk := r.Ticket()            // opaque ticket for the current head
tk.Valid() bool
r2, err := t.Locate(tk)     // reader at the ticket's position
err := r.SeekTicket(tk)     // move this reader to the ticket's position
```

A ticket records the item boundary *and the identity of the item ending at
it* — its kind, a process-wide unique serial, length and payload checksum.
`Locate`/`SeekTicket` return `ErrInvalidTicket` when that identity no longer
matches live tape contents.

### Overwrite from the middle

```go
ow, err := t.Overwrite(at int64)   // drop everything at/after at
ow.AppendRecord(...); ow.AppendMark()
fresh := ow.Commit()
```

- The write point may be an item boundary or inside a data record; a record
  straddling `at` is truncated to the bytes before it. File marks are never
  split.
- **Retained prefix items keep their identity**, so tickets positioned before
  the write point still resolve on `fresh`.
- **Every appended item gets a fresh global serial**, so a ticket naming an old
  tail item is rejected on `fresh` **even if the new tail happens to place an
  item at exactly the same offsets and with the same payload bytes**.

## Verification scope

Tests run entirely on locally synthesized data; no network, no external
inputs, no dependencies beyond the standard library.

`tape_test.go` covers:

- short-buffer reads: prefix + full `Length` + skip past the record, forward
  and backward, for every buffer size 0..60 (`TestReadBufferNeverPartial`);
- file-mark semantics: mark consumed with `EOF`/`io.EOF`, consecutive marks as
  empty files, empty data record distinct from a mark;
- direction-sensitive cross-mark seeking (`SeekForward` after / `SeekBackward`
  before), ordinal `SeekMark`, boundary validation, empty/zero-value tapes;
- tickets: replay, mark-position tickets, rejection of the zero ticket;
- overwrite: old-tail tickets rejected at reused offsets, prefix tickets
  retained, record truncation, overwrite at end appends, overwrite at a mark
  boundary;
- the headline scenario `TestRewindAcrossTwoAdjacentEmptyFilesReadsLongRecord`:
  a 4096-byte record, then three adjacent marks (two empty files), then a
  short record; a forward walk with an 11-byte buffer, then folding back
  backward over the marks and reading the long record's prefix, both via
  `SeekBackward` and via repeated `PrevFileMark`.

`tape_random_test.go` adds property checks over 200 random item sequences
(including zero-length records and dense marks) for read/seek against a linear
model, and over 150 random overwrite trials that assert, in both directions,
that retained tickets resolve and stale tickets fail with `ErrInvalidTicket`
(the test fails if either branch is never exercised).

All tests pass with `go test ./...` on Go 1.20.2.
