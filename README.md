# GPD tail calibration

Inverse survival function for the generalized Pareto distribution (GPD).

Given shape `k`, positive scale `sigma` and the log-survival probability
`log p = ln P(X > x)`, `gpd_tail.tail_threshold` returns the threshold `x`:

```
x = sigma * expm1(-k * log p) / k      (k != 0)
x = -sigma * log p                     (k == 0)
```

## Accuracy and performance

* `expm1` is evaluated directly, so results keep full relative accuracy when
  the shape is exactly zero or close to zero (either sign); no cancellation.
* For `k < 0`, `x` approaches the upper support bound `-sigma / k`.  If the
  exponent saturates so `1 - exp(...)` would round to one, the result is
  pinned a few ulps inside the support, so the returned threshold is always
  in the distribution's support domain.
* Verified against an independent 80-digit `mpmath` oracle and the shipped
  `S13.py` reference fixture: worst relative error observed is ~7e-15
  (tolerance 2e-11) over 40 seeds x 3 tiers.
* Single-threaded runtime is 55-850x faster than the shipped high-precision
  reference (requirement: at least 25x).

## Verification

```
/usr/local/bin/python3 verify.py
```

Runs the unit tests in `tests/` (fixture comparison, oracle sweep, edge
cases, support checks, speed budget) and exits non-zero on failure.

`S13.py` is the shipped reference material and is kept unmodified.
