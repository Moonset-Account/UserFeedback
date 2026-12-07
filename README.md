# wirebridge — bidirectional field-number bridge

A small Go 1.20 library that converts an ordered, numbered field list from an
old protocol schema to a new one and back, so a new-version agent can rewrite
a message and hand it back to the old side.

## Wire model

A message is an ordered slice of `Record{Num, Value}`. Numbers may repeat, and
repeated values keep their original position; values are opaque bytes.

## What a schema can say

`Schema` declares only the fields that change:

- `Renumber{From, To}` — move one old field number to one new number, 1:1.
- `Split{From, Into, Sep}` — cut one old composite field into `len(Into)`
  components at `Sep`, emitted consecutively as the listed new numbers.

Every field the schema does not mention is **unknown** and is carried through
byte-for-byte under its original old number.

`Schema.Validate` rejects overlapping rules (`ErrSchemaConflict`): the same old
source claimed twice, the same new number claimed twice, a split with fewer
than two components, an empty separator, or duplicate components.

## Public API

```go
type Num uint16
type Source uint8            // SourceMapped, SourceCarried

type Record struct { Num Num; Value []byte }
type Message struct { Records []Record }

type NewRecord struct { Num Num; Value []byte; Src Source }
type NewMessage struct { Records []NewRecord }

type Renumber struct { From Num; To Num }
type Split struct { From Num; Into []Num; Sep []byte }
type Schema struct { Renumbers []Renumber; Splits []Split }

func (s *Schema) Validate() error
func (s *Schema) OldToNew(msg Message) (NewMessage, error)
func (s *Schema) NewToOld(msg NewMessage) (Message, error)

func (m NewMessage) Flat() ([]Record, error)
func (m NewMessage) Clone() NewMessage
func (m NewMessage) WithValueAt(i int, value []byte) (NewMessage, error)
```

Errors: `ErrSchemaConflict`, `ErrMalformedComposite`, `ErrUnpairedParts`,
`ErrAmbiguousJoin`, `ErrUnknownNewNumber`, `ErrSourceCollision`,
`ErrInvalidSource`. All are wrapped with context and testable via `errors.Is`.

## Semantics worth knowing

- **Order and repeats.** `OldToNew` walks the old message in order. A split
  expands in place into consecutive mapped records; repeat numbers stay in
  order. `NewToOld` pairs split components by *occurrence index* (the n-th
  value of each component belongs to the n-th old composite), not by
  first-come matching, so a rewrite of the second occurrence's middle slot
  lands on the second old field.
- **Anchoring.** A rejoined old field sits at the position of its first
  component; renumbered and carried records keep their relative positions.
- **Targeted rewrites.** `WithValueAt` changes one new record's value while
  keeping its number and source. Because split components are rejoined per
  occurrence, a rewrite of one component flows back only into that component's
  slot of the old composite; sibling components and other records are untouched
  (see `TestRewriteOneSplitComponentChangesOnlyItsSlot`).
- **Unknown fields vs. new numbers.** An unknown old field keeps its old
  number, which can equal a new number produced by a rule (for example a split
  component). The bridge keeps them as distinct `SourceMapped` and
  `SourceCarried` records and never folds a carried record back into a mapped
  source on return (`TestCarriedFieldsAreNotMistakenForMappedOnReturn`).
- **Explicit refusal when flat cannot express both.** `NewMessage.Flat` is the
  untagged view a new peer sees. If a carried field and a mapped field share
  a number, `Flat` returns `ErrSourceCollision` instead of merging them. It
  also rejects unset/invalid `Source` values.
- **Refusals on lossy input.** `OldToNew` rejects a composite whose component
  count does not match `ErrMalformedComposite`. `NewToOld` rejects ragged
  component counts (`ErrUnpairedParts`), a component containing the separator
  (`ErrAmbiguousJoin`), an unclaimed mapped new number
  (`ErrUnknownNewNumber`), and a bad source tag.

## Run

```sh
go test ./...                                   # full suite
go test -run TestDemoThroughBothVersions -v .   # per-field trace
go run ./examples/demo                          # same trace as a program
```

All data is synthetic and in-memory; nothing touches the network, files,
credentials, or external systems.

## Worked example (through both versions and back)

Schema: `7 -> 9` renumber, `5 -> [10,11,12]` split on `/`. The old message
also contains an unknown field `10`, which collides with split component `10`.

```
OLD SCHEMA
  [0] field 1   value "alpha"
  [1] field 5   value "addr/line/city"
  [2] field 10  value "unknown-old-10"
  [3] field 7   value "42"
  [4] field 5   value "box//zone"

NEW SCHEMA   (M = mapped by a rule, C = carried unknown field)
  [0] field 1   value "alpha"          C
  [1] field 10  value "addr"           M
  [2] field 11  value "line"           M
  [3] field 12  value "city"           M
  [4] field 10  value "unknown-old-10" C
  [5] field 9   value "42"             M
  [6] field 10  value "box"            M
  [7] field 11  value ""               M
  [8] field 12  value "zone"           M

NEW FLAT VIEW: rejected
  mapped and carried sources share a field number: number 10 holds both
  mapped and carried values (record 4)

NEW SCHEMA AFTER REWRITE  (new agent set field 11 of the first occurrence
                           to "LINE" and field 9 to "43")
  [0] field 1   value "alpha"          C
  [1] field 10  value "addr"           M
  [2] field 11  value "LINE"           M      <- rewritten
  [3] field 12  value "city"           M
  [4] field 10  value "unknown-old-10" C
  [5] field 9   value "43"             M      <- rewritten
  [6] field 10  value "box"            M
  [7] field 11  value ""               M
  [8] field 12  value "zone"           M

BACK IN OLD SCHEMA
  [0] field 1   value "alpha"
  [1] field 5   value "addr/LINE/city"        <- only component 11 changed
  [2] field 10  value "unknown-old-10"        <- carried bytes intact
  [3] field 7   value "43"                    <- renumbered field returned
  [4] field 5   value "box//zone"             <- second occurrence intact,
                                                 empty middle preserved
```

## Verification range

Verified by `go test ./...` (all packages compile; the example program builds).

Covered:
- schema validation conflicts (old/new double-claims, bad splits, nil schema)
- mapping split + renumber + carried unknown, with mapped/carried tags
- byte-exact round trip including empty components, nil/empty values,
  repeated numbers, and multi-byte separators
- order preservation for repeated renumbered and split values
- targeted rewrite of a split component, a renumbered field and a carried field
- occurrence-indexed pairing for repeated splits
- `Flat` rejection on carried/mapped number collision (split and renumber cases)
- refusals: malformed composite, ragged/unpaired components, separator inside
  a component, unclaimed mapped number, invalid source
- `WithValueAt` bounds, non-mutation, and no aliasing of caller byte slices
- `-race` clean

Demo output above was produced by `TestDemoThroughBothVersions -v`.
The `go run ./examples/demo` program was compiled (via `go test ./...`) but was
not executed in this environment because the sandbox required approval for
`go run`; its output is the same trace as the test, which was executed.

Not covered (out of scope for this task): registry lookups, field semantics
beyond numbering, serialization to a concrete wire format, and concurrency
guarantees beyond race-detector cleanliness on the tested paths.
