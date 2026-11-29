"""Offline confidentiality review of a sealed diagnostic package.

The review walks every object reachable from the export roots (following
reference numbers into the package's tail reference table, and recursing
into resolvable digest shells), then reconciles the reachable set with
the table actually attached to the package.  Three finding kinds are
reported separately:

* ``INSUFFICIENT_PERMISSION`` -- a reachable object or member is outside
  the public scope, or a digest-only member is embedded in full form.
* ``MISSING_REFERENCE`` -- a reference number is used but absent from
  the attached reference table.
* ``EXTRANEOUS_ATTACHMENT`` -- an entry sits in the attached reference
  table but is not reachable from any export root.

Source locations of shared references and cycle closures are preserved
on the report so a reviewer can see every access path, not just the
first one found.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Sequence, Tuple

from .model import Digest, DisclosurePolicy, ObjectNode, Ref, ReferenceTable


class FindingKind(Enum):
    INSUFFICIENT_PERMISSION = "insufficient_permission"
    MISSING_REFERENCE = "missing_reference"
    EXTRANEOUS_ATTACHMENT = "extraneous_attachment"


@dataclass(frozen=True)
class SourceLocation:
    """A path from an export root to the reviewed item."""

    steps: Tuple[str, ...]

    def extend(self, step: str) -> "SourceLocation":
        return SourceLocation(self.steps + (step,))

    def render(self) -> str:
        return " -> ".join(self.steps)

    def __str__(self) -> str:  # pragma: no cover - convenience
        return self.render()


@dataclass
class Finding:
    kind: FindingKind
    subject: str
    message: str
    locations: Tuple[SourceLocation, ...] = ()


@dataclass
class ReviewReport:
    findings: List[Finding] = field(default_factory=list)
    reachable: frozenset = frozenset()
    #: reference number -> every source location that mentions it
    reference_sites: Dict[str, Tuple[SourceLocation, ...]] = field(default_factory=dict)
    #: (reference number, closing location) for each detected cycle
    cycle_closures: Tuple[Tuple[str, SourceLocation], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.findings

    @property
    def shared_references(self) -> Dict[str, Tuple[SourceLocation, ...]]:
        """Reference numbers mentioned from more than one source location."""
        return {rid: sites for rid, sites in self.reference_sites.items() if len(sites) > 1}

    def of_kind(self, kind: FindingKind) -> List[Finding]:
        return [f for f in self.findings if f.kind is kind]


def review_package(
    roots: Sequence[str],
    table: ReferenceTable,
    policy: DisclosurePolicy,
) -> ReviewReport:
    """Review the sealed package described by ``roots`` + ``table``.

    ``roots`` are the reference numbers of the export roots; ``table`` is
    the reference table actually attached to the package tail; ``policy``
    describes the public scope and the digest-only members.
    """
    reviewer = _Reviewer(table, policy)
    return reviewer.run(roots)


class _Reviewer:
    def __init__(self, table: ReferenceTable, policy: DisclosurePolicy) -> None:
        self.table = table
        self.policy = policy
        self.findings: List[Finding] = []
        self.visited: set = set()
        self.sites: Dict[str, List[SourceLocation]] = {}
        self.cycle_closures: List[Tuple[str, SourceLocation]] = []
        # Deferred violations on table objects, so that findings can list
        # every source location of a shared object once traversal is done.
        self._object_violations: Dict[str, ObjectNode] = {}
        # (ref_id, class_name, member, reason, fallback location)
        self._member_violations: List[Tuple[Optional[str], str, str, str, SourceLocation]] = []

    # -- traversal ------------------------------------------------------

    def run(self, roots: Sequence[str]) -> ReviewReport:
        for index, root in enumerate(roots):
            self._follow_ref(root, SourceLocation((f"root[{index}]",)), ())
        self._emit_deferred_violations()
        for ref_id in self.table:
            if ref_id not in self.visited:
                self.findings.append(
                    Finding(
                        kind=FindingKind.EXTRANEOUS_ATTACHMENT,
                        subject=ref_id,
                        message=(
                            f"reference table entry {ref_id!r} is attached to the "
                            "package but not reachable from any export root"
                        ),
                    )
                )
        return ReviewReport(
            findings=self.findings,
            reachable=frozenset(self.visited),
            reference_sites={rid: tuple(locs) for rid, locs in self.sites.items()},
            cycle_closures=tuple(self.cycle_closures),
        )

    def _follow_ref(self, ref_id: str, loc: SourceLocation, stack: Tuple[str, ...]) -> None:
        self.sites.setdefault(ref_id, []).append(loc)
        if ref_id in stack:
            # Cycle: record the closing location, do not descend again.
            self.cycle_closures.append((ref_id, loc))
            return
        if ref_id in self.visited:
            # Shared reference: the extra source location is already
            # recorded above; the object itself was reviewed once.
            return
        node = self.table.get(ref_id)
        if node is None:
            self.findings.append(
                Finding(
                    kind=FindingKind.MISSING_REFERENCE,
                    subject=ref_id,
                    message=(
                        f"reference {ref_id!r} is used but missing from the "
                        "attached reference table"
                    ),
                    locations=(loc,),
                )
            )
            return
        self.visited.add(ref_id)
        if not self.policy.object_permitted(ref_id, node.class_name):
            self._object_violations.setdefault(ref_id, node)
        self._check_members(node.class_name, node.members, loc, stack + (ref_id,), ref_id)

    def _check_members(
        self,
        owner_class: Optional[str],
        members,
        loc: SourceLocation,
        stack: Tuple[str, ...],
        owner_ref: Optional[str],
    ) -> None:
        for name, value in members.items():
            step = f"{owner_class}.{name}" if owner_class else name
            mloc = loc.extend(step)
            if isinstance(value, Digest):
                # Digest form satisfies a digest-only requirement.  A
                # resolvable shell is reviewed recursively like any member.
                if value.payload:
                    self._check_members(value.class_name, value.payload, mloc, stack, owner_ref)
                continue
            if owner_class is not None:
                if self.policy.member_digest_only(owner_class, name):
                    self._member_violations.append(
                        (
                            owner_ref,
                            owner_class,
                            name,
                            "may only be exported as a digest shell but is embedded in full form",
                            mloc,
                        )
                    )
                elif not self.policy.member_permitted(owner_class, name):
                    self._member_violations.append(
                        (
                            owner_ref,
                            owner_class,
                            name,
                            "is outside the public scope",
                            mloc,
                        )
                    )
            if isinstance(value, Ref):
                self._follow_ref(value.target, mloc, stack)

    # -- reporting ------------------------------------------------------

    def _emit_deferred_violations(self) -> None:
        for ref_id, node in self._object_violations.items():
            self.findings.append(
                Finding(
                    kind=FindingKind.INSUFFICIENT_PERMISSION,
                    subject=ref_id,
                    message=(
                        f"object {ref_id!r} of class {node.class_name!r} is "
                        "reachable but outside the public scope"
                    ),
                    locations=tuple(self.sites.get(ref_id, ())),
                )
            )
        for owner_ref, class_name, member, reason, fallback in self._member_violations:
            if owner_ref is not None and owner_ref in self.sites:
                locations = tuple(
                    site.extend(f"{class_name}.{member}") for site in self.sites[owner_ref]
                )
            else:
                locations = (fallback,)
            self.findings.append(
                Finding(
                    kind=FindingKind.INSUFFICIENT_PERMISSION,
                    subject=f"{class_name}.{member}",
                    message=f"member {class_name}.{member} {reason}",
                    locations=locations,
                )
            )
