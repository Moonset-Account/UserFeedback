# forensic_origin

Exact Bayesian evidence for the question: *do the specified segments of a
synthetic recording support a shared source?*

The module compares two models:

- **H_shared** — one candidate source is drawn once (prior `pi_s`) and supplies
  every specified segment;
- **H_independent** — every specified segment draws its own source
  independently from the same prior.

Both models respect the device behaviour described in the task: **each
power-on draws exactly one gear level and the whole session shares it**. The
gear is a latent variable marginalised with an exact gear prior unless a
device/gear record fixes it for that session. Segments that belong to the same
session share the gear draw even under H_independent; segments in different
sessions draw gear levels independently.

All evidence probabilities and the Bayes factor are computed with
`fractions.Fraction`; the results are exact and can be compared against a
hand-supplied rational table without tolerance.

## Public API

```python
from forensic_origin import Source, Segment, EvidenceModel, compute_evidence

Source(name, prior, tables)
    # name:    unique candidate name; the literal "unknown" is not special
    # prior:   exact prior probability (int/Fraction/Decimal/rational string/
    #          float read via its shortest decimal form)
    # tables:  {gear: {symbol: probability}}; every row must sum to exactly 1

Segment(segment_id, session_id, observation=None)
    # observation: symbol name, None (reading missing -> sum over all symbols),
    #              or a set/list/frozenset of symbols still possible
    #              (partial reading -> sum over those symbols)

EvidenceModel(sources, segments, gear_prior=None, gear_records=None)
    # gear_prior:   optional {gear: prior}; defaults to uniform over gears.
    #               Every gear used by any source must be present exactly once
    #               and the priors must sum to exactly 1.
    # gear_records: optional {session_id: gear}; a recorded session uses that
    #               gear with probability 1, all others use gear_prior.

EvidenceModel.shared_evidence()       -> Fraction
EvidenceModel.independent_evidence()  -> Fraction
EvidenceModel.result()                -> EvidenceResult(shared, independent, ratio)
EvidenceModel.bayes_factor()          -> Fraction
compute_evidence(...)                 -> EvidenceResult
```

`EvidenceResult` is a frozen dataclass with properties `shared`, `independent`,
`ratio`, `favors_shared`, and methods `as_dict()` and `describe(places=6)`
(decimal rendering is for display only; `ratio`, `shared`, `independent` stay
exact).

Errors: `ValidationError` (subclass of `ForensicOriginError`, itself a
`ValueError`) for malformed/inconsistent input; `ZeroEvidenceError` when the
independent model assigns exactly zero evidence, which makes the ratio
undefined.

### Model equations

For a session with segment observations `o_1..o_k`, gear prior `q(g)`, and a
recorded gear `g*` (using `q` concentrated at `g*` when recorded):

```
shared      = sum_s pi_s * prod_sessions sum_g q(g) prod_i P(o_i | s, g)
independent = prod_sessions sum_g q(g) prod_i sum_s pi_s * P(o_i | s, g)
ratio       = shared / independent
```

A missing reading contributes `sum_symbol P(symbol | s, g)`, which is 1 for a
row that is a complete distribution; a partial reading contributes the sum
over the stated possible symbols. Sources, sessions, gears and symbols are all
validated, including row sums, prior sums, gear coverage and duplicate ids.

## Running the tests

From the repository root, with Python 3.11.6 and no third-party packages:

```sh
python3 -m unittest discover -s tests -v
```

## Verification scope (local synthetic data only)

- `tests/test_evidence_hand.py` — hand-computed exact fractions:
  shared `7/32` vs independent `15/64` (ratio `14/15`) for two observations
  from one power-on; shared `15/64` vs independent `1/4` (ratio `15/16`) when
  they come from independent power-ons; source distinction, recorded gear
  equal to a concentrated prior, and the single-source ratio of 1.
- `tests/test_edge_cases.py` — missing readings summing possible symbols
  (including a missing-reading factor of exactly 1 and partial symbol sets),
  an explicit `unknown` candidate with its own prior and tables, per-session
  gear records, gear prior validation, zero evidence error, and input
  validation failures.
- `tests/test_brute_force.py` — an independent enumeration oracle that
  explicitly sums every source draw and gear assignment; checked on fixed
  models plus 60 seeded random models (multi-session, missing readings,
  non-uniform gear priors, recorded gears). Random trials where independent
  evidence is zero are skipped because the ratio is undefined (covered by
  the dedicated error test).
- Exactness: every assertion compares `Fraction` values, never floats.
  Float inputs are accepted but converted through their shortest decimal
  representation (e.g. `0.2` becomes `1/5`), so tables such as
  `0.2 + 0.8` sum exactly to 1.

Not covered / out of scope: audio feature extraction, empirical estimation of
priors or symbol tables, numerical underflow, and floating-point comparison.
No network access or external targets are used; all data in tests is
synthetic.
