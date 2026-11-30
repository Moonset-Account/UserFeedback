"""Capacity-bound analysis: replay, then exact Fréchet-style bounds.

The unknowns are the scenario probabilities ``p_0 .. p_n`` (``p_0`` is the
implicit no-failure baseline carrying the residual probability).  Every
observation is a pair of linear constraints on those probabilities, so the
set of compatible distributions is a polytope and the best/worst success
rate is attained at a vertex — found exactly with rational simplex.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .models import Observation, Request, Scenario
from .replay import ScenarioReplay, replay
from .simplex import INFEASIBLE, OPTIMAL, maximize

MAX_SCENARIOS = 8


@dataclass(frozen=True)
class BoundCertificate:
    """One end of the success-rate range plus a probability table attaining it.

    ``probabilities`` is a tuple of ``(scenario_name, probability)`` pairs,
    baseline first, covering every scenario (zeros included).
    """

    success_rate: Fraction
    probabilities: tuple

    def as_dict(self) -> dict:
        return dict(self.probabilities)


@dataclass(frozen=True)
class AnalysisResult:
    """Result of :func:`analyze`.

    When ``feasible`` is False, ``lower``/``upper`` are None and
    ``conflicts`` holds a minimal set of mutually incompatible observations
    (removing any one of them makes the remainder compatible), which the
    capacity team can re-verify by feeding it back into :func:`analyze`.
    """

    feasible: bool
    replay: tuple  # tuple[ScenarioReplay, ...], baseline first
    lower: BoundCertificate | None
    upper: BoundCertificate | None
    conflicts: tuple  # tuple[Observation, ...], empty when feasible


def _validate(baseline, scenarios, requests, observations):
    if not isinstance(baseline, Scenario):
        raise TypeError("baseline must be a Scenario")
    if baseline.failed_domains:
        raise ValueError("baseline scenario must have no failed domains")
    if len(scenarios) > MAX_SCENARIOS:
        raise ValueError(
            f"at most {MAX_SCENARIOS} joint failure scenarios are supported"
        )
    for s in scenarios:
        if not isinstance(s, Scenario):
            raise TypeError("scenarios must be Scenario instances")
    names = [baseline.name] + [s.name for s in scenarios]
    if len(set(names)) != len(names):
        raise ValueError("scenario names must be unique")
    if not requests:
        raise ValueError("at least one request is required")
    for obs in observations:
        if not isinstance(obs, Observation):
            raise TypeError("observations must be Observation instances")


def analyze(baseline, scenarios, requests, observations=()) -> AnalysisResult:
    """Replay every scenario, then bound the overall success rate.

    ``baseline`` is the no-failure scenario (its probability is the residual
    ``1 - sum(p_s)``); ``scenarios`` holds at most 8 joint failure scenarios.
    Returns an :class:`AnalysisResult`.
    """
    scenarios = list(scenarios)
    requests = list(requests)
    observations = list(observations)
    _validate(baseline, scenarios, requests, observations)

    all_scenarios = [baseline, *scenarios]
    replays = tuple(replay(s, requests) for s in all_scenarios)
    total = sum((r.demand for r in requests), Fraction(0))
    weights = [rep.served_volume / total for rep in replays]
    nvars = len(all_scenarios)

    def build_constraints(obs_list):
        A = [[Fraction(1)] * nvars, [Fraction(-1)] * nvars]
        b = [Fraction(1), Fraction(-1)]  # sum(p) == 1
        for obs in obs_list:
            doms = set(obs.domains)
            row = [Fraction(0)]  # baseline never fails a domain
            for s in scenarios:
                row.append(Fraction(1) if doms <= s.failed_domains else Fraction(0))
            A.append(row)
            b.append(obs.upper)
            A.append([-v for v in row])
            b.append(-obs.lower)
        return A, b

    def feasible(obs_list) -> bool:
        A, b = build_constraints(obs_list)
        status, _, _ = maximize([Fraction(0)] * nvars, A, b)
        return status != INFEASIBLE

    if not feasible(observations):
        return AnalysisResult(
            feasible=False,
            replay=replays,
            lower=None,
            upper=None,
            conflicts=_minimal_conflict(observations, feasible),
        )

    A, b = build_constraints(observations)
    status_hi, hi, x_hi = maximize(weights, A, b)
    status_lo, neg_lo, x_lo = maximize([-w for w in weights], A, b)
    # The probability simplex is bounded, so a feasible LP is never unbounded.
    if status_hi != OPTIMAL or status_lo != OPTIMAL:
        raise RuntimeError("internal error: bounded feasible LP not solved")
    names = [s.name for s in all_scenarios]
    return AnalysisResult(
        feasible=True,
        replay=replays,
        lower=BoundCertificate(-neg_lo, tuple(zip(names, x_lo))),
        upper=BoundCertificate(hi, tuple(zip(names, x_hi))),
        conflicts=(),
    )


def _minimal_conflict(observations, feasible):
    """Deletion filter: reduce to an irreducible infeasible subset."""
    current = list(observations)
    i = 0
    while i < len(current):
        trial = current[:i] + current[i + 1 :]
        if not feasible(trial):
            current = trial
        else:
            i += 1
    return tuple(current)
