"""Domain model for the pipeline fault-investigation orchestration library.

The library solves the following problem (see the task statement):

* A release pipeline has at most ``MAX_CONFIGS`` allowed build configurations
  (toolchain switch assignments) that may be scheduled.
* Some switch-value conjunctions are *forbidden combinations* and must never
  be built.
* There are at most ``MAX_CONDITIONS`` candidate fault conditions.  Each
  condition is a conjunction of at most ``MAX_LITERALS`` switch values.  At
  most one condition is active; the other possibility is that everything is
  normal (``NORMAL``).
* Every build returns success or failure.  Exactly one result along an
  investigation may be lost (erased, visibly marked ``LOST``); the lost result
  carries no information about the true outcome.  Once a path has suffered a
  loss, no further loss is assumed on that path.
* Rounds are groups of at most ``slots`` (default 2) builds started together.
  The whole batch for a round is fixed before any result of that round is
  seen.  At most ``max_rounds`` (default 3) rounds are available.
* A slot that runs the same image as its immediately preceding build on that
  slot pays the hot-start time instead of the cold-start time.

All types here are plain dataclasses/enums so that instances are easy to
construct from synthetic data or from a real pipeline configuration file.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping, Sequence

#: Problem envelope from the task statement.
MAX_CONFIGS = 6
MAX_CONDITIONS = 4
MAX_ROUNDS = 3
MAX_SLOTS = 2
MAX_LITERALS = 3

#: Canonical scenario id for the all-normal (no active fault) situation.
NORMAL_ID = "normal"


class BuildStatus(str, Enum):
    """Truthful or observed status of one build result.

    ``SUCCESS`` / ``FAILURE`` are the real build outcomes.  ``LOST`` marks a
    result whose value was erased by the investigation's single allowed loss;
    it is visible to the planner but reveals nothing about the true result.
    """

    SUCCESS = "success"
    FAILURE = "failure"
    LOST = "lost"

    @property
    def is_truthful(self) -> bool:
        return self in (BuildStatus.SUCCESS, BuildStatus.FAILURE)


class Observation(tuple):
    """An observation tuple for one round, aligned with the round's slots.

    Entries are :class:`BuildStatus` or ``None`` for an idle slot.  It is a
    tuple subclass so it is hashable and can be used as a tree-edge key.
    """

    def __new__(cls, entries: Sequence[BuildStatus | None]):
        return super().__new__(cls, tuple(entries))

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return "Observation(" + ", ".join("-" if e is None else e.value for e in self) + ")"

    @property
    def lost_positions(self) -> tuple[int, ...]:
        return tuple(i for i, e in enumerate(self) if e is BuildStatus.LOST)


@dataclass(frozen=True)
class ImageStartTime:
    """Cold and hot start cost (seconds, or any ordered numeric unit)."""

    cold: float
    hot: float

    def __post_init__(self) -> None:
        if self.cold < 0 or self.hot < 0:
            raise ValueError("image start times must be non-negative")
        if self.hot > self.cold:
            raise ValueError(
                f"hot start ({self.hot}) must not be slower than cold start ({self.cold})"
            )


@dataclass(frozen=True)
class BuildConfig:
    """One schedulable build configuration.

    ``values`` maps switch names to their selected values (a full assignment
    over the switches relevant to this investigation).  ``image`` identifies
    the container image whose cold/hot start profile applies.  ``build_time``
    is an optional fixed build/test duration added on top of the image start
    cost; it defaults to zero so that the start-time model in the statement is
    exact.
    """

    id: str
    values: Mapping[str, str]
    image: str
    build_time: float = 0.0
    label: str | None = None

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("BuildConfig.id must be non-empty")
        if not self.image:
            raise ValueError(f"BuildConfig {self.id!r}: image must be non-empty")
        if self.build_time < 0:
            raise ValueError(f"BuildConfig {self.id!r}: build_time must be non-negative")
        # Frozen dataclass with a Mapping: normalise to an immutable dict.
        object.__setattr__(self, "values", dict(self.values))

    @property
    def display(self) -> str:
        return self.label or self.id


@dataclass(frozen=True)
class FaultCondition:
    """A candidate fault condition: a conjunction of at most 3 switch values.

    The condition is *active* in exactly one scenario of the investigation
    (together with the all-normal scenario).  A build configuration exhibits
    the fault (its build fails) iff every literal of this condition is present
    in the configuration's switch assignment.
    """

    id: str
    literals: Mapping[str, str]
    description: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("FaultCondition.id must be non-empty")
        if not 1 <= len(self.literals) <= MAX_LITERALS:
            raise ValueError(
                f"FaultCondition {self.id!r}: must have 1..{MAX_LITERALS} literals, "
                f"got {len(self.literals)}"
            )
        object.__setattr__(self, "literals", dict(self.literals))


@dataclass(frozen=True)
class ForbiddenPattern:
    """A switch-value conjunction describing a combination that must not run.

    The planner's guard rejects any scheduled :class:`BuildConfig` matching a
    forbidden pattern.  Patterns are also used in observability analysis: a
    candidate condition whose matching configurations are all forbidden is
    unobservable through the allowed build set.
    """

    pattern: Mapping[str, str]
    id: str | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        if not self.pattern:
            raise ValueError("ForbiddenPattern.pattern must not be empty")
        object.__setattr__(self, "pattern", dict(self.pattern))

    @property
    def name(self) -> str:
        return self.id or "forbidden:" + ",".join(f"{k}={v}" for k, v in sorted(self.pattern.items()))


class InstanceValidationError(ValueError):
    """Raised when an :class:`Instance` violates the problem envelope or guards."""


@dataclass
class Instance:
    """Complete input to the investigation solver.

    Parameters
    ----------
    configs:
        Allowed, schedulable build configurations (at most 6 in the target
        envelope).
    conditions:
        Candidate fault conditions (at most 4).
    image_times:
        Mapping from image id to :class:`ImageStartTime` for every image used
        by a config.
    forbidden:
        Forbidden switch conjunctions; no scheduled config may match them.
    max_rounds / slots:
        Search envelope (defaults to the statement's 3 rounds / 2 slots).
    strict_bounds:
        If true (default), enforce the ``6/4/3/2`` envelope from the task.
        Set false for larger exploratory instances at your own performance
        risk.
    """

    configs: Sequence[BuildConfig]
    conditions: Sequence[FaultCondition]
    image_times: Mapping[str, ImageStartTime]
    forbidden: Sequence[ForbiddenPattern] = field(default_factory=tuple)
    max_rounds: int = MAX_ROUNDS
    slots: int = MAX_SLOTS
    strict_bounds: bool = True
    name: str = "instance"

    def __post_init__(self) -> None:
        self.configs = tuple(self.configs)
        self.conditions = tuple(self.conditions)
        self.forbidden = tuple(self.forbidden)
        self.image_times = dict(self.image_times)

        if self.max_rounds < 1:
            raise InstanceValidationError("max_rounds must be >= 1")
        if self.slots < 1:
            raise InstanceValidationError("slots must be >= 1")

        ids = [c.id for c in self.configs]
        if len(set(ids)) != len(ids):
            raise InstanceValidationError(f"duplicate BuildConfig ids: {ids}")
        cids = [c.id for c in self.conditions]
        if len(set(cids)) != len(cids):
            raise InstanceValidationError(f"duplicate FaultCondition ids: {cids}")
        if NORMAL_ID in cids:
            raise InstanceValidationError(f"condition id {NORMAL_ID!r} is reserved")

        for cfg in self.configs:
            if cfg.image not in self.image_times:
                raise InstanceValidationError(
                    f"config {cfg.id!r} uses image {cfg.image!r} with no cold/hot profile"
                )

        if self.strict_bounds:
            if len(self.configs) > MAX_CONFIGS:
                raise InstanceValidationError(
                    f"at most {MAX_CONFIGS} configs supported, got {len(self.configs)}; "
                    "pass strict_bounds=False to override"
                )
            if len(self.conditions) > MAX_CONDITIONS:
                raise InstanceValidationError(
                    f"at most {MAX_CONDITIONS} conditions supported, got {len(self.conditions)}; "
                    "pass strict_bounds=False to override"
                )
            if self.max_rounds > MAX_ROUNDS:
                raise InstanceValidationError(
                    f"at most {MAX_ROUNDS} rounds supported, got {self.max_rounds}; "
                    "pass strict_bounds=False to override"
                )
            if self.slots > MAX_SLOTS:
                raise InstanceValidationError(
                    f"at most {MAX_SLOTS} slots supported, got {self.slots}; "
                    "pass strict_bounds=False to override"
                )

        # Defensive guard: an explicitly *allowed* config must not match a
        # forbidden combination (contradictory input).
        for cfg in self.configs:
            for fb in self.forbidden:
                if pattern_matches(fb.pattern, cfg.values):
                    raise InstanceValidationError(
                        f"allowed config {cfg.id!r} matches forbidden combination "
                        f"{fb.name!r} ({fb.reason})"
                    )

    # ------------------------------------------------------------------
    # Convenience views
    # ------------------------------------------------------------------
    @property
    def scenario_ids(self) -> tuple[str, ...]:
        """All scenarios: the normal situation first, then each condition."""
        return (NORMAL_ID,) + tuple(c.id for c in self.conditions)

    @property
    def config_ids(self) -> tuple[str, ...]:
        return tuple(c.id for c in self.configs)

    def config(self, config_id: str) -> BuildConfig:
        for c in self.configs:
            if c.id == config_id:
                return c
        raise KeyError(f"unknown config id {config_id!r}")

    def condition(self, condition_id: str) -> FaultCondition:
        for c in self.conditions:
            if c.id == condition_id:
                return c
        raise KeyError(f"unknown condition id {condition_id!r}")

    def assert_batch_allowed(self, batch: Sequence[str | None]) -> None:
        """Raise :class:`InstanceValidationError` if a batch schedules forbidden work."""
        for cid in batch:
            if cid is None:
                continue
            cfg = self.config(cid)
            for fb in self.forbidden:
                if pattern_matches(fb.pattern, cfg.values):
                    raise InstanceValidationError(
                        f"batch schedules config {cid!r} matching forbidden "
                        f"combination {fb.name!r}"
                    )


def pattern_matches(pattern: Mapping[str, str], assignment: Mapping[str, str]) -> bool:
    """Return true iff every ``switch=value`` literal in ``pattern`` holds in ``assignment``."""
    return all(assignment.get(key) == value for key, value in pattern.items())


def condition_matches(condition: FaultCondition, config: BuildConfig) -> bool:
    """A fault condition is exhibited by a config iff all its literals match."""
    return pattern_matches(condition.literals, config.values)
