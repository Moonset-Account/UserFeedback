# aggmerge — exact weighted-ratio aggregation: merge planning and replay

A pure-Python (3.11+, standard library only) module that plans and replays
merge trees for **exact weighted-ratio aggregation across partitions with
different local denominators**.

Each partition supplies a local weighted sum `s` and a weight `w`; its value is
the rational `s / w`. Merging adds weighted sums and weights, so a merged node
holds the exact rational `Σs / Σw`. Denominators are carried alongside
numerators, so every intermediate result is exact — nothing is approximated
until the single, final target rounding step.

## The problem the module solves

1. **Exact merge, reduced first.** Every intermediate result is reduced
   (`num/den`, `den > 0`, `gcd == 1`) **before** its bit width is checked.
   A ratio that looks wide unreduced may be narrow after reduction.
2. **Integer widths at each merge level.** `width_schedule[d]` gives the narrow
   two's-complement field width allowed at merge depth `d`. A node aggregating
   `k` partitions is at depth `k - 2`; the final entry covers all deeper nodes.
3. **Wide-field transfers for constrained merges.** A node that does not fit
   its narrow budget is legal only if its two children were listed as a
   permitted *pairing*; it is then sent over the wide channel at that
   pairing's cost. The root must always land narrow.
4. **Cheapest legal tree.** All labelled binary merge trees are enumerated and
   evaluated exactly; the cheapest legal one (fewest wide transfers, then
   lower peak width, then the most cancellation-first width total, then
   canonical order) is returned deterministically.
5. **Final rounding only.** The target rounding (`quantum`, `mode`) is applied
   **once**, to the exact aggregate. Intermediates are never rounded.
6. **Explicit "no value" reasons.** A group with no defined value is returned
   as an `UndefinedGroup` with a machine-readable `reason`:
   `empty_weight` when any partition has zero weight (no local ratio exists),
   and `zero_total_weight` when positive and negative weights cancel exactly.

## Install / run

No dependencies are required beyond Python 3.11.

```bash
# From the repository root
python3 -m unittest discover -s tests -v
```

Run the built-in demonstration (adjacent merges overflow, cancellation-first
stays narrow, compared with the arbitrary-precision result):

```bash
python3 -m aggmerge.demo
```

## Public API

All names below are importable directly from `aggmerge`.

### Records

| Name | Purpose |
| --- | --- |
| `Partition(weighted_sum, weight, name="")` | One partition's local `(s, w)`; value is `s/w`. Rejects non-`int` and `bool` inputs. Exposes `.value` (`Fraction`) and `.width`, plus `.is_defined` (`weight != 0`); accessing `.value`/`.width` on a zero-weight partition raises `ZeroWeightError`. |
| `Plan` | A legal plan: `.tree`, `.nodes` (`NodePlan` list, leaves first, root last), `.cost`, `.wide_transfers`, `.peak_width`, `.target` (exact aggregate), `.rounded`, `.rounding`, `.quantum`, `.root`; `.to_dict()` for JSON-safe output. |
| `NodePlan` | One node: `.leaves`, `.weighted_sum`, `.weight`, `.num`, `.den`, `.width`, `.budget`, `.depth`, `.is_leaf`, `.channel` (`"narrow"`/`"wide"`), `.value`. |
| `UndefinedGroup` | A group with no value: `.reason`, `.detail`, `.total_weight`, `.partitions`; `.to_dict()`. |

### Planning

```python
plan_group(
    partitions,              # sequence of Partition
    *,
    group="",
    width_schedule=(8,),     # narrow bit widths per merge depth
    pairings=None,           # {((left leaves...), (right leaves...)): cost or None}
    rounding="half_even",    # final target rounding mode
    quantum=Fraction(1),     # final target rounding grid
    max_partitions=8,        # enumeration safety cap
) -> Plan | UndefinedGroup
```

`plan_merges` is an alias for `plan_group`.

- Raises `NoPlanError` (with `.diagnostics`) when no legal tree exists.
- Raises `PairingError` / `RatioError` for malformed pairings or budgets.
- Returns `UndefinedGroup` (does not raise) when the total weight is zero.

Helpers: `enumerate_merge_trees(n)` (all labelled binary trees: `1, 1, 3, 15,
105, ...`), `tree_is_adjacent(tree)`, `tree_leaves(tree)`, `tree_depth(tree)`,
`plan_to_dict(plan)`.

### Replay & reference

```python
replay_plan(plan, *, width_schedule=None, pairings=None,
            rounding=None, quantum=None) -> ReplayResult
replay_group(partitions, tree, *, group="", width_schedule=(8,),
             pairings=None, rounding="half_even", quantum=Fraction(1)) -> ReplayResult
reference_aggregate(partitions) -> Fraction      # arbitrary-precision ground truth
```

`replay_plan` re-derives every node from raw inputs and additionally checks the
replayed cost, wide-transfer count, per-node values, and rounded result against
the plan's records — a tampered plan raises `ReplayError`. `replay_group`
re-executes an arbitrary tree, raising `ReplayError` for any node that
overflows without a permitted wide field, any zero-weight intermediate node,
or a wide root. `reference_aggregate` ignores all width constraints and
returns the exact `Σs / Σw` (raises `ZeroWeightReference` on zero total
weight) — the value a plan must reproduce.

`ReplayResult` exposes `.nodes`, `.cost`, `.wide_transfers`, `.peak_width`,
`.exact_value`, `.rounded`, `.rounding`, `.quantum`, `.root`, `.to_dict()`.

### Arithmetic, widths, rounding

- `normalize(s, w) -> (num, den)` — canonical reduction; `ZeroWeightError` on `w == 0`.
- `ratio_width(s, w) -> int` — width of the *reduced* ratio.
- `ratio_value(s, w) -> Fraction`.
- `signed_bit_width(n) -> int` — minimum two's-complement width: `0 -> 1`,
  `127 -> 8`, `128 -> 9`, `-128 -> 8`, `-129 -> 9`.
- `round_to_grid(value, quantum=1, mode="half_even") -> Fraction` — the single
  rounding step; exact, no floats.
- `ROUNDING_MODES` — `half_even`, `half_away_from_zero`, `half_toward_zero`,
  `toward_zero`, `away_from_zero`, `floor`, `ceiling`.

### Errors

`RatioError`, `ZeroWeightError`, `RoundingError`, `PairingError`,
`NoPlanError`, `ReplayError`, `ZeroWeightReference`.

## Width semantics

A node fits a `bits`-bit narrow field when both its reduced numerator and
denominator are representable as signed `bits`-bit integers. Widths are
computed on the *reduced* pair, so cancellation is honoured before the budget
is tested. Leaves (the local records) are checked against
`width_schedule[0]`; the root must land narrow.

## Demonstration: neighbourhood merging overflows, cancellation-first does not

Four partitions, 8-bit narrow fields:

| idx | weighted sum | weight | value | width |
| --- | --- | --- | --- | --- |
| 0 | −117 | 6 | −39/2 | 7 |
| 1 | 114 | 8 | 57/4 | 7 |
| 2 | 115 | 117 | 115/117 | 8 |
| 3 | −114 | 107 | −114/107 | 8 |

Exact aggregate: `(−117+114+115−114)/(6+8+117+107) = −1/119`.

**All five adjacent (contiguous-neighbourhood) merge trees overflow 8 bits**,
because combining neighbours produces denominators no reduction can cancel:

| tree | overflowing node | width |
| --- | --- | --- |
| `((0,1),(2,3))` | `(2,3)=1/224` | 9 |
| `((0,(1,2)),3)` | `(1,2)=229/125`, `(0,1,2)=112/131` | 9 |
| `(((0,1),2),3)` | `(0,1,2)=112/131` | 9 |
| `(0,((1,2),3))` | `(1,2)=229/125`, `(1,2,3)=115/232` | 9 |
| `(0,(1,(2,3)))` | `(2,3)=1/224`, `(1,2,3)=115/232` | 9 |

**The cancellation-first crossing merge `((0,2),(1,3))` stays narrow
throughout:**

```
(0,2): (−117+115)/(6+117)  = −2/123   width 8
(1,3): ( 114−114)/(8+107)  =  0/115   width 2
root : (−2+0)/(123+115)    = −1/119   width 8
```

The planner finds a non-adjacent, zero-wide-transfer tree and its result equals
the arbitrary-precision row-by-row aggregate; rounding `−1/119` once to a
1/10000 grid by half-even gives `−21/2500`. Run `python3 -m aggmerge.demo` for
the full report, including every tree's replay verdict.

## Verification scope

Run `python3 -m unittest discover -s tests -v` (100 tests). Coverage:

- **Arithmetic & widths** (`tests/test_ratio.py`): two's-complement boundaries
  (`0`, `±2^(k−1)`, `127/128/…`), reduction-before-width, sign normalisation,
  every rounding mode on positive and negative ties, quanta, and rejection of
  floats/bools.
- **Enumeration & planning** (`tests/test_plan.py`): Catalan tree counts
  (1, 1, 3, 15, 105), adjacency, per-depth budgets, cheapest-wide selection
  and `None`-forbidden pairings, root-must-be-narrow, reduction avoiding false
  overflow, zero-weight intermediates forcing a different merge order, the
  cancellation-first tie-break, and determinism.
- **Replay** (`tests/test_replay.py`): exact-vs-reference agreement, wide
  costs, missing-permission and cost-mismatch detection, and tampered plans
  (node value, cost, rounded value) all rejected.
- **Demonstration** (`tests/test_demo.py`): every adjacent tree overflows,
  the crossing tree stays ≤ 8 bits, one branch cancels exactly to `0`, and the
  result matches the arbitrary-precision reference and the single final
  rounding.
- **Randomised cross-checks** (`tests/test_property.py`): for hundreds of
  seeded random groups (2–4 partitions, including negative weights and
  cancelling numerators), the planner's `(cost, wide_transfers)` is compared
  against an independent brute-force oracle over every tree; plans are
  replayed and checked against `reference_aggregate`; deterministic seeds make
  the suite reproducible.

**Undefined groups** are covered by explicit `UndefinedGroup` tests in
`tests/test_plan.py`: empty weights (`empty_weight`) and weights that cancel
to zero (`zero_total_weight`) both return a reason instead of a plan; replay
and `reference_aggregate` reject both with `ReplayError` /
`ZeroWeightReference`.
