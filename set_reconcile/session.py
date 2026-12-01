"""Per-round runtime state and orchestration of the reconciliation flow."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .celltable import build_bucket_table, build_summary, group_candidates
from .checkpoint import (
    BucketCheckpoint,
    PHASE_AWAIT_DETAILS,
    PHASE_DETAILS_PARTIAL,
    PHASE_FINALIZED,
    PHASE_PEELED,
    RoundCheckpoint,
)
from .config import ReconcileConfig
from .decoder import (
    decode_bucket,
    exact_bucket_diff,
    review_bucket,
    subtract_cells,
)
from .errors import ConfigError, ReconcileError, RoundNotFinalizedError
from .messages import DetailResponse, SummaryMessage

# Bucket runtime statuses.
STATUS_PENDING = "pending"
STATUS_VERIFIED = "verified"  # peeled zero AND bucket list digest matched
STATUS_NEEDS_DETAILS = "needs_details"  # stall/conflict or digest mismatch
STATUS_DETAILS_APPLIED = "details_applied"  # exact detail response merged


@dataclass
class BucketRuntime:
    bucket: int
    status: str = STATUS_PENDING
    provisional: dict[int, int] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    review_ok: bool | None = None
    reason: str | None = None
    detail_requested: bool = False
    detail_received: bool = False
    exact_local_only: set[int] = field(default_factory=set)
    exact_peer_only: set[int] = field(default_factory=set)
    source: str | None = None  # "summary_review" | "details"

    def to_checkpoint(self) -> BucketCheckpoint:
        return BucketCheckpoint(
            bucket=self.bucket,
            status=self.status,
            provisional=dict(self.provisional),
            review_ok=self.review_ok,
            reason=self.reason,
            detail_requested=self.detail_requested,
            detail_received=self.detail_received,
            exact_local_only=sorted(self.exact_local_only),
            exact_peer_only=sorted(self.exact_peer_only),
            steps=self.steps,
        )

    @classmethod
    def from_checkpoint(cls, data: dict[str, Any]) -> "BucketRuntime":
        cp = BucketCheckpoint.from_dict(data)
        return cls(
            bucket=cp.bucket,
            status=cp.status,
            provisional={int(k): int(v) for k, v in cp.provisional.items()},
            steps=list(cp.steps),
            review_ok=cp.review_ok,
            reason=cp.reason,
            detail_requested=cp.detail_requested,
            detail_received=cp.detail_received,
            exact_local_only=set(cp.exact_local_only),
            exact_peer_only=set(cp.exact_peer_only),
            source="details" if cp.status == STATUS_DETAILS_APPLIED else (
                "summary_review" if cp.status == STATUS_VERIFIED else None
            ),
        )


@dataclass
class BucketReport:
    bucket: int
    status: str
    reason: str | None
    provisional: dict[int, int]
    review_ok: bool | None
    steps: list[dict[str, Any]]


@dataclass
class ReconcileReport:
    round_id: str
    fingerprint_ok: bool
    buckets: list[BucketReport]

    def bucket_report(self, bucket: int) -> BucketReport:
        for report in self.buckets:
            if report.bucket == bucket:
                return report
        raise KeyError(f"no report for bucket {bucket}")

    def buckets_needing_details(self) -> list[int]:
        return sorted(r.bucket for r in self.buckets if r.status == STATUS_NEEDS_DETAILS)

    def verified_buckets(self) -> list[int]:
        return sorted(r.bucket for r in self.buckets if r.status == STATUS_VERIFIED)

    def all_resolved(self) -> bool:
        return all(r.status in (STATUS_VERIFIED, STATUS_DETAILS_APPLIED) for r in self.buckets)


@dataclass(frozen=True)
class FinalDiff:
    """The final add/remove result for one round, identical to exact details."""

    round_id: str
    local_only: frozenset[int]
    peer_only: frozenset[int]
    by_bucket: dict[int, tuple[frozenset[int], frozenset[int]]]
    sources: dict[int, str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "round_id": self.round_id,
            "local_only": sorted(self.local_only),
            "peer_only": sorted(self.peer_only),
            "by_bucket": {
                str(b): {"local_only": sorted(lo), "peer_only": sorted(po)}
                for b, (lo, po) in sorted(self.by_bucket.items())
            },
            "sources": {str(b): s for b, s in sorted(self.sources.items())},
        }

    def directed_pairs(self) -> tuple[set[int], set[int]]:
        """Return ``(local_only, peer_only)`` as mutable sets."""
        return set(self.local_only), set(self.peer_only)


CheckFn = Callable[[int], int]


class RoundSession:
    """Runtime state for one round on one broker."""

    def __init__(
        self,
        checkpoint: RoundCheckpoint,
        config: ReconcileConfig,
        check_fn: CheckFn | None = None,
    ):
        self.cp = checkpoint
        self.config = config
        self.check_fn = check_fn
        self.round_id = checkpoint.round_id
        self.sequence = checkpoint.sequence
        self.broker = checkpoint.broker

        self.candidates: list[int] = sorted(int(x) for x in checkpoint.candidates)
        self.local_confirmed: set[int] = {int(x) for x in checkpoint.local_confirmed}

        self.candidate_groups: list[list[int]] = group_candidates(self.candidates, config)
        self.local_by_bucket: dict[int, set[int]] = {
            b: {
                x
                for x in self.local_confirmed
                if config.bucket_rule.bucket_for(x) == b
            }
            for b in range(config.num_buckets)
        }

        self.buckets: dict[int, BucketRuntime] = {
            b: BucketRuntime(b) for b in range(config.num_buckets)
        }
        for raw in checkpoint.buckets.values():
            runtime = BucketRuntime.from_checkpoint(raw)
            if runtime.bucket in self.buckets:
                self.buckets[runtime.bucket] = runtime

        self.pending_requests: dict[str, list[int]] = {
            k: [int(b) for b in v] for k, v in checkpoint.pending_requests.items()
        }
        self.applied_requests: list[str] = list(checkpoint.applied_requests)

        self.final_diff: FinalDiff | None = None
        if checkpoint.final_diff is not None:
            data = checkpoint.final_diff
            by_bucket: dict[int, tuple[frozenset[int], frozenset[int]]] = {}
            for b_str, pair in data.get("by_bucket", {}).items():
                by_bucket[int(b_str)] = (
                    frozenset(pair.get("local_only", [])),
                    frozenset(pair.get("peer_only", [])),
                )
            sources = {int(k): str(v) for k, v in data.get("sources", {}).items()}
            self.final_diff = FinalDiff(
                round_id=data["round_id"],
                local_only=frozenset(data.get("local_only", [])),
                peer_only=frozenset(data.get("peer_only", [])),
                by_bucket=by_bucket,
                sources=sources,
            )

        self._local_summary_cache: SummaryMessage | None = None

    # -- construction / persistence ---------------------------------------

    @classmethod
    def create(
        cls,
        *,
        round_id: str,
        sequence: int,
        broker: str,
        candidates: list[int] | set[int],
        local_confirmed: list[int] | set[int],
        config: ReconcileConfig,
        check_fn: CheckFn | None = None,
        created_at: float | None = None,
    ) -> "RoundSession":
        candidate_list = sorted(set(int(x) for x in candidates))
        confirmed_set = {int(x) for x in local_confirmed}
        candidate_set = set(candidate_list)
        outside = confirmed_set - candidate_set
        if outside:
            raise ConfigError(
                f"confirmed ids {sorted(outside)[:5]} are outside the round "
                f"{round_id} finite candidate set"
            )
        # Validate id range through the config.
        group_candidates(candidate_list, config)
        cp = RoundCheckpoint(
            round_id=str(round_id),
            sequence=int(sequence),
            broker=broker,
            phase="init",
            revision=0,
            created_at=time.time() if created_at is None else float(created_at),
            updated_at=time.time() if created_at is None else float(created_at),
            config=config.to_dict(),
            candidates=candidate_list,
            local_confirmed=sorted(confirmed_set),
        )
        return cls(cp, config, check_fn)

    def checkpoint(self) -> RoundCheckpoint:
        self.cp.buckets = {
            str(b): rt.to_checkpoint().to_dict() for b, rt in sorted(self.buckets.items())
        }
        self.cp.pending_requests = dict(self.pending_requests)
        self.cp.applied_requests = list(self.applied_requests)
        if self.final_diff is not None:
            self.cp.final_diff = self.final_diff.as_dict()
        return self.cp

    # -- local summary ------------------------------------------------------

    def local_summary(self) -> SummaryMessage:
        if self._local_summary_cache is None:
            self._local_summary_cache = build_summary(
                round_id=self.round_id,
                candidates=self.candidates,
                confirmed=self.local_confirmed,
                config=self.config,
                check_fn=self.check_fn,
            )
        return self._local_summary_cache

    def local_ids_in_bucket(self, bucket: int) -> list[int]:
        return sorted(self.local_by_bucket[bucket])

    # -- summary processing -------------------------------------------------

    def apply_peer_summary(self, summary: SummaryMessage) -> ReconcileReport:
        if summary.config_fingerprint != self.config.fingerprint():
            raise ConfigError(
                f"config fingerprint mismatch for round {self.round_id}: "
                f"peer={summary.config_fingerprint} local={self.config.fingerprint()}"
            )
        peer_by_bucket = {bs.bucket: bs for bs in summary.buckets}
        expected = set(range(self.config.num_buckets))
        missing = expected - set(peer_by_bucket)
        if missing:
            raise ReconcileError(
                f"summary for round {self.round_id} misses buckets {sorted(missing)}"
            )
        extra = set(peer_by_bucket) - expected
        if extra and extra:
            raise ReconcileError(
                f"summary for round {self.round_id} has unknown buckets {sorted(extra)}"
            )

        reports: list[BucketReport] = []
        for bucket in range(self.config.num_buckets):
            peer_bucket = peer_by_bucket[bucket]
            if len(peer_bucket.cells) != self.config.cells_per_bucket:
                raise ReconcileError(
                    f"bucket {bucket} cell count {len(peer_bucket.cells)} != "
                    f"config {self.config.cells_per_bucket}"
                )

            local_table = build_bucket_table(
                round_id=self.round_id,
                bucket=bucket,
                candidates_in_bucket=self.candidate_groups[bucket],
                confirmed_ids=self.local_by_bucket[bucket],
                config=self.config,
                check_fn=self.check_fn,
            )
            delta = subtract_cells(local_table.cells, peer_bucket.cells)

            result = decode_bucket(
                bucket=bucket,
                delta=delta,
                candidates_in_bucket=self.candidate_groups[bucket],
                config=self.config,
                check_fn=self.check_fn,
            )

            runtime = self.buckets[bucket]
            runtime.steps = [
                {
                    "id": step.id,
                    "side": step.side,
                    "cell": step.cell,
                    "duplicate": step.duplicate,
                }
                for step in result.steps
            ]
            runtime.provisional = dict(result.provisional)

            if result.decoded_zero and peer_bucket.list_digest is not None:
                review = review_bucket(
                    round_id=self.round_id,
                    bucket=bucket,
                    candidates_in_bucket=self.candidate_groups[bucket],
                    local_ids=self.local_by_bucket[bucket],
                    provisional=result.provisional,
                    received_digest=peer_bucket.list_digest,
                )
                runtime.review_ok = review.ok
                if review.ok:
                    runtime.status = STATUS_VERIFIED
                    runtime.reason = None
                    runtime.source = "summary_review"
                else:
                    runtime.status = STATUS_NEEDS_DETAILS
                    runtime.reason = review.reason
                    runtime.source = None
            else:
                runtime.review_ok = False
                runtime.status = STATUS_NEEDS_DETAILS
                runtime.reason = result.reason or "decode did not reach zero"
                runtime.source = None

            reports.append(
                BucketReport(
                    bucket=bucket,
                    status=runtime.status,
                    reason=runtime.reason,
                    provisional=dict(runtime.provisional),
                    review_ok=runtime.review_ok,
                    steps=list(runtime.steps),
                )
            )

        self.cp.bump(PHASE_PEELED)
        # If every bucket passed bucket-level review, the peeled candidates
        # are now confirmed and the round can be finalized without details.
        self.maybe_finalize()
        return ReconcileReport(
            round_id=self.round_id,
            fingerprint_ok=True,
            buckets=reports,
        )

    def buckets_needing_details(self) -> list[int]:
        return sorted(
            b for b, rt in self.buckets.items() if rt.status == STATUS_NEEDS_DETAILS
        )

    # -- detail fallback ----------------------------------------------------

    def mark_detail_requested(self, request_id: str, buckets: list[int]) -> None:
        self.pending_requests[request_id] = sorted(int(b) for b in buckets)
        for b in buckets:
            self.buckets[int(b)].detail_requested = True
        self.cp.bump(PHASE_AWAIT_DETAILS)

    def apply_detail_response(self, response: DetailResponse) -> FinalDiff | None:
        if response.round_id != self.round_id:
            raise ReconcileError(
                f"detail response round {response.round_id!r} does not match "
                f"session round {self.round_id!r}"
            )
        for raw_bucket, ids in response.buckets.items():
            bucket = int(raw_bucket)
            if not 0 <= bucket < self.config.num_buckets:
                raise ReconcileError(f"detail response references unknown bucket {bucket}")
            candidate_set = set(self.candidate_groups[bucket])
            for raw_id in ids:
                x = int(raw_id)
                if x not in candidate_set:
                    raise ReconcileError(
                        f"detail response for round {self.round_id} bucket {bucket} "
                        f"contains id {x} outside the finite candidate set"
                    )
                if self.config.bucket_rule.bucket_for(x) != bucket:
                    raise ReconcileError(
                        f"detail id {x} is not routed to bucket {bucket}"
                    )

            local_only, peer_only = exact_bucket_diff(
                self.local_by_bucket[bucket], ids
            )
            runtime = self.buckets[bucket]
            runtime.status = STATUS_DETAILS_APPLIED
            runtime.exact_local_only = local_only
            runtime.exact_peer_only = peer_only
            runtime.detail_received = True
            runtime.reason = None
            runtime.source = "details"
            # Exact details supersede any provisional peeling for this bucket.
            runtime.provisional = {}
            runtime.review_ok = None

        self.applied_requests.append(response.request_id)
        self.pending_requests.pop(response.request_id, None)
        self.cp.bump(PHASE_DETAILS_PARTIAL)
        return self.maybe_finalize()

    def maybe_finalize(self) -> FinalDiff | None:
        if any(
            rt.status not in (STATUS_VERIFIED, STATUS_DETAILS_APPLIED)
            for rt in self.buckets.values()
        ):
            return None

        local_only: set[int] = set()
        peer_only: set[int] = set()
        by_bucket: dict[int, tuple[frozenset[int], frozenset[int]]] = {}
        sources: dict[int, str] = {}

        for bucket, runtime in sorted(self.buckets.items()):
            if runtime.status == STATUS_VERIFIED:
                blo = {x for x, side in runtime.provisional.items() if side == 1}
                bpo = {x for x, side in runtime.provisional.items() if side == -1}
                sources[bucket] = "summary_review"
            else:
                blo = set(runtime.exact_local_only)
                bpo = set(runtime.exact_peer_only)
                sources[bucket] = "details"
            by_bucket[bucket] = (frozenset(blo), frozenset(bpo))
            local_only |= blo
            peer_only |= bpo

        self.final_diff = FinalDiff(
            round_id=self.round_id,
            local_only=frozenset(local_only),
            peer_only=frozenset(peer_only),
            by_bucket=by_bucket,
            sources=sources,
        )
        self.cp.bump(PHASE_FINALIZED)
        return self.final_diff

    def final_result(self) -> FinalDiff:
        if self.final_diff is None:
            raise RoundNotFinalizedError(
                f"round {self.round_id} is not finalized yet; "
                f"bucket statuses: "
                f"{ {b: rt.status for b, rt in sorted(self.buckets.items())} }"
            )
        return self.final_diff
