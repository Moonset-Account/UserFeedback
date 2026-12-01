# Batched convolutional-code frame receiver

A dependency-free Python 3.11 receiver that collects soft costs in arbitrarily
sliced batches and decodes one whole frame of a two-memory-bit (four-state),
punctured and block-interleaved convolutional code.

```
python3 -m unittest discover -s tests -v
```

## Public API

All of it lives in `conv_receiver.py`; there is no package nesting.

### `ConvolutionalCode(transitions)`

Wraps the four-row transition table.

* `transitions[s][u] == (next_state, (out_bit, ...))`, `s` in `range(4)`,
  `u` in `0,1`. Every symbol must have the same number of output bits.
* `code.symbol_bits` — raw bits per information bit (`n`).
* `code.transition(state, input_bit) -> (next_state, out_bits)`.
* `code.encode(info_bits, start_state=0) -> (raw_bits, end_state)`.

### `FrameReceiver(...)` — incremental interface

```python
FrameReceiver(code, puncture, interleaver, info_len,
              termination="tail-biting",
              start_state=None, end_state=None)
```

| argument | meaning |
| --- | --- |
| `code` | `ConvolutionalCode` or a raw four-row table |
| `puncture` | periodic mask over **raw** bit indices, `1` = transmitted; `0` = punctured and costs nothing for either value. A `tuple`/`list` of `0/1` or a string like `"1011"` |
| `interleaver` | a permutation of `range(K)` mapping transmission index → punctured-stream index, or `None` for identity. `K` = number of surviving raw bits |
| `info_len` | information bits in the frame (`> 0`) |
| `termination` | `"tail-biting"` (unknown start, which must equal the final state) or `"terminated"` (fixed start and end) |
| `start_state`, `end_state` | required for `"terminated"`, must be omitted for `"tail-biting"` |

`termination` also accepts `"tailbiting"`, `"tb"`, `"tail"` and
`"normal"`, `"standard"`, `"fixed"`, `"block"`, `"termination"`.

Methods:

* `receiver.expected_cost_count` — number of transmissions to expect.
* `receiver.feed(costs)` — append an iterable of integer pairs
  `(cost_for_bit_0, cost_for_bit_1)`. Empty slices are allowed, and a slice may
  end at **any** bit boundary: in the middle of an encoded symbol, in the
  middle of a puncture period, or between two permuted positions. A slice is
  validated and committed atomically, so a malformed slice leaves the receiver
  untouched.
* `receiver.received_cost_count`.
* `receiver.finalize() -> DecodeResult` — raises `FrameIncompleteError` if any
  expected transmission has not arrived. Cached; repeated calls return the same
  result.
* `receiver.reset()` — discard costs and prepare for a fresh frame.

### `decode_frame(...)` — one-shot convenience

Takes the same arguments (costs in place of `info_len` ordering) and returns a
`DecodeResult`:

```python
result = decode_frame(code, puncture, interleaver, costs, info_len,
                      termination="terminated", start_state=1, end_state=2)
```

### `DecodeResult`

Frozen dataclass with:

* `info_bits` — one lowest-cost valid information sequence. Ties are broken
  lexicographically, so the output is deterministic.
* `definite[i]` — `True` iff bit `i` has the same value in **every** solution
  that achieves the minimum cost. `definite == (True, ...)` means the frame is
  unambiguously decoded; `result.ambiguous_indices` lists the rest.
* `cost` — minimum total cost.
* `start_state`, `end_state` — path end points; equal for tail-biting.
* `info_string` — `info_bits` joined as a string.

### `build_block_interleaver(rows, cols) -> tuple`

Row-write / column-read block interleaver of length `rows*cols`; pass it straight
in as `interleaver`.

### Errors

`ReceiverError` is the base; beneath it sit `ConfigurationError`
(`ValueError`), `InvalidInputError` (`ValueError`), `FrameIncompleteError`
and `NoValidPathError` (no frame-valid path with finite cost exists).

## Semantics

* **Puncturing** applies to the raw code-bit index: raw bit `i` survives iff
  `puncture[i % len(puncture)] == 1`. Punctured bits are never transmitted and
  contribute no cost for either value.
* **Interleaving** is a permutation on the surviving bits only; the receiver
  de-permutes before decoding, so slicing is purely positional in transmission
  order.
* **Tail-biting** is decoded by keeping a separate forward metric table for each
  of the four possible start states, and only accepting paths where the final
  state equals that same start state. Bits are then marked definite only if
  every optimal closed path agrees on them.
* **Terminated** frames restrict the first and last states to the caller's
  values; an unreachable start→end combination raises `NoValidPathError`.

## Verification

Run `python3 -m unittest discover -s tests -v` (30 tests, all passing).

Every decoding result is compared against an **independent** brute-force
enumerator (`brute_force` in `tests/test_conv_receiver.py`) over all `2**L`
information sequences and all start states, so agreement is a semantic check
rather than the implementation checking itself. Coverage:

* 120 seeded random frames over four different code tables (rate 1/2, rate 1/3
  and an irregular table), random puncture periods, random interleavers,
  both termination modes, and unreachable-state cases. An extended
  out-of-suite sweep of 600 more seeds checked 558 decodable frames plus 42
  `NoValidPathError` frames with identical cost, bits, definiteness and states.
* **Slicing invariance**: every pair of cut points on a punctured frame
  (plus empty slices in between), every single cut on a terminated frame, one
  bit per `feed()` call, and a split at half a symbol. A 300-trial random
  property script (`scripts/check_batch_invariance.py`, 195 decodable frames)
  found no batching-dependent difference.
* **The wrong-start-state trap**: the suite searches with a fixed seed for a
  tail-biting frame where a single forward pass that merely picks the cheapest
  end state returns a *cheaper* path whose own initial state differs from its
  final state. On the found frame (6 information bits, one middle erasure)
  the shortcut reports cost 16 from start 3 to end 1, while the only valid
  closed optimum costs 17 from state 3 back to state 3; the receiver returns
  the closed answer, and brute force confirms it.
* **Erasure / ambiguity**: the middle erasure is real (a `(0, 0)` pair costs
  the same for both values), and a fully erased frame makes `definite` all
  `False`. Note the measured detail: on the specific trap frame found by the
  seed search, the corrected optimum happens to still be *unique*, so its
  `definite` flags are all `True` — the erasure is what makes the wrong
  shortcut cheap, not what makes the right answer ambiguous. The separate
  fully-erased test covers the ambiguity path directly.
* **Puncturing**: re-encoding the reported bits and summing only over
  transmitted cost pairs reproduces `result.cost` exactly; puncturing
  correctly changes `expected_cost_count`.
* **Fixed states**: all 16 start/end pairs on a rate-1/2 frame checked against
  brute force, including unreachable pairs.
* **Input handling**: incomplete/over-fed/duplicate-slice/finalized feeds,
  malformed cost pairs, invalid transitions, invalid puncture, invalid
  interleaver, `reset()` reuse, and the degenerate all-zero mask.

### Known limits

* Only two memory bits (four states), as specified by the state table shape.
* Costs are non-negative integers; the decoder minimises the plain sum.
* Equal-cost lattices are resolved to the lexicographically smallest valid
  sequence; `definite` reports the full ambiguity set independently of that
  tie-break.
* No soft-vs-hard scaling: cost pairs are taken literally as per-bit integers.
