# lcg_substreams — randomly addressable substreams over an affine recurrence

Pure-Python 3.11 library for slicing an integer affine recurrence into
independently addressable substreams, and for checking whether two finite
slices ever use the **same global step number**.

No third-party dependencies, no I/O, no network access. Everything runs
offline on synthetic parameters.

## Underlying generator

```
x(0) = seed
x(n + 1) = (multiplier * x(n) + increment) mod modulus
```

`modulus` may be any positive integer. It is **not** assumed prime, and
`multiplier - 1` is **not** assumed invertible. Jump-ahead therefore composes
the affine map with itself by binary exponentiation instead of using a closed
geometric-series formula (which would require dividing by `multiplier - 1`).

## Public API

```python
from lcg_substreams import AffineGenerator, Substream, Intersection, intersection
```

### `AffineGenerator(multiplier, increment, modulus, seed=0)`

Parameters are normalised modulo `modulus`; non-integer arguments raise
`TypeError`, `modulus <= 0` raises `ValueError`.

| member | meaning |
| --- | --- |
| `.parameters` | `(multiplier, increment, modulus, seed)` canonical identity |
| `.jump_coefficients(n)` | `(a, c)` with `x -> (a*x + c) mod modulus` equal to `n` transitions; `O(log n)` |
| `.state_at(n, seed=None)` | state at non-negative global step `n`, directly (no intermediate values) |
| `.advance(state, n=1)` | apply `n` transitions to an arbitrary state |
| `.cycle_length()` | exact period of the seed's orbit, or `None` if the orbit has a pre-period (small moduli only) |

Tens- or hundreds-of-digit step numbers are supported; cost is `O(log n)`.

### `Substream(generator, start, step=1, length=None)`

Local index `i` maps to global step `start + step * i`. `length=None` means
unbounded (requires a positive `step`). A negative `step` is allowed for finite
slices as long as no produced global step would be negative.

| member | meaning |
| --- | --- |
| `.start`, `.step`, `.length`, `.stop`, `.generator` | slice metadata; `.stop` is the exclusive global bound |
| `len(s)` | number of items of a finite slice (`TypeError` when unbounded) |
| `s[i]` | value at local index `i` (negative indices supported for finite slices) |
| `s[i:j:k]` | reslice into a new `Substream`; strides multiply, no enumeration |
| `s.global_index(i)` / `s.local_index_of(step)` / `s.contains_global(step)` | index conversions |
| `s.value_at(i)` / `s.value_at_global(step)` | value access, jumping directly |
| `s.values(limit=None)` / `iter(s)` | sequential iteration when needed |
| `s.intersection(other)` | same as `intersection(s, other)` |

Slicing reuses exact Python-integer arithmetic, so `s[a:b:k]` follows list
semantics for arbitrary-precision bounds and lengths.

### `intersection(a, b) -> Intersection | None`

Both slices must be finite and belong to the same recurrence
(`generator.parameters` equality). The query is answered by gcd/congruence
arithmetic over step numbers in `O(log(values))` time; neither sequence is
expanded.

`Intersection` fields:

* `step` — the earliest **global step number** present in both slices
* `index_a`, `index_b` — the corresponding local indices
* `value` — the generator state at `step`

Equality of *values* never constitutes reuse. If the same state appears at two
different global steps (cycles, pre-periods, or coincidences), the query still
returns `None` unless the step numbers themselves coincide.

## Running the tests

```sh
python3 -m unittest discover -s tests -v
```

## Verification scope

The tests use local synthetic data only. Covered:

* jump-ahead vs an independent step-by-step oracle for coprime and
  non-coprime `multiplier - 1`, prime and composite moduli, degenerate
  multipliers `0` and `1`, and rho-shaped orbits;
* tens-of-digit steps against brute-force orbit enumeration on small moduli;
* the composition law `state_at(i+j) == advance(state_at(i), j)`;
* substream construction, indexing, negative indices, reslicing twice, unbounded
  streams, negative strides, and a fuzz comparison of slicing against Python
  list semantics;
* intersection behaviour: earliest meeting point, symmetry, disjoint lattices,
  disjoint time windows, empty slices, descending slices, the sliding step when
  the raw congruence solution falls before one window, and a randomized
  comparison against brute-force shared-step enumeration;
* value coincidences at different steps that must **not** be reported as
  reuse;
* intersection queries with tens-to-hundreds-of-digit starts, strides and
  lengths, including the case where both local indices have tens of digits.

Not covered: performance benchmarking, cryptographic quality of the generator,
and inputs outside the documented non-negative-step domain.

## Notes and limitations

* `len(substream)` is limited by CPython's `Py_ssize_t`; use `.length` for
  slices whose item count exceeds that.
* `cycle_length()` walks the orbit once and is intended for small moduli.
