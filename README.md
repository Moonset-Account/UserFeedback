# Shared-base adapter deployment packager

Offline tooling that takes several trained low-rank adapters, groups them by
layer, and emits one deployment bundle in which a declared set of same-width
layers shares a single adapter base. Each layer then stores only its own
narrow rational coefficient matrix. The server can serve a batch of input
vectors straight from the shared base plus those coefficients, without ever
merging the underlying model weights.

Everything is exact: factors and coefficients are rational, and all
dimension/independence decisions are made over the rationals. No floating
point is used anywhere in packing or serving.

## Public API

```python
from adapter_packager import (
    Rational, Adapter, LayerSpec, SharedGroup,
    pack, diagnose_group, shared_dimension,
    Bundle, load_bundle, serve, reference_output,
    bundle_to_json, bundle_from_json, bundle_to_dict, bundle_from_dict,
    IndependentDirections, UnfitColumn, InsufficientSlots, PackingError,
)
```

### Data model

- `Adapter(a, b, coefficient=1, transpose="none", label="")`
  - `a`, `b` are the trained factor matrices, given as nested lists of
    rationals (`int`, `"p/q"`, `"0.25"`, `Fraction`, `Decimal`, or
    `Rational`).
  - Plain convention (`transpose="none"`): `a` is `d x r`, `b` is `r x n`, and
    the contribution is `coefficient * (a @ b)`.
  - Transposed convention (`transpose="T"`, aliases `"transpose"`, `"swap"`,
    `"t"`): the trainer emitted factors in transposed layout (`a` is `r x d`,
    `b` is `n x r`) and the contribution is `coefficient * (a.T @ b.T)`.
  - Factor inner dimensions are validated at construction; a mismatch raises
    `ValueError`.
- `LayerSpec(name, adapters, slot_budget=None)` — one deployment layer. Its
  target weight difference is the exact sum of every adapter's contribution.
  `slot_budget` optionally caps the shared base columns this layer may consume.
- `SharedGroup(name, layers, slots=None)` — declaration that the named layers
  share one adapter base. `slots` caps the group's total base columns; `None`
  means "use the exact minimal dimension". Each layer may belong to at most one
  group; a layer listed in no group is served from its own one-layer base.

### Packing

`pack(layers, groups=None, slots=None) -> Bundle`

- `layers` order is preserved and becomes the server load order.
- With `groups=None`, all layers form one shared group.
- Slot budget precedence: `SharedGroup.slots` → smallest declared
  `LayerSpec.slot_budget` (only if every member declares one) → global `slots`.
- For each group the packager stacks every member's summed difference side by
  side, computes the exact rank of that stacked column space (the minimal common
  column-space dimension), and uses the independent source columns as the shared
  base. Each layer's coefficient matrix is solved exactly against that base.
- When a group's minimal dimension exceeds its budget, packing raises
  `InsufficientSlots`. The exception's `.diagnosis` is an
  `IndependentDirections` naming the mutually independent source columns and,
  in `unfit_columns`, the specific columns that do not fit — each with a
  human-readable label (`layer 'B' input column 0`) and its actual vector.
- Two adapters inside one layer that cancel contribute zero to the target; the
  layer's coefficient rows are then all zero and it consumes no exclusive
  direction beyond what other layers need.

Helpers:

- `shared_dimension(layers) -> int` — exact minimal common dimension.
- `diagnose_group(layers, slots) -> IndependentDirections | None` — the same
  shortfall analysis without raising.

### Encoding (server load order)

`bundle_to_json(bundle) / bundle_from_json(text)`, plus dict equivalents.

The encoding is JSON, in load order: each group record (base columns as a
`width x dimension` matrix of canonical rational strings, plus its exact
dimension and slot budget) is followed by every layer that draws on it. A
layer record carries its `width`, `input_dim`, `rank`, the summed
`adapter_ranks`, and a slot-major `coefficients` matrix with one row per
shared-base column and one entry per input column. Decoding is exact: rational
strings are parsed back to the original values, so a decoded bundle serves
identically to the one that was packed.

### Serving

`load_bundle(bundle) -> LoadedBundle`, then:

- `LoadedBundle.load_order` — `(kind, name, size)` entries in load sequence.
- `LoadedBundle.serve(layer_name, inputs)` where `inputs` is `input_dim x m`
  (one row per input feature, one column per input vector). It computes
  `base @ coefficients @ inputs` exactly and returns an `AdapterOutput` with
  `.matrix()` and provenance (`layer`, `group`, `slots`, `input_dim`).
- `LoadedBundle.serve_batch(inputs)` — dict of every layer's output for one
  batch.
- `serve(bundle, layer_name, inputs)` — one-shot convenience.
- `reference_output(layers, layer_name, inputs)` — the reference path: sum each
  adapter's own `coefficient * (A @ (B @ X))`. Tests assert served output
  equals this exactly.

Note the orientation: the reference uses `A @ B @ X`; the served path uses
`base @ coefficients @ X`. Both treat `X` as `input_dim x m`.

## Running

Requires Python 3.11.6, standard library only.

Tests:

```sh
python3 -m unittest discover -s tests -v
```

CLI:

```sh
python3 -m adapter_packager check examples/spec.json
python3 -m adapter_packager pack examples/spec.json --out /tmp/bundle.json
python3 -m adapter_packager serve /tmp/bundle.json --layer layer3 --inputs /tmp/inputs.json
```

Exit codes: `0` success, `2` invalid input, `3` slot shortfall (the diagnosis,
including each unfit column and its vector, is printed to stderr).

A spec file is:

```json
{
  "layers": [
    {"name": "A", "slot_budget": 2,
     "adapters": [{"a": ..., "b": ..., "coefficient": "1/2", "transpose": "none"}]},
    {"name": "B", "adapters": [...]}
  ],
  "groups": [{"name": "g", "layers": ["A", "B"], "slots": 2}],
  "slots": null
}
```

`coefficient`, `transpose`, `label`, `slot_budget`, `groups`, and the top-level
`slots` are all optional. `inputs.json` for `serve` is an `input_dim x m` list
of rationals.

## Verification scope

Validated with local synthetic data only (no network, no credentials, no
dependency installs). The test suite (`tests/`) covers:

- `test_rational.py` — exact rational parsing, arithmetic, comparison, and
  rejection of floats / bad literals.
- `test_linalg.py` — exact rank, canonical independent-column selection,
  span solving, and out-of-span rejection.
- `test_model.py` — factor conventions (plain vs transposed), coefficient
  scaling, shape validation, and layer summation.
- `test_pack.py` — minimal dimension, zero-difference layers, two rank-1 layers
  needing two slots, partial cancellation, separate/unlisted groups, load
  order, shortfall diagnosis with concrete unfit columns, and budget
  precedence.
- `test_runtime.py` — served output equals stacked per-adapter output across
  batches, transposed adapters, fractional coefficients, immutability, batch
  serving, shape errors.
- `test_codec.py` — lossless rational round-trip (including zero-dimension
  bundles), canonical encoding, structural validation.
- `test_cli.py` — `pack`/`check`/`serve` end to end, exit codes 0/2/3.
- `test_scenarios.py` — the brief's required scenarios: two adapters locally
  cancelling (full and partial, within one layer and across layers), each layer
  individually rank-1 yet the group needing dimension two (plus the
  one-slot shortfall naming the unfit column), and adapters interleaved across
  layers.

Not covered / out of scope: real model files, quantization, non-rational
coefficients, and concurrency in the serving stub. No claim is made about
behaviour beyond the exact-rational, standard-library implementation exercised
above.
