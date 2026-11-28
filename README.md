# logindex

A serializable, compressed positional index over archived log shards.  After
the original shard bytes are deleted, a reopened index answers substring
queries, counts occurrences, and converts each hit back to
`(record, in-record offset)`.

Design:

* **Last-column transform.** Each shard is indexed with an FM-index: the
  Burrows-Wheeler last column plus the occurrence/rank tables.  The serialized
  last column is zlib-compressed and base64-encoded.
* **Sampled positions.** The sampled suffix array stores the rank and text
  position of every suffix whose position is a multiple of the sampling
  interval, so locating a hit walks the LF map at most `interval - 1` steps.
* **Record table.** Payload lengths are gap-encoded, so the index knows every
  record's start, number and in-record offset without the source data.
  Matches that would run across a record junction are rejected.
* **Byte-opaque.** Any byte, including `NUL`, is allowed in payloads,
  patterns and delimiters.

## Public API

All names are importable from `logindex`.

| Name | Purpose |
| --- | --- |
| `ShardIndex.build(payloads, sampling_interval=32, delimiter=b"\n", checksum="")` | Build from a sequence of record payloads. |
| `ShardIndex.from_shard(shard, delimiter=b"\n", sampling_interval=32)` | Split a stored shard and build. |
| `ShardIndex.save(path)` / `ShardIndex.load(path)` | Serialize / reopen (JSON; no source needed). |
| `ShardIndex.to_dict()` / `ShardIndex.from_dict(data)` | In-memory round-trip. |
| `index.count(pattern)` | Number of in-record occurrences. |
| `index.grep(pattern)` | `[RecordLocation(record, offset), ...]`, sorted. |
| `index.locate(pattern)` | `[Hit(record, offset, lf_steps), ...]` with per-hit LF steps. |
| `index.to_record_location(position)` | Payload-absolute position → `RecordLocation`. |
| `index.to_payload_position(record, offset)` | `RecordLocation` → payload-absolute position. |
| `index.starts()` / `index.lengths()` | Record start offsets / lengths. |
| `index.check_checksum(bytes)` | Compare against the indexed payload concatenation. |
| `index.record_count`, `len(index)` | Record count. |
| `split_records(shard, delimiter=b"\n")` | `[Record(payload, start), ...]` (delimiter dropped). |
| `merge_hits(groups)` | Stable merge → `[(shard, record, offset), ...]`. |
| `grep_shards(indexes, pattern)` | Run on `[(shard_id, index), ...]` and merge. |
| `count_shards(indexes, pattern)` | Total count across shards. |
| `normalize_pattern(pattern)` | Expand a query into finite byte classes. |

`RecordLocation` is a frozen dataclass with `record` and `offset`.  `Hit` adds
`lf_steps`.  Errors: `IndexFormatError` (malformed/inconsistent index) and
`PatternError` (empty pattern or empty byte class).

### Patterns

A pattern is either `bytes`/`bytearray` (a literal) or a sequence of positions.
Each position is an `int` byte or an iterable of candidate bytes — a finite
character class:

```python
index.grep(b"ERROR")                          # literal
index.grep([ord("E"), {ord("R"), ord("r")}, ord("R")])  # middle position: R or r
index.grep([ord("a"), b"xy", ord("z")])       # middle byte ∈ {x, y}
```

Each position consumes exactly one payload byte, so a class still yields a
fixed-length match.  The same occurrence is reported once even when several
class alternatives could match it.

## Running

Requires Python 3.11.6; no third-party dependencies.

```sh
python3 -m unittest discover -s tests -v
```

## Verification scope

The tests (`tests/`) run against locally synthesized byte data only; no
network or external data is used.

* `test_fm.py` — prefix-doubling suffix array vs. a naive construction; FM
  search and count vs. brute force over random texts containing `NUL`, `0xFF`
  and repeated symbols; the per-hit LF-step bound; class queries reporting
  positions once; dict round-trip; rejection of malformed index payloads;
  empty blocks.
* `test_shard.py` — record splitting with multi-byte and zero-containing
  delimiters; grep/count vs. brute force over random shards; zero-byte
  patterns; a **highly repetitive record** (`"A"*400 + "KEY" + ...`) with two
  `KEY` hits and all overlapping `AA` hits located within the sampling bound;
  a **pair of records whose concatenation contains `ALPHABETA`** but neither
  record does (no hit) plus a case where the crossing candidate is discarded
  while a genuine in-record occurrence is kept; finite-byte-class queries;
  coordinate round-trips; persistence with the source deleted; corrupted
  length tables and non-JSON files rejected; stable multi-shard merge.
* `test_reopen.py` — a child interpreter (`python3 -I`, separate working
  directory) loads the saved index and answers count/grep/locate with only the
  index file; the saved file is plain JSON with no payload copy; overlapping
  occurrences are each reported once.

Verified by execution: the suite passes (`Ran 35 tests ... OK`).  The
implementation is a research/utility prototype; it favors a clear,
self-documenting structure over speed.  Building is `O(n log² n)` in the shard
size and locating is `O(hits × sampling_interval)`.

Not verified: behavior under adversarial memory pressure on very large
shards, nor performance beyond the small synthetic inputs above.
