"""Before/after comparison of two scenarios.

The operational question is "how far can each position be written before and
after a change?"  :func:`compare_scenarios` answers it by inspecting every
target in both scenarios and reporting what changed, including aliases that
appear or disappear when a parent directory is remounted.
"""

from __future__ import annotations

from typing import List, Sequence, Tuple

from .analysis import DEFAULT_MODES, analyse
from .model import (
    ChangeReport,
    Inspection,
    Scenario,
    ScenarioReport,
    TargetDelta,
)


def _decisions_for(report: ScenarioReport, path: str) -> Tuple:
    return report.decisions.get(path, ())


def _changed_fields(before: Inspection, after: Inspection) -> Tuple[str, ...]:
    fields = (
        "found",
        "kind",
        "layer",
        "root",
        "mount_order",
        "source",
        "root_read_only",
        "host_path",
        "exists_in_host",
        "exists_in_upper",
        "implicit_dir",
        "masked_by",
        "host_read_only",
        "writable",
        "write_code",
    )
    changed = [
        name for name in fields if getattr(before, name) != getattr(after, name)
    ]
    return tuple(changed)


def _alias_signature(report: ScenarioReport) -> dict:
    """Map each alias group to a stable signature ``(host, members)``."""
    return {
        (group.host_path, group.virtual_paths)
        for group in report.aliases
    }


def _alias_changes(
    before: ScenarioReport, after: ScenarioReport
) -> Tuple[dict, ...]:
    """Describe alias groups that formed or dissolved between the scenarios.

    A group is identified by its host object and its member positions, so a
    remount that only *shrinks* a group is reported as the old group dissolving
    and a new, smaller one forming -- which is exactly the operator-visible
    fact.
    """
    before_groups = _alias_signature(before)
    after_groups = _alias_signature(after)

    changes: List[dict] = []
    for host_path, members in sorted(before_groups - after_groups):
        changes.append(
            {
                "kind": "dissolved",
                "host_path": host_path,
                "virtual_paths": list(members),
            }
        )
    for host_path, members in sorted(after_groups - before_groups):
        changes.append(
            {
                "kind": "formed",
                "host_path": host_path,
                "virtual_paths": list(members),
            }
        )
    return tuple(changes)


def compare_scenarios(
    before: Scenario,
    after: Scenario,
    *,
    modes: Sequence[str] = DEFAULT_MODES,
) -> ChangeReport:
    """Compare the writable range of every target between two scenarios.

    Targets are unioned: a target that appears only in one scenario gets a
    delta whose other side is ``None``.
    """
    before_report = analyse(before, modes=modes)
    after_report = analyse(after, modes=modes)

    paths: List[str] = []
    for path in list(before.targets) + list(after.targets):
        if path not in paths:
            paths.append(path)

    deltas: List[TargetDelta] = []
    for path in paths:
        before_inspection = (
            before_report.inspection(path) if path in before.targets else None
        )
        after_inspection = (
            after_report.inspection(path) if path in after.targets else None
        )
        if before_inspection is not None and after_inspection is not None:
            changed = _changed_fields(before_inspection, after_inspection)
        elif before_inspection is None:
            changed = ("target_added",)
        else:
            changed = ("target_removed",)
        deltas.append(
            TargetDelta(
                virtual_path=path,
                before=before_inspection,
                after=after_inspection,
                changed=changed,
                before_decisions=_decisions_for(before_report, path),
                after_decisions=_decisions_for(after_report, path),
            )
        )

    return ChangeReport(
        before=before_report,
        after=after_report,
        deltas=tuple(deltas),
        alias_changes=_alias_changes(before_report, after_report),
    )
