"""Aggregate per-site worst-case counts and pick a threshold pair.

For one candidate ``(accept_at, reject_below)`` pair and one site:

* ``false_accepts`` — impostor trials whose first reading can reach the
  accept line;
* ``false_rejects`` — genuine trials that can end up rejected;
* ``manual_reviews`` — trials that can end up routed to manual review.

All three are worst-case over the admissible readings and the per-trial
device bias, and trials are independent, so the counts are plain sums of
per-trial reachability indicators (see :mod:`threshold_acceptance.reachability`).

Selection rule:

1. Keep the pairs for which *every* site's ``false_accepts`` is within that
   site's own ``max_false_accepts`` (a per-site rule, not a pooled average).
2. Among them minimise the largest per-site ``manual_reviews`` (again a
   maximum across sites, not an average).
3. Break ties by the order of the given threshold table (first entry wins).

``solve`` also returns a witness — one concrete ``(raw readings, bias)`` per
trial — whose realised per-site manual-review counts equal the worst-case
counts, so the witness achieves the selected optimum value.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

from .errors import ThresholdError, ThresholdSolveError
from .model import (
    Decision,
    Site,
    Thresholds,
    ThresholdEntry,
    Trial,
    coerce_thresholds,
    require_int,
)
from .reachability import achievable_outcomes, witness_readings


# ---------------------------------------------------------------------------
# Result records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SiteStats:
    """Worst-case counts for one site under one threshold pair."""

    name: str
    false_accepts: int
    false_rejects: int
    manual_reviews: int
    max_false_accepts: int

    @property
    def within_false_accept_cap(self) -> bool:
        return self.false_accepts <= self.max_false_accepts

    @property
    def false_accept_headroom(self) -> int:
        """How many more false accepts this site could take before crossing."""

        return self.max_false_accepts - self.false_accepts


@dataclass(frozen=True)
class CandidateResult:
    """Evaluation of one threshold pair across all sites."""

    index: int
    thresholds: Thresholds
    sites: tuple[SiteStats, ...]

    @property
    def feasible(self) -> bool:
        return all(site.within_false_accept_cap for site in self.sites)

    @property
    def sites_over_cap(self) -> tuple[SiteStats, ...]:
        """Sites whose worst-case false accepts exceed their own cap."""

        return tuple(
            site for site in self.sites if not site.within_false_accept_cap
        )

    @property
    def max_manual_reviews(self) -> int:
        """Largest per-site manual-review count (0 when there are no sites)."""

        return max((site.manual_reviews for site in self.sites), default=0)

    @property
    def mean_manual_reviews(self) -> float:
        """Mean per-site manual-review count (0.0 when there are no sites)."""

        if not self.sites:
            return 0.0
        return sum(site.manual_reviews for site in self.sites) / len(self.sites)

    @property
    def pooled_false_accepts(self) -> int:
        """Total false accepts across every site (diagnostic only)."""

        return sum(site.false_accepts for site in self.sites)

    @property
    def mean_false_accepts(self) -> float:
        """Mean per-site false accepts (0.0 when there are no sites)."""

        if not self.sites:
            return 0.0
        return self.pooled_false_accepts / len(self.sites)

    @property
    def mean_false_accept_cap(self) -> float:
        """Mean per-site false-accept cap (0.0 when there are no sites)."""

        if not self.sites:
            return 0.0
        return sum(site.max_false_accepts for site in self.sites) / len(self.sites)

    @property
    def average_passes_but_site_crosses(self) -> bool:
        """The pooled average would pass while an individual site crosses.

        This is the trap a pooled/averaged rule falls into: the mean false
        accepts stay within the mean cap even though one site exceeds its own
        cap.  Such a pair is infeasible under the per-site rule.
        """

        return (
            bool(self.sites_over_cap)
            and self.mean_false_accepts <= self.mean_false_accept_cap
        )

    def site(self, name: str) -> SiteStats:
        for stats in self.sites:
            if stats.name == name:
                return stats
        raise ThresholdError(f"unknown site: {name!r}")


@dataclass(frozen=True)
class TrialWitness:
    """One concrete realisation of a trial under a threshold pair."""

    trial: Trial
    decision: Decision
    raw_readings: tuple[int, ...]
    bias: int
    effective_readings: tuple[int, ...]


@dataclass(frozen=True)
class Choice:
    """The selected threshold pair plus a witness achieving its objective."""

    index: int
    thresholds: Thresholds
    sites: tuple[SiteStats, ...]
    max_manual_reviews: int
    witness: tuple[TrialWitness, ...]

    @property
    def feasible(self) -> bool:
        return all(site.within_false_accept_cap for site in self.sites)

    def site(self, name: str) -> SiteStats:
        for stats in self.sites:
            if stats.name == name:
                return stats
        raise ThresholdError(f"unknown site: {name!r}")

    def realised_counts(self) -> dict[str, dict[str, int]]:
        """Per-site counts actually produced by ``witness``.

        The ``manual_reviews`` column equals the worst-case column, which is
        what makes the witness achieve the selected optimum.
        """

        counts: dict[str, dict[str, int]] = {
            stats.name: {"false_accepts": 0, "false_rejects": 0, "manual_reviews": 0}
            for stats in self.sites
        }
        for item in self.witness:
            bucket = counts[item.trial.site]
            if item.decision is Decision.ACCEPT and not item.trial.genuine:
                bucket["false_accepts"] += 1
            elif item.decision is Decision.REJECT and item.trial.genuine:
                bucket["false_rejects"] += 1
            elif item.decision is Decision.MANUAL:
                bucket["manual_reviews"] += 1
        return counts

    def realised_max_manual_reviews(self) -> int:
        counts = self.realised_counts()
        return max(
            (counts[site]["manual_reviews"] for site in counts), default=0
        )


@dataclass(frozen=True)
class AverageTrap:
    """A concrete demonstration of the average-vs-single-site trap."""

    candidate: CandidateResult
    crossing_site: SiteStats
    witness: tuple[TrialWitness, ...]

    @property
    def mean_false_accepts(self) -> float:
        return self.candidate.mean_false_accepts

    @property
    def mean_false_accept_cap(self) -> float:
        return self.candidate.mean_false_accept_cap

    def realised_counts(self) -> dict[str, dict[str, int]]:
        """Per-site counts produced by ``witness`` (impostors accepted)."""

        counts: dict[str, dict[str, int]] = {
            stats.name: {"false_accepts": 0, "false_rejects": 0, "manual_reviews": 0}
            for stats in self.candidate.sites
        }
        for item in self.witness:
            bucket = counts[item.trial.site]
            if item.decision is Decision.ACCEPT and not item.trial.genuine:
                bucket["false_accepts"] += 1
            elif item.decision is Decision.REJECT and item.trial.genuine:
                bucket["false_rejects"] += 1
            elif item.decision is Decision.MANUAL:
                bucket["manual_reviews"] += 1
        return counts


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _validate_inputs(
    sites: Sequence[Site],
    trials: Sequence[Trial],
    bias_limit: int,
) -> None:
    require_int(bias_limit, "bias_limit", minimum=0)
    if not sites:
        raise ThresholdError("at least one site is required")
    names = [site.name for site in sites]
    if len(set(names)) != len(names):
        raise ThresholdError("site names must be unique")
    known = set(names)
    for trial in trials:
        if trial.site not in known:
            raise ThresholdError(
                f"trial references unknown site {trial.site!r}; known sites: "
                f"{sorted(known)}"
            )


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def _site_stats(
    site: Site,
    trials: Sequence[Trial],
    thresholds: Thresholds,
    bias_limit: int,
) -> SiteStats:
    false_accepts = false_rejects = manual_reviews = 0
    for trial in trials:
        if trial.site != site.name:
            continue
        outcomes = achievable_outcomes(trial, thresholds, bias_limit)
        if not trial.genuine and Decision.ACCEPT in outcomes:
            false_accepts += 1
        if trial.genuine and Decision.REJECT in outcomes:
            false_rejects += 1
        if Decision.MANUAL in outcomes:
            manual_reviews += 1
    return SiteStats(
        name=site.name,
        false_accepts=false_accepts,
        false_rejects=false_rejects,
        manual_reviews=manual_reviews,
        max_false_accepts=site.max_false_accepts,
    )


def evaluate_pair(
    sites: Sequence[Site],
    trials: Sequence[Trial],
    thresholds: Thresholds | ThresholdEntry,
    bias_limit: int,
    *,
    index: int = 0,
) -> CandidateResult:
    """Worst-case per-site counts for a single threshold pair."""

    _validate_inputs(sites, trials, bias_limit)
    pair = coerce_thresholds(thresholds)
    stats = tuple(_site_stats(site, trials, pair, bias_limit) for site in sites)
    return CandidateResult(index=index, thresholds=pair, sites=stats)


def evaluate_table(
    sites: Sequence[Site],
    trials: Sequence[Trial],
    table: Iterable[ThresholdEntry],
    bias_limit: int,
) -> tuple[CandidateResult, ...]:
    """Worst-case per-site counts for every pair in ``table``.

    Order is preserved; ``CandidateResult.index`` is the table position.
    """

    _validate_inputs(sites, trials, bias_limit)
    entries = list(table)
    if not entries:
        raise ThresholdError("threshold table must not be empty")
    return tuple(
        evaluate_pair(sites, trials, entry, bias_limit, index=index)
        for index, entry in enumerate(entries)
    )


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def _choose(candidates: Sequence[CandidateResult]) -> CandidateResult:
    feasible = [candidate for candidate in candidates if candidate.feasible]
    if not feasible:
        raise ThresholdSolveError(
            "no threshold pair satisfies every site's false-accept cap"
        )
    best = feasible[0]
    for candidate in feasible[1:]:
        if candidate.max_manual_reviews < best.max_manual_reviews:
            best = candidate
        # Equal objective: keep the earlier table entry (strict ``<`` above).
    return best


# ---------------------------------------------------------------------------
# Witness construction
# ---------------------------------------------------------------------------

OutcomePreference = Callable[[Trial], Sequence[Decision]]


def _default_preference(trial: Trial) -> Sequence[Decision]:
    return (Decision.MANUAL, Decision.ACCEPT, Decision.REJECT)


def _false_accept_preference(trial: Trial) -> Sequence[Decision]:
    if not trial.genuine:
        return (Decision.ACCEPT, Decision.MANUAL, Decision.REJECT)
    return (Decision.MANUAL, Decision.REJECT, Decision.ACCEPT)


def _build_witness(
    sites: Sequence[Site],
    trials: Sequence[Trial],
    result: CandidateResult,
    bias_limit: int,
    preference: OutcomePreference,
) -> tuple[TrialWitness, ...]:
    _validate_inputs(sites, trials, bias_limit)
    witness: list[TrialWitness] = []
    for trial in trials:
        outcomes = achievable_outcomes(trial, result.thresholds, bias_limit)
        outcome = None
        for candidate in preference(trial):
            if candidate in outcomes:
                outcome = candidate
                break
        if outcome is None:  # pragma: no cover - reachability guarantees one
            raise ThresholdSolveError(
                f"trial {trial!r} has no achievable outcome under "
                f"{result.thresholds!r}"
            )
        raw, bias, effective = witness_readings(
            trial, outcome, result.thresholds, bias_limit
        )
        witness.append(
            TrialWitness(
                trial=trial,
                decision=outcome,
                raw_readings=raw,
                bias=bias,
                effective_readings=effective,
            )
        )
    return tuple(witness)


def build_witness(
    sites: Sequence[Site],
    trials: Sequence[Trial],
    result: CandidateResult,
    bias_limit: int,
) -> tuple[TrialWitness, ...]:
    """Concrete readings realising the worst-case manual-review counts.

    Every trial that *can* be sent to manual review is steered there, so the
    realised per-site manual counts equal ``result``'s worst-case counts and
    the witness therefore achieves ``result.max_manual_reviews``.
    """

    return _build_witness(sites, trials, result, bias_limit, _default_preference)


def solve(
    sites: Sequence[Site],
    trials: Sequence[Trial],
    table: Iterable[ThresholdEntry],
    bias_limit: int,
) -> Choice:
    """Pick the best feasible threshold pair and attach a witness.

    Raises :class:`ThresholdSolveError` when no table entry is feasible.
    """

    candidates = evaluate_table(sites, trials, table, bias_limit)
    best = _choose(candidates)
    witness = build_witness(sites, trials, best, bias_limit)
    choice = Choice(
        index=best.index,
        thresholds=best.thresholds,
        sites=best.sites,
        max_manual_reviews=best.max_manual_reviews,
        witness=witness,
    )
    # The witness must attain the selected optimum; guard against regressions.
    if choice.realised_max_manual_reviews() != choice.max_manual_reviews:
        raise ThresholdSolveError(  # pragma: no cover - construction invariant
            "witness does not attain the selected manual-review objective"
        )
    return choice


def find_average_trap(
    sites: Sequence[Site],
    trials: Sequence[Trial],
    table: Iterable[ThresholdEntry],
    bias_limit: int,
) -> AverageTrap | None:
    """Return the first table pair (in table order) exhibiting the trap.

    A pair qualifies when its pooled mean false accepts stay within the mean
    cap while at least one individual site crosses its own cap.  The returned
    witness contains concrete readings that realise the over-cap site's false
    accepts, so the discrepancy is demonstrated with actual numbers.
    """

    candidates = evaluate_table(sites, trials, table, bias_limit)
    for candidate in candidates:
        if candidate.average_passes_but_site_crosses:
            crossing = candidate.sites_over_cap[0]
            witness = _build_witness(
                sites,
                trials,
                candidate,
                bias_limit,
                _false_accept_preference,
            )
            return AverageTrap(
                candidate=candidate,
                crossing_site=crossing,
                witness=witness,
            )
    return None
