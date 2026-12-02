"""Authorization and exact-recovery engine for rational mixing timelines."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from math import floor
from typing import Any

from .model import (
    BoundaryRequestGate,
    BoundarySpec,
    MixSegment,
    ObstructionEvidence,
    RemixSafety,
    RemixViolation,
    RequestVerdict,
    SegmentVerdict,
    TimelineReport,
    VoiceRequest,
)
from .rational_linalg import (
    Matrix,
    Vector,
    as_matrix,
    as_vector,
    orthogonal_obstruction,
    row_space_basis,
    row_space_contains,
    solve_row_combination,
    to_fraction,
)

__all__ = [
    "RequestLike",
    "SegmentLike",
    "BoundaryLike",
    "authorize",
    "authorize_mix",
    "check_remix_safety",
    "evaluate_vector_in_segment",
]

RequestLike = VoiceRequest | Mapping[str, Any] | Sequence[Any]
SegmentLike = MixSegment | Mapping[str, Any]
BoundaryLike = BoundarySpec | Mapping[str, Any] | int | Fraction | str


def _coerce_request(raw: RequestLike, index: int, speaker_count: int) -> VoiceRequest:
    if isinstance(raw, VoiceRequest):
        request_id = raw.id
        combination = raw.combination
        active = raw.active_segment_ids
        description = raw.description
    elif isinstance(raw, Mapping):
        request_id = str(raw.get("id", raw.get("name", f"request-{index + 1}")))
        combination = raw.get("combination", raw.get("vector", raw.get("request")))
        if combination is None:
            raise ValueError(f"request {request_id!r} is missing 'combination'")
        active_raw = raw.get("active_segment_ids")
        active = tuple(str(item) for item in active_raw) if active_raw is not None else None
        description = str(raw.get("description", ""))
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        request_id = f"request-{index + 1}"
        combination = raw
        active = None
        description = ""
    else:
        raise TypeError(f"unsupported request specification: {raw!r}")

    vector = as_vector(combination, f"request {request_id!r}")
    if len(vector) != speaker_count:
        raise ValueError(
            f"request {request_id!r} has {len(vector)} coefficients but the "
            f"permission space has {speaker_count} speaker coordinates"
        )
    if active is not None and not active:
        raise ValueError(f"request {request_id!r} has an empty active_segment_ids list")
    return VoiceRequest(
        id=request_id,
        combination=vector,
        active_segment_ids=active,
        description=description,
    )


def _coerce_segment(raw: SegmentLike, index: int, speaker_count: int) -> MixSegment:
    if isinstance(raw, MixSegment):
        segment_id = raw.id
        matrix = raw.matrix
        start = raw.start
        end = raw.end
        allowed = raw.allowed
        note = raw.note
    elif isinstance(raw, Mapping):
        segment_id = str(raw.get("id", raw.get("name", f"segment-{index + 1}")))
        matrix = raw.get("matrix", raw.get("mixing_matrix"))
        if matrix is None:
            raise ValueError(f"segment {segment_id!r} is missing 'matrix'")
        start = raw.get("start", raw.get("start_sample", 0))
        end = raw.get("end", raw.get("end_sample"))
        allowed = raw.get("allowed", raw.get("permitted"))
        note = str(raw.get("note", ""))
    else:
        raise TypeError(f"unsupported segment specification: {raw!r}")

    normalized_matrix = as_matrix(matrix, f"segment {segment_id!r} matrix", width=speaker_count)
    normalized_start = to_fraction(start, f"segment {segment_id!r} start")
    normalized_end = None
    if end is not None:
        normalized_end = to_fraction(end, f"segment {segment_id!r} end")
        if normalized_end <= normalized_start:
            raise ValueError(
                f"segment {segment_id!r} has end {normalized_end} <= start {normalized_start}"
            )

    normalized_allowed = None
    if allowed is not None:
        normalized_allowed = as_matrix(
            allowed, f"segment {segment_id!r} allowed combinations", width=speaker_count
        )

    return MixSegment(
        id=segment_id,
        matrix=normalized_matrix,
        start=normalized_start,
        end=normalized_end,
        allowed=normalized_allowed,
        note=note,
    )


def _coerce_boundary(raw: BoundaryLike, index: int) -> BoundarySpec:
    if isinstance(raw, BoundarySpec):
        position = to_fraction(raw.position, f"boundary {index + 1} position")
        return BoundarySpec(
            position=position,
            left_segment_id=raw.left_segment_id,
            right_segment_id=raw.right_segment_id,
            policy=raw.policy,
        )
    if isinstance(raw, Mapping):
        position = raw.get("position", raw.get("at", raw.get("sample")))
        if position is None:
            raise ValueError(f"boundary {index + 1} is missing 'position'")
        return BoundarySpec(
            position=to_fraction(position, f"boundary {index + 1} position"),
            left_segment_id=(
                str(raw["left_segment_id"]) if raw.get("left_segment_id") is not None else None
            ),
            right_segment_id=(
                str(raw["right_segment_id"]) if raw.get("right_segment_id") is not None else None
            ),
            policy=str(raw.get("policy", "dual_side")),
        )
    return BoundarySpec(position=to_fraction(raw, f"boundary {index + 1} position"))


def check_remix_safety(
    published_channels: Sequence[tuple[str, Vector | Sequence[Any]]] | Sequence[Vector],
    allowed: Matrix | Sequence[Sequence[RationalLike]],
) -> RemixSafety:
    """Verify that every rational remix of published channels stays permitted.

    It is enough to test that every published channel lies in the permitted
    row span: every linear combination of them then lies in that same subspace.
    The returned basis and violations provide the exact linear evidence.
    """
    permission_matrix = as_matrix(allowed, "allowed public combinations")
    permission_basis = row_space_basis(permission_matrix)

    normalized_channels: list[tuple[str, Vector]] = []
    for index, channel in enumerate(published_channels):
        if isinstance(channel, tuple) and len(channel) == 2 and isinstance(channel[1], Sequence):
            channel_id, vector = channel
            normalized_channels.append((str(channel_id), as_vector(vector, f"channel {channel_id}")))
        else:
            normalized_channels.append((f"channel-{index + 1}", as_vector(channel, f"channel {index + 1}")))

    violations: list[RemixViolation] = []
    for channel_id, vector in normalized_channels:
        if solve_row_combination(permission_matrix, vector) is None:
            basis, witness, pairing = orthogonal_obstruction(vector, permission_matrix)
            violations.append(
                RemixViolation(
                    channel_id=channel_id,
                    vector=vector,
                    witness=witness,
                    pairing=pairing,
                )
            )

    published_vectors = tuple(vector for _, vector in normalized_channels)
    published_basis = row_space_basis(published_vectors) if published_vectors else ()
    return RemixSafety(
        safe=not violations,
        channel_ids=tuple(channel_id for channel_id, _ in normalized_channels),
        published_span_basis=published_basis,
        permission_span_basis=permission_basis,
        violations=tuple(violations),
    )


def evaluate_vector_in_segment(
    vector: Vector,
    segment: MixSegment,
    global_allowed: Matrix,
) -> tuple[bool, Vector | None, bool, Vector | None, ObstructionEvidence | None, ObstructionEvidence | None]:
    """Evaluate exact device recovery and permission for one vector/period."""
    recovery_coefficients = solve_row_combination(segment.matrix, vector)  # type: ignore[arg-type]
    recoverable = recovery_coefficients is not None

    recovery_obstruction = None
    if not recoverable:
        basis, witness, pairing = orthogonal_obstruction(vector, segment.matrix)  # type: ignore[arg-type]
        recovery_obstruction = ObstructionEvidence(
            space_id=f"device-rows:{segment.id}",
            basis=basis,
            witness=witness,
            pairing=pairing,
            meaning="requested coefficient vector is not a rational combination of recorded rows",
        )

    permission_matrix = segment.allowed if segment.allowed is not None else global_allowed
    permission_coefficients = solve_row_combination(permission_matrix, vector)  # type: ignore[arg-type]
    permitted = permission_coefficients is not None

    permission_obstruction = None
    if not permitted:
        basis, witness, pairing = orthogonal_obstruction(vector, permission_matrix)  # type: ignore[arg-type]
        permission_obstruction = ObstructionEvidence(
            space_id=f"allowed-combinations:{segment.id if segment.allowed is not None else 'global'}",
            basis=basis,
            witness=witness,
            pairing=pairing,
            meaning="requested coefficient vector is outside the licensed speaker-combination span",
        )

    return (
        recoverable,
        recovery_coefficients,
        permitted,
        permission_coefficients,
        recovery_obstruction,
        permission_obstruction,
    )


def _resolve_boundary_sides(
    boundary: BoundarySpec, segments: Sequence[MixSegment]
) -> tuple[str | None, str | None]:
    by_id = {segment.id: segment for segment in segments}
    left_id = boundary.left_segment_id
    right_id = boundary.right_segment_id

    if left_id is not None and left_id not in by_id:
        raise ValueError(f"boundary references unknown left segment {left_id!r}")
    if right_id is not None and right_id not in by_id:
        raise ValueError(f"boundary references unknown right segment {right_id!r}")

    position = boundary.position
    if left_id is None:
        ending = [segment for segment in segments if segment.end == position]
        if ending:
            left_id = ending[-1].id
        else:
            containing = [
                segment
                for segment in segments
                if segment.start < position and (segment.end is None or segment.end >= position)
            ]
            if containing:
                left_id = max(containing, key=lambda segment: segment.start).id

    if right_id is None:
        starting = [segment for segment in segments if segment.start == position]
        if starting:
            right_id = starting[0].id
        else:
            containing = [
                segment
                for segment in segments
                if segment.start <= position and (segment.end is None or segment.end > position)
            ]
            if containing:
                right_id = min(containing, key=lambda segment: segment.start).id

    return left_id, right_id


def _sample_coverage_issues(
    sample_indices: Sequence[int], segments: Sequence[MixSegment]
) -> tuple[str, ...]:
    issues: list[str] = []
    for sample in sample_indices:
        covering = [
            segment.id
            for segment in segments
            if segment.start <= sample and (segment.end is None or sample < segment.end)
        ]
        if not covering:
            issues.append(f"sample {sample} is not covered by any device-matrix segment")
        elif len(covering) > 1:
            issues.append(f"sample {sample} is covered by overlapping segments: {', '.join(covering)}")
    return tuple(issues)


def authorize(
    requests: Sequence[RequestLike],
    allowed: Matrix | Sequence[Sequence[RationalLike]],
    segments: Sequence[SegmentLike] | None = None,
    *,
    matrix: Matrix | Sequence[Sequence[RationalLike]] | None = None,
    boundaries: Sequence[BoundaryLike] | None = None,
    sample_count: int | None = None,
    sample_positions: Sequence[RationalLike] | None = None,
    cross_boundary_policy: str = "dual_side",
) -> TimelineReport:
    """Authorize and exactly recover all requested voices.

    Parameters
    ----------
    requests:
        Voice requests as vectors, :class:`VoiceRequest`, or mappings with
        ``id`` and ``combination``.
    allowed:
        Rows of licensed public speaker linear combinations.  Their rational
        row span is the permission space.
    segments:
        Ordered :class:`MixSegment` objects or mappings.  Exactly one of
        ``segments`` and ``matrix`` must be supplied.
    matrix:
        Convenience single-period device mixing matrix.  Each row is one
        recorded device/microphone track in speaker-coefficient coordinates.
    boundaries:
        Optional explicit switch positions.  If omitted, boundaries are derived
        from consecutive segment endpoints.
    sample_count / sample_positions:
        Integer sample-grid positions to audit for coverage.  Fractional switch
        positions automatically produce adjacent-sample dual-side gates.
    cross_boundary_policy:
        ``"dual_side"`` (default) applies both-side checks to boundaries between
        integer sample cells; ``"all_dual"`` also applies them at aligned
        boundaries; ``"grid_only"`` disables extra boundary gates.
    """
    if cross_boundary_policy not in {"dual_side", "all_dual", "grid_only"}:
        raise ValueError(
            "cross_boundary_policy must be 'dual_side', 'all_dual', or 'grid_only'"
        )
    if not requests:
        raise ValueError("at least one downstream voice request is required")

    global_allowed = as_matrix(allowed, "allowed public combinations")
    speaker_count = len(global_allowed[0])
    normalized_requests = tuple(
        _coerce_request(raw, index, speaker_count) for index, raw in enumerate(requests)
    )

    if segments is not None and matrix is not None:
        raise ValueError("pass either 'segments' or 'matrix', not both")
    if segments is None and matrix is None:
        raise ValueError("provide either 'segments' or a single 'matrix'")

    if matrix is not None:
        normalized_segments = (
            _coerce_segment(
                MixSegment(id="device", matrix=matrix, start=Fraction(0), end=None),
                0,
                speaker_count,
            ),
        )
    else:
        assert segments is not None
        normalized_segments = tuple(
            _coerce_segment(raw, index, speaker_count) for index, raw in enumerate(segments)
        )

    segment_ids = [segment.id for segment in normalized_segments]
    if len(set(segment_ids)) != len(segment_ids):
        raise ValueError(f"segment ids must be unique; got {segment_ids}")
    normalized_segments = tuple(sorted(normalized_segments, key=lambda segment: segment.start))
    segments_by_id = {segment.id: segment for segment in normalized_segments}

    if sample_positions is not None:
        sample_indices_list: list[int] = []
        for position in sample_positions:
            rational_position = to_fraction(position, "sample position")
            if rational_position.denominator != 1:
                raise ValueError("sample grid positions must be integer sample indices")
            sample_indices_list.append(int(rational_position))
        sample_indices = tuple(sorted(set(sample_indices_list)))
    elif sample_count is not None:
        if isinstance(sample_count, bool) or not isinstance(sample_count, int) or sample_count < 0:
            raise ValueError("sample_count must be a non-negative integer")
        sample_indices = tuple(range(sample_count))
    else:
        sample_indices = ()

    structural_issues = list(_sample_coverage_issues(sample_indices, normalized_segments))

    if boundaries is not None:
        normalized_boundaries = tuple(
            _coerce_boundary(raw, index) for index, raw in enumerate(boundaries)
        )
    else:
        derived: list[BoundarySpec] = []
        for left, right in zip(normalized_segments, normalized_segments[1:]):
            position = left.end if left.end is not None else right.start
            derived.append(
                BoundarySpec(
                    position=position,
                    left_segment_id=left.id,
                    right_segment_id=right.id,
                    policy=cross_boundary_policy,
                )
            )
        normalized_boundaries = tuple(sorted(derived, key=lambda boundary: boundary.position))

    request_verdicts: list[RequestVerdict] = []
    for request in normalized_requests:
        active_set = None if request.active_segment_ids is None else set(request.active_segment_ids)
        if active_set is not None:
            unknown = active_set - set(segments_by_id)
            if unknown:
                raise ValueError(f"request {request.id!r} references unknown segments {sorted(unknown)}")
        applicable_segments = tuple(
            segment
            for segment in normalized_segments
            if active_set is None or segment.id in active_set
        )
        if not applicable_segments:
            structural_issues.append(f"request {request.id!r} has no applicable segment")

        segment_verdicts: list[SegmentVerdict] = []
        coefficients_by_segment: list[tuple[str, Vector]] = []
        recovery_evidence: list[ObstructionEvidence] = []
        permission_evidence: list[ObstructionEvidence] = []
        all_recoverable = True
        all_permitted = True
        reasons: list[str] = []

        for segment in applicable_segments:
            (
                recoverable,
                coefficients,
                permitted,
                permission_coefficients,
                recovery_obstruction,
                permission_obstruction,
            ) = evaluate_vector_in_segment(request.combination, segment, global_allowed)

            publishable_here = recoverable and permitted
            segment_verdicts.append(
                SegmentVerdict(
                    request_id=request.id,
                    segment_id=segment.id,
                    matrix_shape=(len(segment.matrix), len(segment.matrix[0])),
                    recoverable=recoverable,
                    mix_coefficients=coefficients,
                    recovery_obstruction=recovery_obstruction,
                    permitted=permitted,
                    permission_coefficients=permission_coefficients,
                    permission_obstruction=permission_obstruction,
                    publishable_here=publishable_here,
                )
            )

            if recoverable and coefficients is not None:
                coefficients_by_segment.append((segment.id, coefficients))
            else:
                all_recoverable = False
                if recovery_obstruction is not None:
                    recovery_evidence.append(recovery_obstruction)
                reasons.append(
                    f"request {request.id!r} cannot be exactly generated from rows of "
                    f"segment {segment.id!r}"
                )

            if permitted:
                continue
            all_permitted = False
            if permission_obstruction is not None:
                permission_evidence.append(permission_obstruction)
            reasons.append(
                f"request {request.id!r} is outside the permitted speaker-combination span "
                f"in segment {segment.id!r}"
            )

        boundary_gates: list[BoundaryRequestGate] = []
        for boundary in normalized_boundaries:
            position = boundary.position
            is_fractional = position.denominator != 1
            if cross_boundary_policy == "grid_only":
                continue
            if not is_fractional and cross_boundary_policy != "all_dual":
                continue

            try:
                left_id, right_id = _resolve_boundary_sides(boundary, normalized_segments)
            except ValueError as exc:
                structural_issues.append(str(exc))
                continue

            if active_set is not None and not (
                (left_id is None or left_id in active_set)
                and (right_id is None or right_id in active_set)
            ):
                continue

            left_segment = segments_by_id.get(left_id) if left_id else None
            right_segment = segments_by_id.get(right_id) if right_id else None

            if left_segment is None or right_segment is None:
                gate_reasons = [
                    f"could not resolve both matrix sides at boundary {position} "
                    f"(left={left_id!r}, right={right_id!r})"
                ]
                gate_sample_indices = (
                    (floor(position), floor(position) + 1)
                    if is_fractional
                    else (int(position),)
                )
                gate = BoundaryRequestGate(
                    position=position,
                    kind="between_sample_cells" if is_fractional else "sample_grid_aligned",
                    sample_indices=gate_sample_indices,
                    left_segment_id=left_id,
                    right_segment_id=right_id,
                    left_recoverable=False,
                    right_recoverable=False,
                    left_permitted=False,
                    right_permitted=False,
                    passed=False,
                    reasons=tuple(gate_reasons),
                )
                boundary_gates.append(gate)
                reasons.extend(gate_reasons)
                continue

            left_check = evaluate_vector_in_segment(request.combination, left_segment, global_allowed)
            right_check = evaluate_vector_in_segment(request.combination, right_segment, global_allowed)
            left_recoverable, _, left_permitted, _, _, _ = left_check
            right_recoverable, _, right_permitted, _, _, _ = right_check

            gate_reasons: list[str] = []
            if not left_recoverable:
                gate_reasons.append(f"left side segment {left_segment.id!r} cannot generate request")
            if not right_recoverable:
                gate_reasons.append(f"right side segment {right_segment.id!r} cannot generate request")
            if not left_permitted:
                gate_reasons.append(f"left side permission span rejects request")
            if not right_permitted:
                gate_reasons.append(f"right side permission span rejects request")

            if is_fractional:
                lower = floor(position)
                gate_sample_indices = (lower, lower + 1)
                kind = "between_sample_cells"
            else:
                gate_sample_indices = (int(position),)
                kind = "sample_grid_aligned"

            gate = BoundaryRequestGate(
                position=position,
                kind=kind,
                sample_indices=gate_sample_indices,
                left_segment_id=left_segment.id,
                right_segment_id=right_segment.id,
                left_recoverable=left_recoverable,
                right_recoverable=right_recoverable,
                left_permitted=left_permitted,
                right_permitted=right_permitted,
                passed=not gate_reasons,
                reasons=tuple(gate_reasons),
            )
            boundary_gates.append(gate)
            if gate_reasons:
                reasons.append(
                    f"cross-boundary samples {gate_sample_indices} at switch {position} fail both-side "
                    f"conditions: {'; '.join(gate_reasons)}"
                )

        gate_passed = all(gate.passed for gate in boundary_gates)
        publishable = all_recoverable and all_permitted and gate_passed

        request_verdicts.append(
            RequestVerdict(
                id=request.id,
                combination=request.combination,
                description=request.description,
                exact_recoverable=all_recoverable,
                authorized=all_permitted,
                publishable=publishable,
                segment_verdicts=tuple(segment_verdicts),
                coefficients_by_segment=tuple(coefficients_by_segment),
                boundary_gates=tuple(boundary_gates),
                recovery_evidence=tuple(recovery_evidence),
                permission_evidence=tuple(permission_evidence),
                reasons=tuple(reasons),
            )
        )

    published_channels = [
        (verdict.id, verdict.combination)
        for verdict in request_verdicts
        if verdict.publishable
    ]
    remix_safety = check_remix_safety(published_channels, global_allowed)

    # The remix guarantee is also evaluated period by period.  Segment-specific
    # permission matrices override the global license matrix when supplied.
    segment_remix_safety: list[tuple[str, RemixSafety]] = []
    for segment in normalized_segments:
        segment_permission = (
            segment.allowed if segment.allowed is not None else global_allowed
        )
        segment_channels: list[tuple[str, Vector]] = []
        for verdict in request_verdicts:
            segment_verdict = next(
                (
                    item
                    for item in verdict.segment_verdicts
                    if item.segment_id == segment.id
                ),
                None,
            )
            if segment_verdict is not None and segment_verdict.publishable_here:
                segment_channels.append((verdict.id, verdict.combination))
        segment_safety = check_remix_safety(segment_channels, segment_permission)
        segment_remix_safety.append((segment.id, segment_safety))

    report = TimelineReport(
        speaker_count=speaker_count,
        sample_indices=sample_indices,
        segment_ids=tuple(segment.id for segment in normalized_segments),
        request_verdicts=tuple(request_verdicts),
        remix_safety=remix_safety,
        segment_remix_safety=tuple(segment_remix_safety),
        structural_issues=tuple(structural_issues),
        cross_boundary_policy=cross_boundary_policy,
    )
    return report


def authorize_mix(
    matrix: Matrix | Sequence[Sequence[RationalLike]],
    allowed: Matrix | Sequence[Sequence[RationalLike]],
    requests: Sequence[RequestLike],
    **kwargs: Any,
) -> TimelineReport:
    """Convenience wrapper for the common single-device-matrix case."""
    return authorize(requests, allowed, matrix=matrix, **kwargs)
