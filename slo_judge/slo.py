"""SLO classification from quantile bucket bounds."""

from __future__ import annotations

from collections.abc import Sequence

from .errors import InvalidInputError
from .model import QuantileBounds, SLOAssessment, SLOVerdict
from .domains import RequestDomain
from .quantile import compute_quantile_bounds


def validate_max_allowed_bucket(max_allowed_bucket: int) -> int:
    if isinstance(max_allowed_bucket, bool) or not isinstance(
        max_allowed_bucket, int
    ):
        raise InvalidInputError("max_allowed_bucket must be an integer bucket index.")
    if max_allowed_bucket < 0:
        raise InvalidInputError("max_allowed_bucket must be >= 0.")
    return max_allowed_bucket


def classify_bounds(
    bounds: QuantileBounds, max_allowed_bucket: int
) -> SLOAssessment:
    """Classify an existing ``QuantileBounds`` result.

    The SLO is met when the selected quantile bucket index is at most
    ``max_allowed_bucket``.  Because ``earliest_bucket`` is the minimum over
    all feasible assignments and ``latest_bucket`` the maximum:

    * ``earliest > limit`` => every feasible assignment breaches;
    * ``latest <= limit`` => every feasible assignment meets;
    * otherwise the data permit both outcomes => sampling is insufficient.
    """
    limit = validate_max_allowed_bucket(max_allowed_bucket)
    low = bounds.earliest_bucket
    high = bounds.latest_bucket
    q_text = _format_quantile(bounds.quantile)
    rank_text = f"one-based rank {bounds.rank} of {bounds.request_count}"

    if low > limit:
        verdict = SLOVerdict.GUARANTEED_BREACH
        reasons = (
            f"Quantile q={q_text} uses {rank_text}; its earliest feasible bucket "
            f"is b{low}, already above SLO maximum allowed bucket b{limit}.",
            f"The earliest witness assignment has quantile bucket "
            f"b{bounds.earliest_assignment.quantile_bucket}; therefore every "
            "feasible bucket assignment breaches the bucket SLO.",
        )
    elif high <= limit:
        verdict = SLOVerdict.GUARANTEED_MEET
        reasons = (
            f"Quantile q={q_text} uses {rank_text}; its latest feasible bucket "
            f"is b{high}, within SLO maximum allowed bucket b{limit}.",
            f"The latest witness assignment has quantile bucket "
            f"b{bounds.latest_assignment.quantile_bucket}; therefore every "
            "feasible bucket assignment meets the bucket SLO.",
        )
    else:
        verdict = SLOVerdict.INSUFFICIENT_SAMPLING
        reasons = (
            f"Quantile q={q_text} can be in buckets b{low} through b{high}; "
            f"SLO allows only buckets <= b{limit}.",
            f"The earliest witness yields b{bounds.earliest_assignment.quantile_bucket} "
            "and meets the SLO, while the latest witness yields "
            f"b{bounds.latest_assignment.quantile_bucket} and breaches it.",
            "The retained constraints do not narrow the quantile enough; "
            "more sampled requests or tighter omitted-request ranges are needed.",
        )

    return SLOAssessment(
        verdict=verdict,
        max_allowed_bucket=limit,
        bounds=bounds,
        reasons=reasons,
    )


def assess_domains(
    domains: Sequence[RequestDomain],
    max_allowed_bucket: int,
    quantile: float | str = 0.95,
    *,
    rank: int | None = None,
) -> SLOAssessment:
    """Compute bounds for deduplicated domains and classify the SLO."""
    bounds = compute_quantile_bounds(domains, quantile, rank=rank)
    return classify_bounds(bounds, max_allowed_bucket)


def _format_quantile(quantile: float) -> str:
    if quantile.is_integer():
        return str(int(quantile))
    return f"{quantile:g}"
