"""Outcome matrix and observability / indistinguishability analysis.

For every scenario (``normal`` or one active :class:`FaultCondition`) and
every allowed :class:`BuildConfig` the matrix gives the deterministic true
build outcome::

    fail[scenario][config] is True  <=>  the active condition's literals all
    match the config's switch assignment.

The all-normal scenario never fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Mapping

from .model import (
    NORMAL_ID,
    BuildConfig,
    FaultCondition,
    Instance,
    condition_matches,
    pattern_matches,
)


@dataclass(frozen=True)
class OutcomeMatrix:
    """Immutable boolean outcome matrix."""

    instance: Instance
    scenario_ids: tuple[str, ...]
    config_ids: tuple[str, ...]
    #: ``fail[scenario_id][config_id]``
    fail: Mapping[str, Mapping[str, bool]]

    def fails(self, scenario_id: str, config_id: str) -> bool:
        return bool(self.fail[scenario_id][config_id])

    def vector(self, scenario_id: str) -> tuple[bool, ...]:
        """Full failure vector over all allowed configs."""
        row = self.fail[scenario_id]
        return tuple(row[cid] for cid in self.config_ids)

    def observation(self, scenario_id: str, config_id: str):
        """True :class:`BuildStatus` for one build (no loss)."""
        from .model import BuildStatus

        return BuildStatus.FAILURE if self.fails(scenario_id, config_id) else BuildStatus.SUCCESS


def build_outcome_matrix(instance: Instance) -> OutcomeMatrix:
    """Construct the deterministic scenario x config failure matrix."""
    fail: dict[str, dict[str, bool]] = {}
    fail[NORMAL_ID] = {c.id: False for c in instance.configs}
    for cond in instance.conditions:
        fail[cond.id] = {
            cfg.id: condition_matches(cond, cfg) for cfg in instance.configs
        }
    return OutcomeMatrix(
        instance=instance,
        scenario_ids=instance.scenario_ids,
        config_ids=instance.config_ids,
        fail=fail,
    )


@dataclass(frozen=True)
class EquivalenceClass:
    """A maximal set of scenarios with identical full outcome vectors."""

    class_id: str
    scenario_ids: tuple[str, ...]
    vector: tuple[bool, ...]

    @property
    def is_singleton(self) -> bool:
        return len(self.scenario_ids) == 1

    @property
    def condition_ids(self) -> tuple[str, ...]:
        return tuple(s for s in self.scenario_ids if s != NORMAL_ID)

    @property
    def contains_normal(self) -> bool:
        return NORMAL_ID in self.scenario_ids

    def display(self) -> str:
        names = ["all-normal" if sid == NORMAL_ID else sid for sid in self.scenario_ids]
        return " ≡ ".join(names)


def equivalence_classes(matrix: OutcomeMatrix) -> tuple[EquivalenceClass, ...]:
    """Group scenarios that no build over the allowed configs can separate.

    Two scenarios with the same full failure vector are indistinguishable even
    if every allowed config is run with no loss.  A condition whose literals
    match no allowed config (for example because its combination is forbidden)
    therefore lands in the same class as ``normal``.
    """
    groups: dict[tuple[bool, ...], list[str]] = {}
    for sid in matrix.scenario_ids:
        groups.setdefault(matrix.vector(sid), []).append(sid)
    classes: list[EquivalenceClass] = []
    for idx, (vec, sids) in enumerate(sorted(groups.items(), key=lambda kv: kv[0])):
        sids_sorted = tuple(sids)
        cid = f"eq{idx}" if len(sids_sorted) > 1 else sids_sorted[0]
        classes.append(
            EquivalenceClass(class_id=cid, scenario_ids=sids_sorted, vector=vec)
        )
    # Stable ordering: normal-containing class first, then by first scenario id.
    classes.sort(key=lambda c: (not c.contains_normal, c.scenario_ids))
    return tuple(classes)


def class_index(classes: tuple[EquivalenceClass, ...]) -> dict[FrozenSet[str], EquivalenceClass]:
    """Map a frozenset of scenario ids to the class containing them, if any."""
    out: dict[FrozenSet[str], EquivalenceClass] = {}
    for cls in classes:
        out[frozenset(cls.scenario_ids)] = cls
    return out


@dataclass(frozen=True)
class ObservabilityReport:
    """Per-condition observability through the allowed build set."""

    condition_id: str
    matched_config_ids: tuple[str, ...]
    blocked_by_forbidden: tuple[str, ...]
    indistinguishable_from: tuple[str, ...]

    @property
    def observable(self) -> bool:
        return bool(self.matched_config_ids)


def observability_report(
    instance: Instance,
    matrix: OutcomeMatrix | None = None,
    classes: tuple[EquivalenceClass, ...] | None = None,
) -> tuple[ObservabilityReport, ...]:
    """Explain why each condition is or is not separable.

    Cross-references forbidden patterns: a condition is *blocked* by a
    forbidden pattern when every config matching the condition would also
    match that forbidden pattern (equivalently the condition's literals imply
    the forbidden conjunction).
    """
    matrix = matrix or build_outcome_matrix(instance)
    classes = classes or equivalence_classes(matrix)
    scenario_to_class: dict[str, EquivalenceClass] = {}
    for cls in classes:
        for sid in cls.scenario_ids:
            scenario_to_class[sid] = cls

    reports: list[ObservabilityReport] = []
    for cond in instance.conditions:
        matched = tuple(
            cfg.id for cfg in instance.configs if condition_matches(cond, cfg)
        )
        blocked: list[str] = []
        cond_assignment = dict(cond.literals)
        for fb in instance.forbidden:
            # The condition implies the forbidden pattern when all forbidden
            # literals are satisfied by the condition's own conjunction.
            if pattern_matches(fb.pattern, cond_assignment):
                blocked.append(fb.name)
        cls = scenario_to_class[cond.id]
        indist = tuple(s for s in cls.scenario_ids if s != cond.id)
        reports.append(
            ObservabilityReport(
                condition_id=cond.id,
                matched_config_ids=matched,
                blocked_by_forbidden=tuple(blocked),
                indistinguishable_from=indist,
            )
        )
    return tuple(reports)
