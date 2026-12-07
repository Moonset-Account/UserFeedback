# mdinterval — whole-month + whole-day interval column

A small Go 1.20 package implementing an interval column for an embedded
database. An interval is a pair `(Months, Days)` of whole calendar months and
whole days. Intervals are compared over a caller-supplied range of legal
Gregorian start dates, and a query operator returns the minimal (non-dominated)
row set for that range.

Everything here is offline and self-contained: standard library only, no
network, no generated exploit data, no external services. Tests use synthetic
dates and intervals.

## Semantics

Applying an interval `I = (M, D)` to a start date `s`:

```go
endpoint := s.AddMonthsClamped(M).AddDays(D)
```

1. Move by `M` whole calendar months first. If the target month is shorter than
   the start day-of-month, the day is clamped to the target month's last day
   (2023-01-31 + 1 month = 2023-02-28; 2024-01-31 + 1 month = 2024-02-29;
   2023-03-31 + 1 month = 2023-04-30).
2. Then add `D` whole days.

Months are real calendar months. No month is ever assumed to have a fixed
number of days; February is 28 or 29 depending on the leap rule, and crossing a
leap year is handled by the day-number arithmetic.

### Comparison over a start-date range

`CompareIntervals(range, A, B)` returns one of four relations:

| Relation | Meaning |
| --- | --- |
| `RelationDominates` | A's endpoint is `<=` B's endpoint for **every** start date in the range, and `<` for at least one. |
| `RelationEqual` | A's endpoint equals B's for every start date in the range. |
| `RelationDominated` | The strict reverse of `RelationDominates`. |
| `RelationIncomparable` | Some start date has A `<` B and another has A `>` B. |

For incomparable pairs the result carries `WitnessLess` and `WitnessGreater`,
the concrete in-range start dates where A ends earlier and later than B. For
dominance it also carries `WitnessEqual` whenever A merely ties B on some
starts (non-strict dominance). Every witness is validated to lie inside the
query range and to satisfy the claimed ordering.

Two intervals can be `RelationEqual` over a narrow range yet `RelationIncomparable`
over a wider one — equality is a property of the range, not only of the pair.
For example `(1 month)` vs `(0 months, 29 days)` is equal over a leap February,
A-dominates over a normal February, and incomparable over a full year.

### Exactness and sampling

The comparison is exact, not heuristic. Internally it evaluates a sufficient
set of start dates instead of literally every day:

- Within one start month, for day-of-month 1..28 the two endpoints move in
  lockstep, so one representative per such month suffices. Days 29, 30 and 31
  are sampled individually because they are the only days that can trigger a
  month-end clamp.
- The Gregorian calendar repeats every 400 years (146097 days), so an interval's
  endpoint shift is periodic with that period. If the range spans a full period,
  one contiguous period is representative; otherwise the range is walked at the
  two granularities above.

The sampling reduction is verified against an exhaustive day-by-day reference
in the tests (see below).

## Minimal-row-set query

`MinimalRows(rows, range)` returns the indices of the non-dominated rows.

- A row `j` is dropped when another row strictly dominates it, or when an
  **earlier-indexed** row is range-equal to it (equality keeps the first).
- The surviving set is guaranteed to be an antichain: no survivor dominates,
  is dominated by, or equals another survivor.

Pipeline:

1. Build `IntervalIndex`, a conservative prefilter keyed on each interval's
   smallest and largest possible day shift (`Interval.Bounds`). It is a
   *prefilter only*: it can offer pairs that do not truly dominate, and it must
   never be used as the final answer.
2. For each row, `IntervalIndex.Candidates` supplies a superset of possible
   dominators.
3. Every candidate pair is re-checked with the exact `CompareIntervals`.
   `QueryStats` records `CandidatePairs`, `VerifiedPairs` (always equal to
   `CandidatePairs`), `DominatingPairs`, and `EqualPairs` so over-admission by
   the prefilter is observable.

The prefilter deliberately orders by minimum shift, never by `Months` alone:
an interval with more months can still land earlier because whole months differ
in length.

## Public API

Calendar:

- `Date{Year, Month, Day}`, `NewDate`, `ParseDate`, `MustParseDate`
- `Date.Validate`, `Date.String`, `Date.Compare`, `Date.AddMonthsClamped`, `Date.AddDays`
- `IsLeapYear`, `DaysInMonth`
- `DateRange{Start, End}`, `NewDateRange`, `DateRange.Validate`, `DateRange.Contains`, `DateRange.Days`, `DateRange.String`
- Bounds: `MinYear = 1`, `MaxYear = 9999` for input dates

Intervals:

- `Interval{Months, Days}`, `NewInterval`, `MustInterval`, `Interval.Validate`
- `Interval.Apply`, `Interval.Bounds`, `Interval.String`
- `Relation` (`RelationEqual`, `RelationDominates`, `RelationDominated`, `RelationIncomparable`)
- `CompareIntervals(range, A, B) (Comparison, error)`; `Comparison` carries
  `Relation`, `Range`, `A`, `B`, `WitnessLess`, `WitnessGreater`, `WitnessEqual`
- `MaxIntervalMonths = 120000`, `MaxIntervalDays = 3660000`

Query:

- `Row{ID, Interval}`, `NewRow`, `MustRow`
- `IntervalIndex`, `NewIntervalIndex`, `IntervalIndex.Candidates`
- `MinimalRows(rows, range) (MinimalResult, error)`; `MinimalResult` carries
  `Indices`, `DominatedBy`, `Stats`
- `QueryStats`, `MinimalResult`

Input dates must lie in `[0001-01-01, 9999-12-31]`; interval arithmetic results
may fall outside that range because only *start dates* are bounded.

## Running

```sh
go test ./...
```

With the race detector:

```sh
go test -race ./...
```

## Verification scope

All tests are local and synthetic (`go test ./...` passes). Coverage:

- **Calendar building blocks**: month-end clamping (including 29/30/31-day
  months and leap/non-leap February), negative month and day moves, crossing a
  leap day, add-days after a clamped month.
- **Fixed-day-model regression**: asserting that the real month lengths are used
  (Feb 2023 = 28-day shift, Mar 2023 = 31-day shift), so a fixed 30-day month
  model would fail.
- **Calendar numbering**: the proleptic Gregorian day number is cross-checked
  against an independent closed-form count for years 1..9999 (including the
  1900 non-leap and 2000 leap century rules) and against Go's `time` package
  inside its non-saturating window. Full spans are walked to confirm contiguous,
  valid round-trips.
- **Comparison correctness**: exhaustive day-by-day brute force over many small
  ranges and 7200+ interval pairs, dense boundary spans around month ends, a
  full 400-year period, a >400-year (600-year) range that exercises period
  truncation, and 200 randomized differential trials.
- **Relation classification**: separate tests for `RelationEqual`,
  `RelationDominates` with a non-strict equality witness, the reverse
  `RelationDominated`, and `RelationIncomparable` with both witnesses; every
  witness is re-evaluated to confirm it produces the stated ordering.
- **Range-restricted equality**: narrow leap-February equality, normal-February
  dominance, and full-year incomparability for the same interval pair.
- **Prefilter soundness**: an explicit test proving the index never omits a true
  dominator, plus a counter-test proving it does over-admit non-dominators and
  that `VerifiedPairs == CandidatePairs` (prefilter hits are re-checked).
- **Minimal-row-set query**: results and every survivor antichain checked
  against brute force, including 60 randomized row collections and a
  natural-language crossover case around leap February.
- **Bounds soundness**: interval shift bounds verified against every start day
  of a full 400-year period for a wide interval set.
- **Error paths**: invalid dates, reversed ranges, out-of-limit intervals and
  rows.
- **Performance sanity**: a 64-row ~6.5-year query completes well under the
  5-second guard, confirming the query does not fall back to a per-day scan.

Not covered here: real database storage/index integration, concurrency across
multiple goroutines sharing mutable state (the package exposes no shared mutable
state), and any external target. These are intentionally out of scope for the
offline requirement.
