# linknegotiate

Pair-training and link-negotiation planner for a two-endpoint copper link
(multi-pair Ethernet cable, or any two-ended bundle of wire pairs).

Given the speed tiers each end supports, the number of pairs each tier needs,
the per-pair margin threshold, what the installation accepts in terms of
pair swapping and polarity, and the per-line training margins measured for
every A-pair / B-pair combination, the planner:

1. selects the **highest common speed tier** for which a feasible wiring
   exists (it drops to lower tiers when a faster one cannot be made to pass);
2. within that tier, maximises the **minimum remaining margin** across all
   enabled pairs (max-min fairness);
3. charges **pairwise crosstalk** between every two simultaneously enabled
   pairs from the margins of both pairs;
4. reports the **A -> B correspondence, the polarity of each pair, and the
   per-pair margin before and after crosstalk**;
5. supports a **retrain** path after a single pair degrades at runtime, with a
   cap on the number of wiring changes and a hard rule that the failed pair
   may not pass by reusing its previous configuration.

The search is exact (branch and bound over pair assignments), not a heuristic.

## Layout

```
go.mod
negotiate.go            implementation (package linknegotiate)
negotiate_test.go       unit, boundary, brute-force cross-check and validation tests
retrain_random_test.go  randomized retrain cross-check against an independent oracle
example_test.go         runnable example of a first negotiation
example_retrain_test.go runnable example of a retrain
bench_test.go           optional benchmarks (not part of the default test run)
```

## Running

Requires Go 1.20+ (verified with Go 1.20.2).

```
go test ./...        # full test suite
go test -race ./...  # with the race detector
go test -cover ./... # statement coverage
go test -bench . -benchtime 3x -run '^$' .   # optional benchmarks
```

All data used by the tests is generated locally (literal fixtures and a seeded
`math/rand`); nothing is downloaded, and no network, credentials or external
services are involved.

## Public API

All symbol names live in package `linknegotiate`.

### Types

```go
type TierSpec struct {
    Name      string   // tier label used in results, e.g. "2.5G"
    Mbps      int      // identifying speed; a tier is common when both ends list it
    Pairs     int      // pairs that must be trained to run the tier
    MinMargin float64  // per-pair margin threshold this end requires
}
```

A tier is **common** when both `EndA` and `EndB` list the same `Mbps`. The
effective requirement of a common tier is the stricter of the two ends: the
larger `Pairs` and the larger `MinMargin`.

```go
type Policy struct {
    AllowPairSwap     bool // false: only a -> a; true: any injective A -> B mapping
    AllowPolarityFlip bool // true: pairs may be polarity-inverted
}
```

```go
type Input struct {
    EndA           []TierSpec
    EndB           []TierSpec
    Margins        [][]float64 // N x N: Margins[a][b], normal polarity; may be negative
    FlippedMargins [][]float64 // optional N x N for flipped polarity; nil => same as Margins
    Crosstalk      [][]float64 // optional N x N symmetric, indexed by A pair; nil => zero
    Policy         Policy
}
```

* `Margins[a][b]` is the margin measured training A-pair `a` against B-pair `b`.
* When both `a` and `b` (as A pairs) are enabled, `Crosstalk[a][b]` (identical
  to `Crosstalk[b][a]`) is subtracted from the margin of `a` **and** of `b`.
  The diagonal is ignored. The matrix must be symmetric and non-negative.
* All matrices must be square and the same size `N`; every value must be finite.
  `Pairs` may exceed `N` in a tier list — such a tier is simply infeasible.
  (Otherwise `Pairs` must be positive.)

```go
type linknegotiate.Link struct {
    APair        int
    BPair        int
    PolarityFlip bool
    RawMargin    float64 // margin for this mapping before crosstalk
    Margin       float64 // remaining margin after pairwise crosstalk
}

type Result struct {
    Speed     string  // selected tier name
    Mbps      int     // selected tier speed
    Pairs     int     // number of enabled pairs
    Threshold float64 // effective per-pair margin threshold
    Links     []Link  // enabled pairs, sorted by APair ascending
    MinMargin float64 // smallest Margin among Links
    Changes   int     // wiring changes versus the previous result (retrain only)
}
```

```go
type RetrainOptions struct {
    MaxChanges    int // max changed pairs; -1 = unlimited
    DegradedAPair int // A-side index of the failed pair, or -1
}
```

A "change" is counted per A-side pair: a newly enabled pair, a dropped pair, or
a pair whose (B pair, polarity) differs from the previous result each cost one.

### Functions

```go
func Negotiate(in Input) (*Result, error)
func Retrain(in Input, prev *Result, opts RetrainOptions) (*Result, error)
```

`Negotiate` is a first negotiation: no previous wiring, no change budget, no
degraded pair. `Retrain` re-negotiates from the previous result and additionally
honours the change budget and the degraded-pair rule.

Semantics in both paths:

* candidate pairs are the A/B pair assignments permitted by `Policy`;
* a wiring is feasible only if **every enabled pair** has `Margin >= Threshold`
  (inclusive, with a `1e-9` tolerance);
* among feasible wirings of the selected tier, the one with the largest
  `MinMargin` wins;
* ties are broken deterministically: fewer changes, then fewer polarity flips,
  then lexicographically smaller (APair, BPair, polarity) ordering.

`Retrain` additionally:

* rejects any wiring that exceeds `MaxChanges`;
* if `DegradedAPair` was previously enabled, forbids reusing its previous
  (B pair, polarity), so it must be remapped, polarity-flipped, or dropped;
* may fall back to a lower speed tier (including fewer pairs) to satisfy all of
  the above.

### Errors

Use `errors.Is`:

* `ErrInvalidInput` — malformed matrices, tiers lists, options or previous result;
* `ErrNoCommonTier` — the two ends share no `Mbps` value;
* `ErrNoFeasible` — a common tier exists but no wiring satisfies the
  thresholds (and, for `Retrain`, the change budget / degraded-pair rule). The
  message lists why each common tier failed.

## Verifying scope

The suite covers:

* normal negotiation: highest feasible tier selection, falling back a tier when
  crosstalk breaks the faster one, stricter end wins, exact-threshold pass;
* boundary cases: single pair, threshold exactly met, negative margins,
  tiers requiring more pairs than the cable has, crosstalk that only affects
  some pairs, crosstalk diagonal ignored, identity-only policy still choosing
  which pairs to train;
* acceptable polarity flip and pair swap, and refusal when disallowed;
* 250 seeded random cases cross-checked against an exhaustive brute-force
  oracle for `Negotiate`;
* retrain: budget blocking a necessary rewire, remapping the degraded pair,
  flipping the degraded pair's polarity, refusing stale reuse of the degraded
  pair, preferring fewer changes on a tie, dropping a tier, enabling a
  previously unused pair, and unlimited-budget no-op reuse;
* 200 seeded random retrain cases cross-checked against an independent
  exhaustive oracle that applies the budget and degraded-pair rules at the
  leaves;
* input validation for ragged/NaN/Inf matrices, asymmetric or negative
  crosstalk, duplicate `Mbps`, empty tier lists, zero pairs, and malformed
  previous results.

Known limits: the optimizer is exact, so run time grows combinatorially with
`N` and `Pairs`. The supplied benchmark shows the common 4-pair case is
sub-millisecond, 8 pairs (selecting 4) about 1 ms, and an exhaustive 8-of-8
search about 75 ms on the development machine. Inputs well beyond a cable's
practical pair count would need heuristics, which are out of scope here.

No claim in this README is made without a matching executed test or example;
run `go test ./...` to reproduce the results above.
