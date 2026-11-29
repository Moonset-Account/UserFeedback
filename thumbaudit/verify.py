"""Acceptance-level assertions built on top of replay.

``verify`` turns a replayed scenario into pass/fail findings that a CI job can
consume without writing bespoke assertions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .replay import ReplayResult, replay
from .scenario import Scenario

# (cache_id, entry_id, tick, expected_thumbnail_id)
VisibleRequirement = tuple[str, str, int, str]
# (cache_id, entry_id, tick)
HiddenRequirement = tuple[str, str, int]


@dataclass(frozen=True)
class VerificationFailure:
    code: str
    detail: str

    def __str__(self) -> str:  # pragma: no cover - convenience only
        return f"[{self.code}] {self.detail}"


@dataclass(frozen=True)
class VerificationResult:
    scenario_name: str
    failures: tuple[VerificationFailure, ...]
    result: ReplayResult

    @property
    def ok(self) -> bool:
        return not self.failures

    def raise_for_failures(self) -> None:
        if self.failures:
            joined = "\n".join(str(f) for f in self.failures)
            raise AssertionError(f"{len(self.failures)} acceptance failure(s):\n{joined}")


def verify(
    scenario: Scenario,
    *,
    expect_no_leaks: bool = True,
    required_visible: Sequence[VisibleRequirement] = (),
    required_hidden: Sequence[HiddenRequirement] = (),
) -> VerificationResult:
    """Replay ``scenario`` and evaluate acceptance expectations."""
    result = replay(scenario)
    failures: list[VerificationFailure] = []

    if expect_no_leaks:
        for leak in result.leaks:
            failures.append(
                VerificationFailure(
                    "cross_session_leak",
                    f"{leak.cache_id}/{leak.entry_id} shows "
                    f"{leak.thumbnail_id} (from {leak.provenance_session_id}) "
                    f"to {leak.viewer_session_id} at tick {leak.first_tick}",
                )
            )

    index = {
        (o.cache_id, o.entry_id, o.tick): o for o in result.observations
    }

    for cache_id, entry_id, tick, expected in required_visible:
        obs = index.get((cache_id, entry_id, tick))
        if obs is None:
            failures.append(
                VerificationFailure(
                    "missing_observation",
                    f"{cache_id}/{entry_id} is not alive at tick {tick}",
                )
            )
            continue
        if not obs.visible:
            failures.append(
                VerificationFailure(
                    "expected_visible",
                    f"{cache_id}/{entry_id} at tick {tick} is hidden "
                    f"({obs.hidden_reason}); expected visible {expected}",
                )
            )
        elif obs.thumbnail_id != expected:
            failures.append(
                VerificationFailure(
                    "wrong_thumbnail",
                    f"{cache_id}/{entry_id} at tick {tick} shows "
                    f"{obs.thumbnail_id}; expected {expected}",
                )
            )

    for cache_id, entry_id, tick in required_hidden:
        obs = index.get((cache_id, entry_id, tick))
        if obs is None:
            # An entry that no longer exists is hidden by definition.
            continue
        if obs.visible:
            failures.append(
                VerificationFailure(
                    "expected_hidden",
                    f"{cache_id}/{entry_id} at tick {tick} is visible "
                    f"({obs.thumbnail_id}); expected hidden",
                )
            )

    return VerificationResult(
        scenario_name=scenario.name,
        failures=tuple(failures),
        result=result,
    )
