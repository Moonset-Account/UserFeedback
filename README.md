# Sharded factorized second-order update

Pure-Python/NumPy reference implementation of a sharded "factorized second-order"
(Adafactor-style) matrix step.  A matrix parameter keeps only two vectors of
second-order statistics:

- `row_state[i]` — exponential mean of the **squared** gradient over the valid entries
  of logical row `i`
- `col_state[j]` — exponential mean of the **squared** gradient over the valid entries
  of logical column `j`

A step consumes rectangular shards that **exactly tile** the logical matrix
(non-uniform widths allowed), each with its own boolean validity mask. Padding
positions (`mask == False`) never participate in sums, counts, averages or
normalization.

## Update rule

For valid entries only:

```
row_sums[i]   = sum of g^2 over valid entries of row i
row_counts[i] = number of valid entries of row i
col_sums[j]   = sum of g^2 over valid entries of col j
col_counts[j] = number of valid entries of col j

# per-logical-row / column mean of squares, merged across shards
mean_row[i] = row_sums[i] / row_counts[i]        (only if row_counts[i] > 0)
mean_col[j] = col_sums[j] / col_counts[j]        (only if col_counts[j] > 0)

new_row[i] = decay * old_row[i] + (1-decay) * mean_row[i]   (valid rows only)
new_col[j] = decay * old_col[j] + (1-decay) * mean_col[j]   (valid cols only)
# fully-masked rows/columns keep their old value unchanged

mean_valid_row_state = unweighted mean of new_row over rows with >=1 valid entry
approx[i, j] = new_row[i] * new_col[j] / mean_valid_row_state
update[i, j] = g[i, j] / sqrt(approx[i, j] + eps)            (valid entries)
update[i, j] = 0                                             (padding)
```

`decay` is the retention factor (`decay=0` uses current shard statistics only,
`decay=1` freezes the state).  `eps` defaults to `1e-30`.

## Public API

Package `factored_optim` (all names re-exported from `factored_optim.adafactor`):

| Name | Purpose |
| --- | --- |
| `Shard(row_start, col_start, grad, mask)` | Rectangular block with offsets and a boolean mask |
| `ShardingSpec(shape, axis, splits)` | Tiling plan; `axis` 0 splits rows, 1 splits columns; `splits` are cumulative boundaries |
| `ShardingSpec.rowwise(shape, widths)` | Build a plan splitting rows into possibly unequal widths |
| `ShardingSpec.columnwise(shape, widths)` | Build a plan splitting columns into possibly unequal widths |
| `make_shards(grad, mask, spec)` | Cut a full gradient/mask into `Shard`s (`mask=None` ⇒ all valid) |
| `sharded_step(shards, row_state, col_state, decay, eps=1e-30)` | One update from shards → `StepResult` |
| `whole_matrix_step(grad, mask, row_state, col_state, decay, eps=1e-30)` | Reference whole-matrix update → `StepResult` |
| `StepResult` | `row_state`, `col_state`, `update`, `approx`, `valid_mask`, `row_sums`, `row_counts`, `col_sums`, `col_counts`, `valid_rows`, `valid_cols`, `mean_valid_row_state` |
| `Checkpoint` | Global `row_state`, `col_state`, `decay`, `step`, optional `sharding` |
| `init_checkpoint(shape, decay=0.9, fill=0.0, sharding=None)` | Fresh checkpoint |
| `step_from_checkpoint(checkpoint, shards, eps=1e-30)` | Advance one step → `(new_checkpoint, StepResult)` |
| `convert_checkpoint(checkpoint, spec)` | Re-plan for a different sharding axis/widths; state preserved exactly |
| `checkpoint_to_dict` / `checkpoint_from_dict` | JSON-friendly serialization round trip |

Inputs are validated: shards must exactly tile the logical matrix with no overlap,
masks must be boolean and shape-matched, shard gradients 2-D and finite on valid
entries, states 1-D/non-negative/finite, `decay ∈ [0, 1]`, `eps ≥ 0`.

## Running the tests

```
python3 -m unittest discover -s tests -v
```

Requires Python 3.11 and NumPy. No network access, no third-party installs.

## Verified scope

All checks use synthetic inputs and are executed locally. `tests/test_adafactor.py`
(25 tests) asserts:

- a single shard reproduces `whole_matrix_step` exactly;
- unequal-width row shards and column shards both match the whole-matrix
- update element-wise (state, `approx`, `update`, counts);
- a hand-written independent reference agrees;
- equal-shape and unequal-shape shardings of the same matrix agree;
- a split axis different from the matrix axis reproduces whole-matrix results;
- padding (including a `1e6` sentinel under `mask=False`) leaves statistics
  unchanged and produces a zero update;
- fully-masked rows/columns keep old state, are excluded from the normalizer,
  and yield zero updates; an all-padding matrix yields no NaNs;
- `step_from_checkpoint` increments `step`, preserves decay, and `decay=1`
  freezes / `decay=0` uses current means;
- `convert_checkpoint` preserves state and step counter, rejects shape
  mismatch, and a converted checkpoint reproduces the same next step;
- checkpoint dict serialization round-trips through JSON;
- interleaved row/column shard runs and single-row/single-column shards match;
- invalid tilings, mask mismatches, non-boolean masks, bad decay/eps and
  negative/ill-sized states are rejected.

Additional randomized sweep (400 trials, both axes, matrices up to 14×14, random
padding, decay, eps): 800 sharded-vs-whole comparisons, 0 mismatches. A
multi-step run and a mid-run row→column axis handoff also matched the whole-matrix
baseline. These sweeps were run as ad-hoc scripts in the session, not committed.
