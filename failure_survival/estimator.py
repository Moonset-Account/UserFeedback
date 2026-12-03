"""Kaplan-Meier estimation over failure-id units with intermittent observation.

Each :class:`~failure_survival.model.Failure` is one unit of the risk set,
regardless of how many observation sources contributed to it.  Textbooks
assume continuous observation; here observation may begin late, stop early,
resume, or leave a gap in which the failure recovered.  The estimator asks a
narrow, explicitly defined question at every *observed exact recovery minute*
``t``:

    N(t) = number of failures that are both
           (a) still unresolved just before ``t``, and
           (b) under observation during minute ``t``.
    d(t) = number of those whose recovery was exactly observed at ``t``.

The survival step is ``S(t) = S(t-) * (1 - d(t) / N(t))``, stored as an
:class:`fractions.Fraction` so the curve is exact for integer inputs.

Removal semantics: a failure leaves the risk set only *after* the update at
the minute it stops being usable.  A source that stops observing at minute
``c`` keeps the failure at risk at ``c``; an interval-censored failure
(found already recovered when a source re-attached) stays at risk through the
last minute at which it was actually seen unresolved.

Recoveries that fall inside an unobserved gap are returned in
``interval_censored`` and never appear as a step's exact recovery.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Sequence

from .model import DataError, Failure, Observation, as_failures

Span = tuple[int, int]


def merge_spans(observations: Sequence[Observation]) -> tuple[Span, ...]:
    """Union of source coverage, merging overlapping *and* touching spans.

    Minutes are atomic, so ``[0, 4]`` and ``[5, 9]`` leave no unobserved
    minute between them and merge into ``[0, 9]``.
    """

    spans = sorted((obs.start, obs.end) for obs in observations)
    merged: list[Span] = []
    for start, end in spans:
        if merged and start <= merged[-1][1] + 1:
            prev_start, prev_end = merged[-1]
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def gaps_in(spans: Sequence[Span]) -> tuple[Span, ...]:
    """Unobserved inclusive minute ranges between consecutive coverage spans."""

    return tuple(
        (prev[1] + 1, nxt[0] - 1)
        for prev, nxt in zip(spans, spans[1:])
        if nxt[0] > prev[1] + 1
    )


def _covered(spans: Sequence[Span], minute: int) -> bool:
    return any(start <= minute <= end for start, end in spans)


@dataclass(frozen=True)
class FailureRecord:
    """Reconciled per-failure state used by the estimator."""

    failure_id: str
    onset: int
    spans: tuple[Span, ...]
    gaps: tuple[Span, ...]
    kind: str  # "exact" | "interval" | "right_censored"
    event_minute: int | None = None
    interval_lower: int | None = None  # first possible recovery minute
    interval_upper: int | None = None  # last possible recovery minute
    observed_unresolved_until: int | None = None
    censor_minute: int | None = None

    @property
    def risk_until(self) -> int | None:
        """Last minute at which the failure may still count as at risk.

        ``None`` means the failure was never observed unresolved, so it can
        never belong to a risk set.
        """

        if self.kind == "exact":
            return self.event_minute
        if self.kind == "interval":
            return self.observed_unresolved_until
        return self.censor_minute

    def at_risk(self, minute: int) -> bool:
        if self.risk_until is None:
            return False
        return minute <= self.risk_until and _covered(self.spans, minute)


def reconcile(failure: Failure) -> FailureRecord:
    """Classify one failure and validate internal source consistency.

    Only a directly recorded ``recovered_at`` minute yields an exact event.
    A ``found_recovered`` record yields an interval-censored case even when
    the uncertainty collapses to a single integer minute.
    """

    observations = failure.observations
    spans = merge_spans(observations)

    exact_times = {obs.recovered_at for obs in observations if obs.recovered_at is not None}
    if len(exact_times) > 1:
        raise DataError(
            f"故障 {failure.failure_id!r} 的不同观察源报告了互相冲突的恢复时刻："
            f"{sorted(exact_times)}"
        )

    plain = [obs for obs in observations if obs.recovered_at is None and not obs.found_recovered]
    found = [obs for obs in observations if obs.found_recovered]

    if exact_times:
        event_minute = exact_times.pop()
        for obs in plain:
            if obs.end >= event_minute:
                raise DataError(
                    f"故障 {failure.failure_id!r}：观察 [{obs.start}, {obs.end}] 未见恢复，"
                    f"但另一来源报告恢复时刻 {event_minute}，记录矛盾"
                )
        for obs in found:
            if obs.start < event_minute:
                raise DataError(
                    f"故障 {failure.failure_id!r}：来源在 {obs.start} 分钟接入时已发现恢复，"
                    f"却另有来源报告恢复时刻为 {event_minute}，记录矛盾"
                )
        return FailureRecord(
            failure_id=failure.failure_id,
            onset=failure.onset,
            spans=spans,
            gaps=gaps_in(spans),
            kind="exact",
            event_minute=event_minute,
        )

    if found:
        upper = min(obs.start for obs in found)
        if upper <= failure.onset:
            raise DataError(
                f"故障 {failure.failure_id!r}：来源在 {upper} 分钟接入即发现恢复，"
                f"但故障在 {failure.onset} 分钟才发生"
            )
        observed_unresolved_until = max((obs.end for obs in plain), default=None)
        if observed_unresolved_until is not None and observed_unresolved_until >= upper:
            raise DataError(
                f"故障 {failure.failure_id!r}：来源观察到 {observed_unresolved_until} 分钟仍未恢复，"
                f"但另一来源在 {upper} 分钟接入时已发现恢复，记录矛盾"
            )
        lower_bound = (
            observed_unresolved_until
            if observed_unresolved_until is not None
            else failure.onset
        )
        return FailureRecord(
            failure_id=failure.failure_id,
            onset=failure.onset,
            spans=spans,
            gaps=gaps_in(spans),
            kind="interval",
            interval_lower=lower_bound + 1,
            interval_upper=upper,
            observed_unresolved_until=lower_bound,
        )

    censor_minute = spans[-1][1]
    return FailureRecord(
        failure_id=failure.failure_id,
        onset=failure.onset,
        spans=spans,
        gaps=gaps_in(spans),
        kind="right_censored",
        censor_minute=censor_minute,
    )


@dataclass(frozen=True)
class Step:
    """One Kaplan-Meier update, at an exactly observed recovery minute."""

    minute: int
    at_risk: tuple[str, ...]
    recovered: tuple[str, ...]
    survival: Fraction

    @property
    def at_risk_count(self) -> int:
        return len(self.at_risk)

    @property
    def recovered_count(self) -> int:
        return len(self.recovered)

    @property
    def fraction_removed(self) -> Fraction:
        if not self.at_risk:
            raise DataError("风险集为空时不可能发生恢复")
        return Fraction(self.recovered_count, self.at_risk_count)

    @property
    def survival_text(self) -> str:
        return f"{self.survival.numerator}/{self.survival.denominator}"


@dataclass(frozen=True)
class IntervalCensoredCase:
    """A recovery known only to lie within ``[lower, upper]`` integer minutes."""

    failure_id: str
    lower: int
    upper: int
    observed_unresolved_until: int
    source_attach_minute: int

    @property
    def width(self) -> int:
        return self.upper - self.lower + 1


@dataclass(frozen=True)
class RightCensoredCase:
    failure_id: str
    last_observed_minute: int


@dataclass(frozen=True)
class SurvivalResult:
    """Exact-fraction Kaplan-Meier curve plus per-failure classification."""

    records: tuple[FailureRecord, ...]
    steps: tuple[Step, ...]
    interval_censored: tuple[IntervalCensoredCase, ...]
    right_censored: tuple[RightCensoredCase, ...]

    def survival_at(self, minute: int) -> Fraction:
        """Estimated ``P(T > minute)``; events at ``minute`` are included."""

        if isinstance(minute, bool) or not isinstance(minute, int):
            raise DataError(f"minute 必须是整数分钟，收到 {minute!r}")
        if minute < 0:
            raise DataError(f"minute 不能为负，收到 {minute}")
        survival = Fraction(1, 1)
        for step in self.steps:
            if step.minute <= minute:
                survival = step.survival
            else:
                break
        return survival

    def recovery_probability(self, duration: int) -> Fraction:
        """Estimated ``P(T <= duration)``: recovered within ``duration`` minutes."""

        return Fraction(1, 1) - self.survival_at(duration)

    def survival_points(self) -> tuple[tuple[int, Fraction], ...]:
        return tuple((step.minute, step.survival) for step in self.steps)

    def step_at(self, minute: int) -> Step:
        for step in self.steps:
            if step.minute == minute:
                return step
        raise KeyError(f"{minute} 分钟没有确切恢复事件")


def fit(failures: Iterable[Failure]) -> SurvivalResult:
    """Build the survival curve over failure ids.

    Every failure contributes exactly one risk-set membership at each
    evaluated minute, no matter how many overlapping sources observed it.
    """

    items = as_failures(failures)
    records = tuple(reconcile(failure) for failure in items)

    event_minutes = sorted(
        {record.event_minute for record in records if record.kind == "exact"}
    )

    steps: list[Step] = []
    survival = Fraction(1, 1)
    for minute in event_minutes:
        at_risk = tuple(
            sorted(record.failure_id for record in records if record.at_risk(minute))
        )
        recovered = tuple(
            sorted(
                record.failure_id
                for record in records
                if record.kind == "exact" and record.event_minute == minute
            )
        )
        missing = set(recovered) - set(at_risk)
        if missing:  # pragma: no cover - reconcile() makes this unreachable
            raise DataError(f"恢复事件 {sorted(missing)} 不在 {minute} 分钟的风险集中")
        denominator = len(at_risk)
        if denominator == 0:  # pragma: no cover - defensive
            raise DataError(f"{minute} 分钟的风险集为空，无法更新生存曲线")
        survival = survival * (denominator - len(recovered)) / denominator
        steps.append(
            Step(
                minute=minute,
                at_risk=at_risk,
                recovered=recovered,
                survival=survival,
            )
        )

    interval_cases = tuple(
        IntervalCensoredCase(
            failure_id=record.failure_id,
            lower=record.interval_lower,  # type: ignore[arg-type]
            upper=record.interval_upper,  # type: ignore[arg-type]
            observed_unresolved_until=record.observed_unresolved_until,  # type: ignore[arg-type]
            source_attach_minute=record.interval_upper,  # type: ignore[arg-type]
        )
        for record in records
        if record.kind == "interval"
    )
    right_cases = tuple(
        RightCensoredCase(
            failure_id=record.failure_id,
            last_observed_minute=record.censor_minute,  # type: ignore[arg-type]
        )
        for record in records
        if record.kind == "right_censored"
    )

    return SurvivalResult(
        records=records,
        steps=tuple(steps),
        interval_censored=interval_cases,
        right_censored=right_cases,
    )


build_survival_curve = fit
