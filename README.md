# Tiny custom-float parallel prefix-scan operator

A small, dependency-free Python 3.11 toolkit that implements a prefix sum
(scan) over a caller-defined binary floating-point format whose total width is
at most **12 bits**. Parallel readers build per-block summaries first; the
summaries are then merged in block order and can answer arbitrary prefix
queries, including after a single block is replaced without re-reading any
other block.

All arithmetic uses exact integer math in units of the smallest subnormal
`q = 2 ** (1 - bias - M)`, so no host floating-point rounding is involved.

## Floating-point semantics

A format is `MiniFloat(exponent_bits=E, mantissa_bits=M)` with:

- 1 sign bit, `E` exponent bits, `M` mantissa (fraction) bits;
  `1 + E + M <= 12`, `E >= 1`, `M >= 0`.
- Bias `bias = 2**(E-1) - 1`.
- **Subnormals**: exponent field all zero, hidden bit 0.
- **Positive and negative zero** (all-zero exponent/mantissa, sign bit varies).
- **Signed infinity**: exponent field all ones, mantissa zero.
- Inputs never contain NaN (the task contract); decoding a NaN bit pattern
  raises `ValueError`.
- **Round to nearest, ties to even**, applied once after every addition,
  matching the baseline "add one item, then round, in original row order".
- Overflow past the largest finite value rounds to a signed infinity.
- `+inf + (-inf)` (or the reverse) produces a single canonical **invalid**
  state. The invalid state is *sticky*: every subsequent result stays invalid.

Every finite representable value is an integer multiple of `q`, so additions
and round-to-even are computed on integers with a precomputed, sorted value
grid and an overflow cutoff.

## Public API

### `minifloat_scan.format`

- `MiniFloat(E, M)` — configured format; raises on illegal widths.
  - `decode(bits: str) -> FloatValue` — parse a raw width-bit `'0'/'1'` string.
  - `encode(value: FloatValue) -> str` — serialize back to a width-bit string
    (the invalid state uses a documented canonical encoding).
  - `add(a, b) -> FloatValue` — one baseline rounded addition.
  - `encode_zero(negative=False) -> str`.
  - Attributes: `width`, `bias`, `max_exp`, `emax`, `q`, `max_k`.
- `FloatValue(kind, k=0, negative=False)` with constructors
  `FloatValue.finite(k, negative=False)`, `.infinity(negative=False)`,
  `.invalid()`, and predicates `is_finite / is_inf / is_invalid / is_zero`.
- Kind constants `FINITE`, `INF`, `INVALID`.

For finite values, `k` is the signed significand in q-units (the real value is
`k * q`); the sign is also reflected by `negative`.

### `minifloat_scan.scan`

- `RowSource(rows, name)` — re-readable per-block raw source with a
  `read_count` used to prove read isolation.
- `BlockSummary(fmt, rows, block_id=None)` — decodes one block and caches its
  default (+0) scan; `run(initial=None)`, `prefix_state(length, initial=None)`,
  `prefix_bitstring(length, initial=None)`, `first_invalid_row()`, `rows`.
  A block can be replayed from **any legal initial value** (finite, signed
  zero, or infinity); the invalid state is rejected only as a caller-supplied
  starting value, while an invalid accumulator propagated from an earlier
  block correctly stays sticky.
- `merge_block_summaries(fmt, blocks, initial=None)` — merge already-built
  summaries in order without touching any source.
- `ParallelScan(fmt)`:
  - `add_block(rows, block_id=None, source=None)` /
    `add_block_from_source(source)`.
  - `replace_block(block_id, rows)` — swap one block's summary in memory.
  - `replace_block_from_source(block_id)` — re-read **only that block's**
    source and rebuild it; other blocks and their read counts are untouched.
  - `prefix_state(length, initial=None)` /
    `prefix_bitstring(length, initial=None)` for any global prefix length.
  - `all_states(initial=None)` / `all_bitstrings(initial=None)`.
  - `first_invalid_row()` (0-based) and `first_invalid_row_one_based()`;
    both return `None` when the scan never becomes invalid.
  - `block_ids`, `block_summary(block_id)`, `len(scan)`.

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

No third-party packages are installed or required; everything runs offline on
synthetic data.

## Verification scope

All tests use locally generated, synthetic bit strings only — no real
accounts, devices, or network access, and no exploit/attack payloads.

- `tests/test_format.py` — width validation and the 12-bit boundary;
  subnormal/normal/infinity/zero decoding and bit-string round trips; signed
  zero sign rules; exact sums; round-to-nearest-even ties at several grid
  gaps; overflow cutoff and negative overflow; infinity arithmetic; sticky
  invalid state and its canonical bit string; degenerate `E=1` and `M=0`
  formats.
- `tests/test_scan.py` — block summaries, merging equal to a flat scan,
  arbitrary cross-block prefix queries, resuming from any legal initial value
  (finite, signed zero, infinity), sticky invalidity across block boundaries,
  earliest-invalid-row reporting, empty/interleaved blocks, and single-block
  replacement with explicit source `read_count` isolation.
- `tests/test_reference_crosscheck.py` — fixed-seed randomized scans compared
  row by row against `tests/reference.py`, an independently derived exact
  implementation; covers many `(E, M)` formats, random block splits, random
  legal initial values, forced infinity cancellations, and bit-string round
  trips. Random row generation excludes NaN patterns, per the input contract.
- `tests/test_exhaustive.py` — enumerates **every** legal `(E, M)` format with
  width <= 12 and every finite bit pattern, asserting (1) the production value
  grid equals a grid built directly from the IEEE-style definition using
  `fractions.Fraction`, (2) per-pattern Fraction decode agrees with
  production, (3) every finite value and infinity round-trips through its bit
  string, (4) addition commutes on full small-format tables, and (5) every
  block split of a scan produces identical merged prefix results.

### Evidence and limitations

The passing suite (51 tests) is the actual executed evidence; the exhaustive
module in particular verifies the rounding grid against an independent
Fraction definition rather than reusing production code. The reference module
deliberately mirrors the production q-unit representation but rebuilds its
grid, tie rule, and addition logic separately, so agreement is a genuine
cross-check. This is an arithmetic/scan library only; it performs no I/O beyond
the in-memory rows callers provide and implements no security-sensitive
behavior.
