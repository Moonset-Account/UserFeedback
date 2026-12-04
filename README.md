# Sparse-Factor Elimination Planner

A Python 3.11.6 package that plans and executes variable elimination over
sparse key/value factor tables.

Each factor is a sparse table over a finite set of variables. Assignments that
are absent from the table are zero; a zero is never stored. A query keeps a set
of variables; every non-query variable that occurs in some factor is eliminated
by **multiplying all current factors that contain that variable and then summing
the variable out**. The engine performs this on the truly non-zero combinations
the product stream produces, and removes a summed entry the moment it becomes
zero (so negative coefficients can cancel rows out of existence).

The planner searches orders of up to eight eliminable variables, finds one that
(a) respects an optional peak-memory budget and (b) minimises the cumulative
number of non-zero product-stream combinations that participate in the
multiplications. It reports every step's table support sizes and the final
numeric table.

## Public API

```python
from elimplanner import (
    Factor, dense_factor, execute, plan, describe,
    min_fill_order, min_degree_order,
    FactorError, InfeasibleBudget, Plan, StepTrace, MAX_ELIMINABLE,
)
```

### `Factor(scope, entries)`

A sparse factor table.

* `scope` — sequence of distinct variable names.
* `entries` — mapping of assignment tuples (in `scope` order) to non-zero finite
  numbers (`int`, `float`, `fractions.Fraction`). Missing tuples mean zero;
  stored zeros raise `FactorError`. An empty `scope` is a scalar constant, keyed
  by `()` with at most one entry.

The engine normalises a factor's scope into the canonical order given by the
`domains` mapping, so factor scope order does not affect results.

`dense_factor(scope, table)` builds a `Factor` but silently drops zero
entries — convenient when you have a dense table with zeros.

`Factor.rows()` returns the support size (number of stored non-zero rows).

### `execute(domains, factors, query, order) -> Plan`

Runs an explicit elimination order and reports what happened. `order` must be
exactly the non-query variables that occur in the factors (validated strictly).

### `plan(domains, factors, query, peak_budget=None) -> Plan`

Finds the best order. Among orders whose peak memory fits `peak_budget` (unconstrained
when `None`), it minimises total multiplication cost; ties break on lower peak,
then the lexicographically smallest order in canonical variable order. Raises
`InfeasibleBudget` (a `FactorError`) when no order fits the budget. Rejects more
than `MAX_ELIMINABLE` (8) eliminable variables.

### `min_fill_order` / `min_degree_order`

Greedy baselines that look **only at variable counts** (result-scope size and
table counts) and never at row support or coefficient values. They exist so the
tests can show that count-only selection can be beaten (see below).

### `describe(plan) -> str`

Human-readable dump: order, per-step input scopes/rows, joined combinations,
result rows, per-step peak, total cost, peak memory, and the final table values.

### `Plan` / `StepTrace`

`Plan` holds `order`, `steps`, `total_cost`, `peak_rows`, `final_scope`,
`final_rows`, `final_entries` (dict of assignment tuples to values, in
`final_scope` order), and `budget`. Each `StepTrace` holds `variable`,
`input_labels`, `input_scopes`, `input_rows`, `joined_rows`, `result_scope`,
`result_rows`, `peak_rows`, `result_entries`.

`domains` is a mapping variable name → non-empty sequence of distinct domain
values. `factors` is a mapping label → `Factor` or a sequence of `Factor`
(labelled `f0`, `f1`, …). `query` is a sequence of variable names; query
variables absent from every factor are materialised as factor-1 rows in the
final table (the marginal is replicated across their domain).

## Cost and memory model

For one step that eliminates variable `v`:

* **input tables** — every current table whose scope contains `v`. Each such
  table is either an original factor or the marginal produced by an earlier
  step (a "cluster"); its scope is the variables the marginal still depends on.
* **joined rows / total cost** — the number of non-zero combinations of the
  product of all input tables. Each non-zero combination is one row of the
  product stream that participates in the multiplication. Cancellations during
  the *sum* do not create extra product rows, so the intermediate product keeps
  them; they disappear in `result_rows`. Total cost is the sum of `joined_rows`
  over all steps.
* **result rows** — support size of the new table after summing `v` out, with
  zero rows removed immediately.
* **step peak memory** — `sum(input_rows) + result_rows + 1`. All input tables
  and the new result are alive simultaneously; the extra `1` is the staging row
  of the product stream. Peak memory of a plan is the maximum over steps.

## The cancellation counterexample (verified)

Chain factors `ab`, `bc`, `cd` over `{0,1}`, query keeps `a` and `d`:

* `ab = [[1,2],[3,4]]`, `bc = [[1,1],[1,-1]]`, `cd = [[1,-1],[1,1]]`.

Both `min_fill_order` and `min_degree_order` choose `(b, c)`: every candidate
step merges exactly two tables into a two-variable scope, so counts are tied and
the order is broken arbitrarily. But `bc` has cancellation-inducing negative
coefficients:

| order | step 1 result rows | total combinations | peak rows |
|-------|--------------------|--------------------|-----------|
| `b,c` (heuristic) | 4 | 16 | **13** |
| `c,b` (planner) | **2** | 12 | **11** |

Eliminating `c` first sums `bc` with `cd`; negative coefficients cancel two of
the four `(b,d)` rows, so the next step joins only 4 combinations instead of 8.
With a peak budget of 12 the plan succeeds and the heuristic order would exceed
it; with a budget of 10 no order fits. Both orders return the same final table
(`(0,0): 2, (0,1): -4, (1,0): 6, (1,1): -8`). This is exactly why the planner
must account for true non-zero combinations rather than variable counts.

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

`tests/` contains:

* `test_arithmetic.py` — sparse semantics, query semantics, and cross-checks
  against an independent dense enumeration (`tests/support.py` recomputes
  answers from the definition, never reusing engine internals).
* `test_planning.py` — planner vs exhaustive search over all orders (including
  up to eight eliminable variables with 8! brute force), budget feasibility and
  optimality-within-budget, step accounting, the 8-variable limit, and the
  cancellation counterexample.
* `test_validation.py` — factor/domain/query/order/budget validation errors and
  `describe` output.

Randomised cases use a fixed seed for reproducibility. All coefficients are
integers or fractions, so comparisons are exact.

End-to-end demonstration:

```bash
python3 -I scripts/demo.py
```

## Verification scope

Everything above was checked by actually running the suite and the demo on
Python 3.11.6:

* The full suite is 52 tests, all passing.
* Randomised instances (chains, shared-variable diamonds, sparse tables) are
  cross-checked both against brute force over every order and against the
  independent dense enumeration.
* The 8-variable limit is exercised by an 8!-order brute force on two factor
  layouts and a 9-variable rejection case.
* The cancellation counterexample's numbers (16 vs 12 combinations, peak 13 vs
  11, budget 12 fits, budget 10 infeasible) are asserted in
  `test_planning.py::CounterexampleTests`.

Not covered: float inputs beyond the exact-arithmetic test cases (floats are
accepted and arithmetic uses them, but tests use ints/fractions to keep the
comparisons exact); factors with more than 8 eliminable variables (rejected by
design); and a heuristic guarantee — the planner is exact only because it
enumerates all orders of ≤ 8 eliminable variables (at most 8! ≈ 40k orders),
so larger problem sizes are intentionally out of scope.

No network access, external targets, credentials, or third-party dependencies
are involved.
