"""Input model for per-failure observation records.

Time is measured in whole minutes from a common origin.  A failure has an
onset minute and one or more observation records contributed by independent
sources.  Observation coverage is inclusive on both ends: an observation
``Observation(start=3, end=7)`` covers minutes 3, 4, 5, 6 and 7.

A source may:

* attach after the failure began (delayed entry),
* leave before the failure recovered (right censoring),
* re-attach later to the same failure id (the records stay on one Failure),
* attach and find that the failure had already recovered during an
  unobserved gap (interval censoring), or
* see the exact minute at which the failure recovered.

Overlapping or adjacent coverage records of the same failure are merged into
one continuous coverage span.  Because the unit is an integer minute, two
spans that touch (``end + 1 == next start``) leave no unobserved minute and
are merged as well.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


class DataError(ValueError):
    """Raised when failure records are malformed or mutually inconsistent."""


def _require_minute(value: object, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DataError(f"{name} 必须是整数分钟，收到 {value!r}")
    if minimum is not None and value < minimum:
        raise DataError(f"{name} 不能小于 {minimum}，收到 {value}")
    return value


@dataclass(frozen=True)
class Observation:
    """One observation session for a failure.

    Attributes
    ----------
    start, end:
        Inclusive coverage span in integer minutes; ``start < end``.
    recovered_at:
        Exact minute at which this source observed the failure recover.
        Must lie inside ``[start, end]``.  Mutually exclusive with
        ``found_recovered``.
    found_recovered:
        The source attached at ``start`` and found the failure already
        recovered.  The recovery therefore happened after the last observed
        unresolved minute and no later than ``start`` (an interval-censored
        observation when no exact recovery time is known elsewhere).
    """

    start: int
    end: int
    recovered_at: int | None = None
    found_recovered: bool = False

    def __post_init__(self) -> None:
        _require_minute(self.start, "start", minimum=0)
        _require_minute(self.end, "end", minimum=0)
        if self.end <= self.start:
            raise DataError(
                f"观察区间必须满足 start < end，收到 [{self.start}, {self.end}]"
            )
        if not isinstance(self.found_recovered, bool):
            raise DataError("found_recovered 必须是布尔值")
        if self.found_recovered and self.recovered_at is not None:
            raise DataError("同一观察记录不能同时给出 recovered_at 与 found_recovered")
        if self.recovered_at is not None:
            _require_minute(self.recovered_at, "recovered_at", minimum=0)
            if not (self.start <= self.recovered_at <= self.end):
                raise DataError(
                    "recovered_at 必须落在该观察的覆盖区间 "
                    f"[{self.start}, {self.end}] 内，收到 {self.recovered_at}"
                )


@dataclass(frozen=True)
class Failure:
    """A single failure and every observation source attached to it.

    ``onset`` is the failure start minute.  No observation may start before
    it.  The recovery outcome is derived from the observation records:

    * one exact ``recovered_at`` minute (duplicates from several sources are
      allowed and must agree) -> exact recovery event,
    * otherwise a ``found_recovered`` record -> interval-censored recovery
      (reported separately, never counted as an exact event),
    * otherwise -> right-censored at the end of the last coverage span.
    """

    failure_id: str
    onset: int
    observations: tuple[Observation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.failure_id, str) or not self.failure_id.strip():
            raise DataError("failure_id 必须是非空字符串")
        _require_minute(self.onset, "onset", minimum=0)
        try:
            observations = tuple(self.observations)
        except TypeError as exc:  # pragma: no cover - defensive
            raise DataError("observations 必须是 Observation 序列") from exc
        if not observations:
            raise DataError(f"故障 {self.failure_id!r} 没有任何观察记录")
        for observation in observations:
            if not isinstance(observation, Observation):
                raise DataError("observations 只能包含 Observation 实例")
            if observation.start < self.onset:
                raise DataError(
                    f"故障 {self.failure_id!r} 的观察在其开始前接入："
                    f"onset={self.onset}, start={observation.start}"
                )
        object.__setattr__(self, "observations", observations)


def as_failures(items: Iterable[Failure]) -> list[Failure]:
    """Materialise an iterable of failures and reject duplicate ids."""

    failures = list(items)
    seen: set[str] = set()
    for failure in failures:
        if not isinstance(failure, Failure):
            raise DataError("输入只能包含 Failure 实例")
        if failure.failure_id in seen:
            raise DataError(f"故障编号重复：{failure.failure_id!r}")
        seen.add(failure.failure_id)
    return failures
