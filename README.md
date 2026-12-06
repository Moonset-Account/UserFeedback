# Offline Symbolication Index

A dependency-free, offline symbolication index for multi-architecture builds whose
main program, debug companion, and optional supplementary debug units are stored as
separate files. Given a build identifier, architecture, load-segment file ranges and
runtime bases, plus independent debug units that describe half-open address ranges and
inline call trees, it maps a crash address back to a function, an inline chain, and a
source location.

Everything here is local: no network, no real binaries, no credentials, no
third-party dependencies. Tests use synthetic data only.

## Requirements

- Node.js 24.15.0 (the only supported/runtime-tested version). No `npm install` is
  required or performed; `package.json` declares zero dependencies.

## Run the tests

```sh
node --test tests/*.test.mjs
```

Each file in `tests/` is a self-contained `node:test` suite. `tests/helpers.mjs` holds
the shared synthetic fixture builders (not a test file, so it is not matched by the
glob).

## Public API

```js
import { createSymbolicationIndex, IndexError } from './src/index.js';

const index = createSymbolicationIndex();
```

`createSymbolicationIndex()` returns an in-memory index with the methods below. All
methods are synchronous and pure with respect to the caller's input objects; results
are fresh, JSON-serializable objects (addresses rendered as lowercase `0x…` strings,
source lines/columns as numbers).

### Addresses

Any address field accepts a `bigint`, a safe non-negative integer `number`, or a
canonical decimal string (`"123"`). Hex strings, decimals, negatives and values outside
unsigned 64-bit are rejected with `INVALID_INPUT`. Addresses are always returned as
canonical `0x`-prefixed lowercase hex.

### `registerMainProgram(program) -> summary`

Registers the main program for one `(buildId, arch)` pair. Exactly one program per pair
is allowed; a second registration raises `DUPLICATE_PROGRAM`.

```js
{
  buildId: 'build-1',
  arch: 'x86_64',
  segments: [
    { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
    // runtime span is [runtimeBase, runtimeBase + (fileEnd - fileStart))
  ]
}
```

- Every segment is a half-open file range `[fileStart, fileEnd)` with `fileStart < fileEnd`.
- A segment's runtime range is the same length, anchored at `runtimeBase`; it must not
  overflow 64 bits.
- Segment file ranges must not overlap, and segment runtime ranges must not overlap. Adjacent
  ranges (`[a,b)` and `[b,c)`) are allowed.
- Returns `{ buildId, arch, segments: [{ fileStart, fileEnd, runtimeBase, runtimeEnd, name? }] }`.

### `registerDebugUnit(unit) -> summary`

Registers an independent debug unit (companion). Its `identity` token is assumed to
have been verified out of band; the index only uses `buildId` + `arch` for association.

```js
{
  unitId: 'unit-text',               // unique across the whole index
  buildId: 'build-1',
  arch: 'x86_64',                    // must match the queried crash exactly
  identity: 'sha256:…',             // opaque, verified elsewhere
  ranges: [{ start: 0x1000, end: 0x3000 }],   // half-open link-time ranges
  roots: [
    {
      function: 'worker_main', file: 'worker.c', line: 210,
      range: { start: 0x2000, end: 0x2800 },
      children: [
        { function: 'parse_packet', file: 'packet.c', line: 55,
          range: { start: 0x2100, end: 0x2300 }, children: [ /* … */ ] },
      ],
    },
  ]
}
```

Validation rules (all raised as `INVALID_INPUT` unless noted):

- `ranges` and `roots` must be non-empty; declared ranges must not overlap each other.
- Each inline node's `range` must lie inside one declared range and be non-empty.
- A child's range must lie inside its parent and be strictly narrower (no child may
  duplicate its parent's range).
- Sibling ranges (both roots and inline children) must not overlap. Adjacent sibling
  ranges are allowed; each owns its half-open span.
- `line` must be ≥ 1; `column` (optional) may be 0.
- Inline trees are limited to 64 levels.
- `unitId` is unique across builds/arches: re-registering it under a different
  `buildId`, `arch`, or `identity` raises `UNIT_ID_CONFLICT`; re-registering the same
  id with equal identity but different content raises `UNIT_CONTENT_MISMATCH`. A
  byte-identical re-registration is a no-op. In no case does a later file silently replace
  an earlier one.
- Returns `{ unitId, buildId, arch, identity, ranges, rootCount }`.

### `symbolicate({ buildId, arch, address }) -> result`

Translates the runtime address to a file address through the matching main program's
load segments, then looks for covering debug units.

Result statuses:

| `status`   | `reason`                      | Meaning |
|------------|-------------------------------|---------|
| `unmapped` | `NO_PROGRAM`                  | no main program for `(buildId, arch)` |
| `unmapped` | `NO_SEGMENT`                  | address is outside every runtime segment, e.g. a cross-segment hole; `segments` lists the program's segments |
| `unmapped` | `NO_DEBUG_INFO`               | translated to a file address, but no matching unit's declared range covers it; `fileAddress` and `segment` are included |
| `resolved` | –                             | one consistent interpretation; `frames` (outermost first), `inline`, `units` citing the agreeing sources |
| `ambiguous`| `CONFLICTING_INTERPRETATIONS` | two or more verified units give intersecting but non-nestable interpretations; `interpretations` lists every one in registration order |

Resolution details:

- Only units whose `buildId` **and** `arch` equal the query participate. A unit can never
  be associated with another build or another architecture, even if its ranges happen to
  match.
- A unit participates only if its declared range covers the translated file address and a
  root's range does too. Inside a root, the inline chain is the deepest chain of
  containing child ranges (siblings are validated disjoint, so it is unique per unit).
- Interpretations are compared by nesting: a shorter chain is compatible only if it is an
  exact prefix (function/file/line/column per frame) of the longer one. Byte-identical
  chains are grouped as one interpretation with all source units listed.
- If all differing interpretations nest, the longest one is the answer. If any pair
  intersects without nesting, the result is `ambiguous` and every distinct interpretation
  is retained in registration order — later arrivals never suppress earlier ones.

### `recordCrash({ crashId?, buildId, arch, address }) -> { recordId, …, result }`

Records a crash address and returns its result at record time. `crashId` is optional; if
omitted a unique id is generated. Duplicate explicit `crashId`s raise
`DUPLICATE_RECORD`. The record stores only the query triple, not the result, so it can be
re-resolved later.

### `resolveRecord(crashId) -> result`

Re-symbolicates a stored record against the index's current contents. This is how late
debug companions (supplements) or a late main program take effect: the original record
is re-queried and picks up the new units without being re-recorded. Unknown ids raise
`UNKNOWN_RECORD`.

### Introspection

- `getProgram(buildId, arch)` → summary or `null`.
- `getUnit(unitId)` → summary or `null`.
- `listUnits({ buildId?, arch? })` → summaries in registration order (filters optional).
- `listRecords()` → `{ recordId, buildId, arch, address }` in record order.

### Errors

All rejected inputs raise `IndexError` with a stable `code`:

`INVALID_INPUT`, `DUPLICATE_PROGRAM`, `UNIT_ID_CONFLICT`, `UNIT_CONTENT_MISMATCH`,
`DUPLICATE_RECORD`, `UNKNOWN_RECORD`. Optional `details` carry context (e.g. the
conflicting ids/ranges).

## Verification scope

The suite (`node --test tests/*.test.mjs`, 59 tests, all passing on Node 24.15.0)
covers, with synthetic data:

- **Registration / validation** (`tests/registration.test.mjs`): duplicate program
  rejection per `(buildId, arch)`, independent per-arch programs sharing a build id,
  overlapping file/runtime segments rejected, adjacent segments accepted, empty and
  overflow segments rejected, address input forms and rejection of non-canonical forms,
  malformed identifiers.
- **Resolution** (`tests/resolution.test.mjs`): basic function/file/line/column, runtime
  base inclusivity, half-open segment ends, cross-segment runtime-gap `NO_SEGMENT`,
  per-segment translation, `NO_DEBUG_INFO` for uncovered file addresses, `NO_PROGRAM`,
  bigint/number/string address equivalence, deep inline chains, parent-only stop, half-open
  inline boundaries, runtime-0 / file-0 segments.
- **Build/arch association** (`tests/association.test.mjs`): foreign build id never
  associated, right build / wrong arch never associated, missing program, companion with
  no matching arch program, disjoint same-build units not double-covering.
- **Late supplements** (`tests/supplement.test.mjs`): record unmapped → resolve after
  companion arrives, record unmapped → resolve after main program arrives, record identity
  preserved through re-resolution, auto ids, duplicate/unknown record errors, stable
  repeated re-resolution with a snapshot left intact.
- **Ambiguity** (`tests/ambiguity.test.mjs`): identical nested chains collapse, non-nestable
  interpretations kept ambiguous in registration order, earlier interpretation never
  overwritten by a later file, mid-chain disagreement is ambiguous, exact-prefix nesting
  accepted, ambiguity survives supplement re-query, one-covering-root resolution,
  conflicting identical unit id rejected, idempotent re-registration, cross-build id reuse
  rejected.
- **Inline-tree validation** (`tests/validation.test.mjs`): missing ranges/roots, overlapping
  and empty unit ranges, node range outside declared, sibling overlap, adjacent siblings,
  degenerate child==parent, overlapping roots, line/column rules, depth limit, unit-end
  exclusivity.
- **Ordering / serialization** (`tests/ordering.test.mjs`): unit-before-program ordering,
  identical duplicate sources, `listUnits` filtering and order, `IndexError` shape,
  JSON-serializability with no bigint leakage.
- **End-to-end** (`tests/e2e.test.mjs`): 64-bit top-of-space translation, a multi-arch
  build with split debug, per-arch companions, a cross-segment gap, a rodata supplement
  resolving a previously recorded crash, and the same address resolving independently per
  arch.

### Out of scope / not exercised

- No real ELF/DWARF/Mach-O/PDB parsing; inputs are synthetic descriptors, not file bytes.
- No compression, network fetch, persistence, or concurrency; the index is a single in-memory
  object used synchronously.
- `identity` verification is explicitly the caller's responsibility; the index trusts the
  token and only enforces that registration conflicts are surfaced, never silently merged.
- Performance/scale beyond small synthetic inputs is not benchmarked.
