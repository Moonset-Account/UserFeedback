"""Bootability evaluation and installation-order planning."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .model import (
    ALLOW_DIGESTS,
    ALLOW_ISSUERS,
    REVOKED_DIGESTS,
    REVOKED_ISSUERS,
    ROLE_LEGACY,
    ROLE_RECOVERY,
    DatabaseState,
    EntrySet,
    Image,
    Package,
)

# Decision reasons ------------------------------------------------------------

REASON_DIGEST_REVOKED = "digest_revoked"
REASON_ALLOWED_DIGEST = "allowed_digest"
REASON_VALID_SIGNATURE = "valid_signature"
REASON_NO_TRUSTED_PATH = "no_trusted_path"

# Signature-path reasons
PATH_TRUSTED = "trusted_issuer"
PATH_ISSUER_REVOKED = "issuer_revoked"
PATH_ISSUER_UNTRUSTED = "issuer_not_trusted"

# Branch-rejection diagnostics
REJECT_NO_RECOVERY = "no_bootable_recovery"
REJECT_LEGACY_REACTIVATED = "legacy_reactivated"
REJECT_LEGACY_STILL_BOOTABLE = "legacy_still_bootable"

_MAX_DIAGNOSTICS = 25


@dataclass(frozen=True)
class PathResult:
    """Evaluation of one already-verified signature against the databases."""

    issuer: str
    valid: bool
    reason: str


@dataclass(frozen=True)
class BootDecision:
    """Why an image is or is not bootable under a given database snapshot."""

    digest: str
    role: str
    bootable: bool
    reason: str
    digest_allowed: bool
    digest_revoked: bool
    paths: tuple[PathResult, ...] = field(default_factory=tuple)

    @property
    def valid_paths(self) -> tuple[PathResult, ...]:
        return tuple(path for path in self.paths if path.valid)


def evaluate_signature_path(issuer: str, state: DatabaseState) -> PathResult:
    """An issuer revocation vetoes only this one signature path."""
    if issuer in state.revoked_issuers:
        return PathResult(issuer, valid=False, reason=PATH_ISSUER_REVOKED)
    if issuer in state.allow_issuers:
        return PathResult(issuer, valid=True, reason=PATH_TRUSTED)
    return PathResult(issuer, valid=False, reason=PATH_ISSUER_UNTRUSTED)


def evaluate_bootability(image: Image, state: DatabaseState) -> BootDecision:
    """Apply the full precedence chain for one image.

    1. A revoked digest vetoes the whole image, no matter what else matches.
    2. An allowed digest makes the image bootable directly.
    3. Otherwise every signature is checked individually and one valid
       issuer path is enough; an issuer revocation only invalidates that
       single path, leaving the other signatures of a multi-signed image
       untouched.
    4. With no valid path the image is not bootable.
    """
    paths = tuple(
        evaluate_signature_path(issuer, state) for issuer in image.signed_by
    )
    digest_revoked = image.digest in state.revoked_digests
    digest_allowed = image.digest in state.allow_digests

    if digest_revoked:
        # Revocation wins over any allow entry or valid signature.
        return BootDecision(
            digest=image.digest,
            role=image.role,
            bootable=False,
            reason=REASON_DIGEST_REVOKED,
            digest_allowed=digest_allowed,
            digest_revoked=True,
            paths=paths,
        )
    if digest_allowed:
        return BootDecision(
            digest=image.digest,
            role=image.role,
            bootable=True,
            reason=REASON_ALLOWED_DIGEST,
            digest_allowed=True,
            digest_revoked=False,
            paths=paths,
        )
    if any(path.valid for path in paths):
        return BootDecision(
            digest=image.digest,
            role=image.role,
            bootable=True,
            reason=REASON_VALID_SIGNATURE,
            digest_allowed=False,
            digest_revoked=False,
            paths=paths,
        )
    return BootDecision(
        digest=image.digest,
        role=image.role,
        bootable=False,
        reason=REASON_NO_TRUSTED_PATH,
        digest_allowed=False,
        digest_revoked=False,
        paths=paths,
    )


@dataclass(frozen=True)
class StepReport:
    """Evidence recorded for one atomic installation step."""

    step: int
    package_id: str
    target: str
    mode: str
    package_entries: EntrySet
    state: DatabaseState
    decisions: tuple[BootDecision, ...]
    bootable_recovery_digests: tuple[str, ...]
    legacy_bootable: bool
    legacy_reason: str

    def decision_for(self, digest: str) -> BootDecision:
        for decision in self.decisions:
            if decision.digest == digest:
                return decision
        raise KeyError(digest)


@dataclass(frozen=True)
class PlanResult:
    """A feasible installation order with per-step bootability evidence."""

    order: tuple[str, ...]
    initial_state: DatabaseState
    final_state: DatabaseState
    steps: tuple[StepReport, ...]
    isolation_step: int
    legacy_digest: str

    @property
    def is_feasible(self) -> bool:
        return True


class NoFeasibleOrderError(Exception):
    """Raised when no ordering satisfies both safety invariants."""

    def __init__(self, message: str, diagnostics: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.diagnostics = tuple(diagnostics)


def _validate(
    images: Sequence[Image],
    packages: Sequence[Package],
) -> tuple[Image, tuple[Image, ...]]:
    if not images:
        raise ValueError("at least one image is required")
    digests = [image.digest for image in images]
    if len(set(digests)) != len(digests):
        raise ValueError("image digests must be unique")
    legacy = [image for image in images if image.role == ROLE_LEGACY]
    if len(legacy) != 1:
        raise ValueError("exactly one image must carry the legacy role")
    if not any(image.role == ROLE_RECOVERY for image in images):
        raise ValueError("at least one image must carry the recovery role")

    if not packages:
        raise ValueError("at least one update package is required")
    ids = [package.package_id for package in packages]
    if len(set(ids)) != len(ids):
        raise ValueError("package ids must be unique")
    id_set = set(ids)
    for package in packages:
        missing = [dep for dep in package.depends_on if dep not in id_set]
        if missing:
            raise ValueError(
                f"package {package.package_id!r} depends on unknown packages: "
                f"{missing}"
            )
    _raise_if_cyclic(packages)
    return legacy[0], tuple(images)


def _raise_if_cyclic(packages: Sequence[Package]) -> None:
    by_id = {package.package_id: package for package in packages}
    indegree = {package.package_id: 0 for package in packages}
    dependents: dict[str, list[str]] = {pid: [] for pid in indegree}
    for package in packages:
        for dep in package.depends_on:
            indegree[package.package_id] += 1
            dependents[dep].append(package.package_id)
    ready = sorted(pid for pid, degree in indegree.items() if degree == 0)
    seen = 0
    while ready:
        pid = ready.pop(0)
        seen += 1
        for dependent in dependents[pid]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
                ready.sort()
    if seen != len(packages):
        raise ValueError("dependency graph contains a cycle")


def find_installation_order(
    images: Sequence[Image],
    packages: Sequence[Package],
    initial_state: DatabaseState,
) -> PlanResult:
    """Search for a safe installation order.

    The search enumerates dependency-respecting orders (Kahn-style
    backtracking) and prunes a branch as soon as it breaks either invariant:

    * every state must still boot at least one recovery image, and
    * once the legacy image is rejected (the isolation point) it may never
      become bootable again in a later state.
    """
    legacy, image_tuple = _validate(images, packages)
    by_id = {package.package_id: package for package in packages}

    initial_legacy = evaluate_bootability(legacy, initial_state)
    legacy_isolated = not initial_legacy.bootable
    diagnostics: list[str] = []

    def record(package: Package, kind: str, detail: str) -> None:
        if len(diagnostics) < _MAX_DIAGNOSTICS:
            diagnostics.append(f"{package.package_id}: {kind} ({detail})")

    def search(
        state: DatabaseState,
        placed: tuple[str, ...],
        remaining: frozenset[str],
        isolated: bool,
        steps: tuple[StepReport, ...],
    ) -> PlanResult | None:
        if not remaining:
            final_legacy = evaluate_bootability(legacy, state)
            if final_legacy.bootable:
                diagnostics.append(
                    REJECT_LEGACY_STILL_BOOTABLE
                    + f" (order={list(placed)})"
                )
                return None
            return PlanResult(
                order=placed,
                initial_state=initial_state,
                final_state=state,
                steps=steps,
                isolation_step=_isolation_step(steps, initial_legacy),
                legacy_digest=legacy.digest,
            )

        candidates = sorted(
            pid
            for pid in remaining
            if all(dep in placed for dep in by_id[pid].depends_on)
        )
        for pid in candidates:
            package = by_id[pid]
            next_state = state.apply(package)
            decisions = tuple(
                evaluate_bootability(image, next_state) for image in image_tuple
            )
            decision_by_digest = {d.digest: d for d in decisions}
            legacy_decision = decision_by_digest[legacy.digest]

            recovery = tuple(
                image.digest
                for image in image_tuple
                if image.role == ROLE_RECOVERY
                and decision_by_digest[image.digest].bootable
            )
            if not recovery:
                record(package, REJECT_NO_RECOVERY, "no recovery image boots")
                continue
            if isolated and legacy_decision.bootable:
                record(
                    package,
                    REJECT_LEGACY_REACTIVATED,
                    f"legacy {legacy.digest} would boot again",
                )
                continue

            report = StepReport(
                step=len(placed) + 1,
                package_id=pid,
                target=package.target,
                mode=package.mode,
                package_entries=package.entries,
                state=next_state,
                decisions=decisions,
                bootable_recovery_digests=recovery,
                legacy_bootable=legacy_decision.bootable,
                legacy_reason=legacy_decision.reason,
            )
            result = search(
                next_state,
                (*placed, pid),
                remaining - {pid},
                isolated or not legacy_decision.bootable,
                (*steps, report),
            )
            if result is not None:
                return result
        return None

    result = search(
        initial_state,
        (),
        frozenset(by_id),
        legacy_isolated,
        (),
    )
    if result is None:
        raise NoFeasibleOrderError(
            "no dependency-respecting order keeps a recovery image bootable "
            "at every step while permanently isolating the legacy image",
            diagnostics,
        )
    return result


def _isolation_step(
    steps: tuple[StepReport, ...], initial_legacy: BootDecision
) -> int:
    if not initial_legacy.bootable:
        return 0
    for report in steps:
        if not report.legacy_bootable:
            return report.step
    return -1


# Reporting -------------------------------------------------------------------

_TARGET_LABELS = {
    ALLOW_DIGESTS: "allow_digests",
    ALLOW_ISSUERS: "allow_issuers",
    REVOKED_DIGESTS: "revoked_digests",
    REVOKED_ISSUERS: "revoked_issuers",
}


def _format_entries(entries: EntrySet) -> str:
    if not entries.items:
        return "(empty)"
    return "[" + ", ".join(entries.items) + "]"


def _format_state(state: DatabaseState, indent: str = "  ") -> list[str]:
    lines = []
    for target, label in _TARGET_LABELS.items():
        lines.append(f"{indent}{label}: {_format_entries(state.as_dict()[target])}")
    return lines


def render_report(result: PlanResult) -> str:
    """Render human-readable, step-by-step bootability evidence."""
    lines = ["Initial databases:"]
    lines.extend(_format_state(result.initial_state))
    lines.append("")

    for report in result.steps:
        lines.append(
            f"Step {report.step}: package {report.package_id!r} -> "
            f"{report.mode} {_TARGET_LABELS[report.target]} "
            f"{_format_entries(report.package_entries)}"
        )
        for decision in report.decisions:
            verdict = "BOOTABLE" if decision.bootable else "REJECTED"
            lines.append(
                f"  image {decision.digest} ({decision.role}): "
                f"{verdict} reason={decision.reason}"
            )
            for path in decision.paths:
                status = "valid" if path.valid else "invalid"
                lines.append(
                    f"    signature path issuer={path.issuer}: "
                    f"{status} ({path.reason})"
                )
        lines.append(
            "  bootable recovery media: "
            + (
                ", ".join(report.bootable_recovery_digests)
                if report.bootable_recovery_digests
                else "(none)"
            )
        )
        legacy_state = "bootable" if report.legacy_bootable else "rejected"
        lines.append(f"  legacy image: {legacy_state} ({report.legacy_reason})")
        lines.append("")

    if result.isolation_step == 0:
        lines.append(
            f"Legacy isolation point: initial state (image {result.legacy_digest})"
        )
    else:
        lines.append(
            f"Legacy isolation point: step {result.isolation_step} "
            f"(image {result.legacy_digest})"
        )
    lines.append("Final databases:")
    lines.extend(_format_state(result.final_state))
    return "\n".join(lines)
