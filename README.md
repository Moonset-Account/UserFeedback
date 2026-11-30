# privacy_accounting

Exact probability accounting for a batched, masked, stop-decided Boolean report
channel. All probabilities are exact `fractions.Fraction` values; the module
never draws randomness and never uses floating point.

## Model

A device holds one Boolean attribute. The analyst compares two original values
(`Hypotheses.first`, default `False`, and `Hypotheses.second`, default `True`).
A public report passes through three layers:

1. **Batch memory (masked mapping).** Each batch draws one random permutation
   from value bit to report symbol, remembers it for every send of that batch,
   and never reveals it. `MappingPrior(direct)` is the exact probability of
   `DIRECT = (0, 1)` (`False -> 0`, `True -> 1`); `SWAPPED = (1, 0)` takes the
   rest. Every visible probability sums exactly over both hidden mappings.
2. **Per-send perturbation.** One send emits `mapping(value) XOR e`, where
   `e = 1` with probability `flip` and `e = 0` otherwise. `flip` is an exact
   fraction shared by all sends.
3. **Sampling rule.** After a public answer the device continues with
   probability `continue_after_zero` or `continue_after_one` for answers `0`
   and `1`, otherwise it stops. The default is the deterministic rule "keep
   polling on `0`, stop on `1`". Ten reports (`MAX_SAMPLES`) is the cap, and
   reaching it also ends the record.

A **visible record** is a tuple of report symbols `0/1` ending with the visible
`STOP` marker. The stop is part of the outcome: a structurally valid record whose
stop the rule forbids has probability exactly zero. Structural errors (missing or
duplicated stop, more than ten reports, a symbol outside `{0, 1}`) raise
`ValueError`.

A **reset** clears the remembered mapping of exactly one named batch. In
`ledger_probability`, each maximal run of sends in a batch between resets shares
one hidden mapping (so those sends are correlated); a reset closes the run and
the next send redraws. Other batches are untouched.

## Public API

Model types: `Hypotheses`, `MappingPrior`, `SamplingRule`, `Protocol`,
`ReportSpec`.

| Function | Purpose |
| --- | --- |
| `visible_probability(record, value, protocol)` | Exact `P(record \| value)`, marginalising the hidden mapping. |
| `record_symbols_probability(symbols, value, prior, flip)` | Exact probability of the report body, ignoring the sampling rule. |
| `likelihood_ratio(record, protocol)` | `P(record \| second) / P(record \| first)`; raises `UnreachableRecord` if both sides are zero and `UndefinedRatio` if exactly one side is zero. |
| `classify_visible(record, protocol)` | Labels a record `reachable`, `one_side_zero`, or `unreachable`. |
| `visible_records(protocol)` | All 2046 records of one to ten reports. |
| `max_likelihood_ratio(protocol)` | Best ratio in each direction (`second_over_first`, `first_over_second`) plus the one-sided and both-unreachable buckets. Infinite ratios are flagged `"infinite": True` with `"ratio": None`. |
| `enumerate_hidden_states(symbols, value, protocol)` | Analytic marginal versus enumeration over mapping + per-send flip coins. |
| `reuse_three_check(symbols, value, protocol)` | The same check for exactly three sends of one reused mapping. |
| `ledger_probability(events, value, protocol, initial=None)` | Exact probability of a cross-batch `Send`/`Reset` stream. |
| `Send(batch, symbol)`, `Reset(batch)` | Ledger events. |
| `check_probability(value, name)` | Coerce/validate an exact probability in `[0, 1]`. |

Constants: `STOP`, `MAX_SAMPLES`, `DIRECT`, `SWAPPED`, `MAPPINGS`.

All probability inputs must be `Fraction` (or integer/string that convert
exactly); booleans and floats are rejected with `TypeError`.

## Run

```sh
python3 -m unittest discover -s tests -v
```

Requires Python 3.11.6; standard library only.

## Verification scope

The suite (51 tests) checks:

- **Hand derivations.** Single-report probabilities such as
  `P(1 | first) = 3/10` and `P(1 | second) = 7/10` for prior `3/4`, flip `1/10`;
  a three-send body `63/1000`; the ratio `7/3`.
- **Independent enumeration.** `visible_probability` is compared against a
  brute-force enumeration of mapping plus flip coins across four parameter sets
  and all records up to five reports.
- **Normalisation.** All-record sums equal exactly 1 under deterministic,
  capped, and both-extreme parameter regimes.
- **Stop semantics.** The marker is a real outcome: rules that stop on the
  opposite answer make the same symbols dead, and dropping the marker is a
  structural error.
- **Zero distinctions.** One-side-zero raises `UndefinedRatio` with the correct
  side/direction; both-zero raises `UnreachableRecord`; the classifier and the
  search keep the two buckets separate.
- **Search.** The scan covers one to ten reports (2046 records), matches an
  independent brute scan, reports infinite ratios for impossible-on-one-side
  records, and applies a deterministic tie rule.
- **Reused choice.** For every symbol triple and both values over five parameter
  sets, the analytic marginal equals enumeration over 16 hidden states; the test
  also shows that reuse produces correlation (`P(000) = 1/2`, not `1/8`).
- **Reset isolation.** A reset renews only the named batch; the multi-batch
  ledger matches hand products and direct record probabilities.
- **Validation and exactness.** Float/bool/out-of-range inputs rejected; results
  remain exact `Fraction`s with no floating-point drift.

Scope limits: the search assumes a single-batch `Protocol`; the ledger handles
multiple named batches with resets but does not combine the sampling rule with
cross-batch resets. Probability models chosen for the channel (default sampling
rule, mapping prior, ten-sample cap) are assumptions stated above, not claims
about any specific deployed system.
