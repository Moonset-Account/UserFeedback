"""High-level pipeline from time-window records to an SLO assessment."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .buckets import BucketRange
from .domains import RequestDomain, build_request_domains
from .model import Observation, OmittedRequest, SLOAssessment, TimeWindow
from .slo import assess_domains


def solve_windows(
    windows: Sequence[TimeWindow],
    *,
    max_allowed_bucket: int,
    quantile: float | str = 0.95,
    rank: int | None = None,
    bucket_count: int | None = None,
    count_policy: str = "error",
) -> SLOAssessment:
    """Build deduplicated domains from windows and judge the SLO.

    This is the main end-to-end API for the problem's raw data shape.
    """
    domains = build_request_domains(
        windows,
        bucket_count=bucket_count,
        count_policy=count_policy,
    )
    return assess_domains(
        domains,
        max_allowed_bucket=max_allowed_bucket,
        quantile=quantile,
        rank=rank,
    )


def windows_from_dict(payload: Mapping[str, Any]) -> list[TimeWindow]:
    """Parse a small JSON-friendly mapping into :class:`TimeWindow` objects.

    Expected shape::

        {
          "windows": [
            {
              "period": "2026-12-08T00:00",
              "total_requests": 10,
              "sampled": [
                {"request_id": "req-1", "bucket": 2},
                {"request_id": "req-2", "bucket_range": [1, 3]}
              ],
              "omitted": [
                {"request_id": "req-3", "bucket_range": [0, 2]},
                {"bucket_range": [4, 7]}
              ]
            }
          ]
        }
    """
    raw_windows = payload.get("windows")
    if not isinstance(raw_windows, Sequence) or isinstance(raw_windows, (str, bytes)):
        raise ValueError("payload must contain a 'windows' list.")

    windows: list[TimeWindow] = []
    for index, raw_window in enumerate(raw_windows):
        if not isinstance(raw_window, Mapping):
            raise ValueError(f"windows[{index}] must be an object.")
        period = raw_window.get("period", f"window-{index}")
        total = raw_window.get("total_requests")
        if total is None:
            raise ValueError(f"Window {period!r} is missing total_requests.")

        sampled: list[Observation] = []
        for raw_obs in raw_window.get("sampled", ()):
            if not isinstance(raw_obs, Mapping):
                raise ValueError(f"sampled record in window {period!r} must be an object.")
            if "request_id" not in raw_obs:
                raise ValueError(f"sampled record in window {period!r} needs request_id.")
            if raw_obs.get("bucket") is not None:
                observation = Observation(
                    request_id=str(raw_obs["request_id"]),
                    bucket=raw_obs["bucket"],
                    period=raw_obs.get("period", period),
                    source=raw_obs.get("source"),
                )
            else:
                if "bucket_range" not in raw_obs:
                    raise ValueError(
                        f"Sampled record {raw_obs['request_id']!r} needs bucket "
                        "or bucket_range."
                    )
                observation = Observation(
                    request_id=str(raw_obs["request_id"]),
                    bucket_range=BucketRange.parse(raw_obs["bucket_range"]),
                    period=raw_obs.get("period", period),
                    source=raw_obs.get("source"),
                )
            sampled.append(observation)

        omitted: list[OmittedRequest] = []
        for raw_missing in raw_window.get("omitted", ()):
            if not isinstance(raw_missing, Mapping):
                raise ValueError(f"omitted record in window {period!r} must be an object.")
            if "bucket_range" not in raw_missing:
                raise ValueError(
                    f"Omitted request in window {period!r} needs bucket_range."
                )
            omitted.append(
                OmittedRequest(
                    bucket_range=BucketRange.parse(raw_missing["bucket_range"]),
                    request_id=raw_missing.get("request_id"),
                    period=raw_missing.get("period", period),
                    source=raw_missing.get("source"),
                )
            )

        windows.append(
            TimeWindow(
                period=str(period),
                total_requests=int(total),
                sampled=sampled,
                omitted=omitted,
            )
        )
    return windows


def solve_dict(payload: Mapping[str, Any]) -> SLOAssessment:
    """Parse a JSON-friendly payload and return an assessment dictionary-ready object."""
    windows = windows_from_dict(payload)
    max_allowed_bucket = payload.get("max_allowed_bucket")
    if max_allowed_bucket is None:
        raise ValueError("payload must contain max_allowed_bucket.")
    return solve_windows(
        windows,
        max_allowed_bucket=int(max_allowed_bucket),
        quantile=payload.get("quantile", 0.95),
        rank=payload.get("rank"),
        bucket_count=payload.get("bucket_count"),
        count_policy=payload.get("count_policy", "error"),
    )


def domains_from_dict(payload: Mapping[str, Any]) -> list[RequestDomain]:
    """Convenience parser for already-deduplicated domain mappings."""
    domains: list[RequestDomain] = []
    for raw in payload.get("domains", ()):
        domains.append(
            RequestDomain.merge(
                str(raw["request_id"]),
                [BucketRange.parse(raw["bucket_range"])]
                if "bucket_range" in raw
                else [BucketRange(raw["low_bucket"], raw["high_bucket"])],
            )
        )
    return domains
