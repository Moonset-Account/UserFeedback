"""Data structures and serializable results for mixing authorization."""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from .rational_linalg import Matrix, RationalLike, Vector

__all__ = [
    "VoiceRequest",
    "MixSegment",
    "BoundarySpec",
    "ObstructionEvidence",
    "SegmentVerdict",
    "PermissionVerdict",
    "BoundaryRequestGate",
    "RequestVerdict",
    "RemixViolation",
    "RemixSafety",
    "TimelineReport",
    "fraction_to_data",
    "vector_to_data",
    "matrix_to_data",
]


def fraction_to_data(value: Fraction | None) -> str | None:
    """Render an exact rational as a string so JSON never loses precision."""
    if value is None:
        return None
    return str(value)


def vector_to_data(vector: Vector | None) -> list[str] | None:
    if vector is None:
        return None
    return [str(component) for component in vector]


def matrix_to_data(matrix: Matrix | None) -> list[list[str]] | None:
    if matrix is None:
        return None
    return [[str(component) for component in row] for row in matrix]


@dataclass(frozen=True)
class VoiceRequest:
    """A downstream requested voice, expressed as speaker-coefficient vector."""

    id: str
    combination: Vector | Sequence[RationalLike]
    active_segment_ids: tuple[str, ...] | None = None
    description: str = ""


@dataclass(frozen=True)
class MixSegment:
    """One device-matrix period on the rational sample grid.

    ``start`` is inclusive and ``end`` is exclusive, both measured in sample
    intervals from the common grid origin.  ``end=None`` means the segment
    continues to the end of the evaluated timeline.
    """

    id: str
    matrix: Matrix | Sequence[Sequence[RationalLike]]
    start: RationalLike = 0
    end: RationalLike | None = None
    allowed: Matrix | Sequence[Sequence[RationalLike]] | None = None
    note: str = ""


@dataclass(frozen=True)
class BoundarySpec:
    """An explicit device shift at a rational sample-grid coordinate."""

    position: RationalLike
    left_segment_id: str | None = None
    right_segment_id: str | None = None
    policy: str = "dual_side"


@dataclass(frozen=True)
class ObstructionEvidence:
    """Exact linear basis explaining why a vector is outside a span."""

    space_id: str
    basis: tuple[Vector, ...]
    witness: Vector | None = None
    pairing: Fraction | None = None
    meaning: str = ""

    def to_data(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "basis": [vector_to_data(basis) for basis in self.basis],
            "witness": vector_to_data(self.witness),
            "pairing": fraction_to_data(self.pairing),
            "meaning": self.meaning,
        }


@dataclass(frozen=True)
class SegmentVerdict:
    """Recovery and permission result for one request in one matrix period."""

    request_id: str
    segment_id: str
    matrix_shape: tuple[int, int]
    recoverable: bool
    mix_coefficients: Vector | None
    recovery_obstruction: ObstructionEvidence | None
    permitted: bool
    permission_coefficients: Vector | None
    permission_obstruction: ObstructionEvidence | None
    publishable_here: bool

    def to_data(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "segment_id": self.segment_id,
            "matrix_shape": list(self.matrix_shape),
            "recoverable": self.recoverable,
            "mix_coefficients": vector_to_data(self.mix_coefficients),
            "recovery_obstruction": (
                self.recovery_obstruction.to_data()
                if self.recovery_obstruction is not None
                else None
            ),
            "permitted": self.permitted,
            "permission_coefficients": vector_to_data(self.permission_coefficients),
            "permission_obstruction": (
                self.permission_obstruction.to_data()
                if self.permission_obstruction is not None
                else None
            ),
            "publishable_here": self.publishable_here,
        }


@dataclass(frozen=True)
class BoundaryRequestGate:
    """Both-side gate for one request at one switch boundary."""

    position: Fraction
    kind: str
    sample_indices: tuple[int, ...]
    left_segment_id: str | None
    right_segment_id: str | None
    left_recoverable: bool
    right_recoverable: bool
    left_permitted: bool
    right_permitted: bool
    passed: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_data(self) -> dict[str, Any]:
        return {
            "position": str(self.position),
            "kind": self.kind,
            "sample_indices": list(self.sample_indices),
            "left_segment_id": self.left_segment_id,
            "right_segment_id": self.right_segment_id,
            "left_recoverable": self.left_recoverable,
            "right_recoverable": self.right_recoverable,
            "left_permitted": self.left_permitted,
            "right_permitted": self.right_permitted,
            "passed": self.passed,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class RequestVerdict:
    """Complete verdict for one downstream voice request."""

    id: str
    combination: Vector
    description: str
    exact_recoverable: bool
    authorized: bool
    publishable: bool
    segment_verdicts: tuple[SegmentVerdict, ...]
    coefficients_by_segment: tuple[tuple[str, Vector], ...]
    boundary_gates: tuple[BoundaryRequestGate, ...]
    recovery_evidence: tuple[ObstructionEvidence, ...]
    permission_evidence: tuple[ObstructionEvidence, ...]
    reasons: tuple[str, ...]

    @property
    def mix_coefficients(self) -> Vector | None:
        """Convenience coefficient vector for a single-matrix problem."""
        if len(self.coefficients_by_segment) == 1:
            return self.coefficients_by_segment[0][1]
        return None

    def to_data(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "combination": vector_to_data(self.combination),
            "exact_recoverable": self.exact_recoverable,
            "authorized": self.authorized,
            "publishable": self.publishable,
            "mix_coefficients": vector_to_data(self.mix_coefficients),
            "coefficients_by_segment": [
                {"segment_id": segment_id, "mix_coefficients": vector_to_data(coefficients)}
                for segment_id, coefficients in self.coefficients_by_segment
            ],
            "segment_verdicts": [verdict.to_data() for verdict in self.segment_verdicts],
            "boundary_gates": [gate.to_data() for gate in self.boundary_gates],
            "recovery_evidence": [evidence.to_data() for evidence in self.recovery_evidence],
            "permission_evidence": [evidence.to_data() for evidence in self.permission_evidence],
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class RemixViolation:
    channel_id: str
    vector: Vector
    witness: Vector | None
    pairing: Fraction | None

    def to_data(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "vector": vector_to_data(self.vector),
            "witness": vector_to_data(self.witness),
            "pairing": fraction_to_data(self.pairing),
        }


@dataclass(frozen=True)
class RemixSafety:
    safe: bool
    channel_ids: tuple[str, ...]
    published_span_basis: tuple[Vector, ...]
    permission_span_basis: tuple[Vector, ...]
    violations: tuple[RemixViolation, ...]

    def to_data(self) -> dict[str, Any]:
        return {
            "safe": self.safe,
            "channel_ids": list(self.channel_ids),
            "published_span_basis": [vector_to_data(basis) for basis in self.published_span_basis],
            "permission_span_basis": [vector_to_data(basis) for basis in self.permission_span_basis],
            "violations": [violation.to_data() for violation in self.violations],
        }


@dataclass(frozen=True)
class TimelineReport:
    """Top-level authorization report."""

    speaker_count: int
    sample_indices: tuple[int, ...]
    segment_ids: tuple[str, ...]
    request_verdicts: tuple[RequestVerdict, ...]
    remix_safety: RemixSafety
    segment_remix_safety: tuple[tuple[str, RemixSafety], ...] = ()
    structural_issues: tuple[str, ...] = ()
    cross_boundary_policy: str = "dual_side"

    @property
    def published_request_ids(self) -> tuple[str, ...]:
        return tuple(verdict.id for verdict in self.request_verdicts if verdict.publishable)

    @property
    def recoverable_request_ids(self) -> tuple[str, ...]:
        return tuple(verdict.id for verdict in self.request_verdicts if verdict.exact_recoverable)

    @property
    def authorized_request_ids(self) -> tuple[str, ...]:
        return tuple(verdict.id for verdict in self.request_verdicts if verdict.authorized)

    @property
    def blocked_request_ids(self) -> tuple[str, ...]:
        return tuple(verdict.id for verdict in self.request_verdicts if not verdict.publishable)

    @property
    def compliant(self) -> bool:
        return (
            not self.structural_issues
            and self.remix_safety.safe
            and all(safety.safe for _, safety in self.segment_remix_safety)
        )

    def verdict(self, request_id: str) -> RequestVerdict:
        for verdict in self.request_verdicts:
            if verdict.id == request_id:
                return verdict
        raise KeyError(f"unknown request id: {request_id!r}")

    def publication_plan(self) -> dict[str, Any]:
        """Return the compact requested output contract.

        The plan separates exact device recovery from publication authorization:
        recoverable-but-unlicensed requests still carry their coefficients and
        permission-space evidence, while unrecoverable requests carry the
        device-row orthogonal basis.
        """
        exact_recoverable = [
            {
                "request_id": verdict.id,
                "requested_combination": vector_to_data(verdict.combination),
                "authorized": verdict.authorized,
                "publishable": verdict.publishable,
                "mix_coefficients": vector_to_data(verdict.mix_coefficients),
                "coefficients_by_segment": [
                    {"segment_id": segment_id, "mix_coefficients": vector_to_data(coefficients)}
                    for segment_id, coefficients in verdict.coefficients_by_segment
                ],
            }
            for verdict in self.request_verdicts
            if verdict.exact_recoverable
        ]
        published_channels = [
            {
                "request_id": verdict.id,
                "requested_combination": vector_to_data(verdict.combination),
                "mix_coefficients": vector_to_data(verdict.mix_coefficients),
                "coefficients_by_segment": [
                    {"segment_id": segment_id, "mix_coefficients": vector_to_data(coefficients)}
                    for segment_id, coefficients in verdict.coefficients_by_segment
                ],
            }
            for verdict in self.request_verdicts
            if verdict.publishable
        ]
        unrecoverable_requests = [
            {
                "request_id": verdict.id,
                "requested_combination": vector_to_data(verdict.combination),
                "reasons": list(verdict.reasons),
                "linear_basis": [
                    evidence.to_data() for evidence in verdict.recovery_evidence
                ],
            }
            for verdict in self.request_verdicts
            if not verdict.exact_recoverable
        ]
        permission_denied_requests = [
            {
                "request_id": verdict.id,
                "requested_combination": vector_to_data(verdict.combination),
                "mix_coefficients": vector_to_data(verdict.mix_coefficients),
                "linear_basis": [
                    evidence.to_data() for evidence in verdict.permission_evidence
                ],
            }
            for verdict in self.request_verdicts
            if verdict.exact_recoverable and not verdict.authorized
        ]
        return {
            "exact_recoverable": exact_recoverable,
            "published_channels": published_channels,
            "unrecoverable_requests": unrecoverable_requests,
            "permission_denied_requests": permission_denied_requests,
            "remix_safety": self.remix_safety.to_data(),
            "segment_remix_safety": [
                {
                    "segment_id": segment_id,
                    "safe": safety.safe,
                    "channel_ids": list(safety.channel_ids),
                    "violations": [violation.to_data() for violation in safety.violations],
                }
                for segment_id, safety in self.segment_remix_safety
            ],
            "structural_issues": list(self.structural_issues),
        }

    def to_data(self) -> dict[str, Any]:
        segment_remix_safety: list[dict[str, Any]] = []
        for segment_id, safety in self.segment_remix_safety:
            segment_data = safety.to_data()
            segment_data["segment_id"] = segment_id
            segment_remix_safety.append(segment_data)

        return {
            "speaker_count": self.speaker_count,
            "sample_indices": list(self.sample_indices),
            "segment_ids": list(self.segment_ids),
            "cross_boundary_policy": self.cross_boundary_policy,
            "compliant": self.compliant,
            "published_request_ids": list(self.published_request_ids),
            "recoverable_request_ids": list(self.recoverable_request_ids),
            "authorized_request_ids": list(self.authorized_request_ids),
            "blocked_request_ids": list(self.blocked_request_ids),
            "requests": [verdict.to_data() for verdict in self.request_verdicts],
            "remix_safety": self.remix_safety.to_data(),
            "segment_remix_safety": segment_remix_safety,
            "structural_issues": list(self.structural_issues),
            "publication_plan": self.publication_plan(),
        }

    def to_json(self, indent: int | None = 2) -> str:
        import json

        return json.dumps(self.to_data(), ensure_ascii=False, indent=indent)
