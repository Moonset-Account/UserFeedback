"""High-level broker-side facade.

A :class:`ReconciliationEndpoint` owns one broker's configuration and
checkpoint store and drives the full protocol for any number of rounds:

* :meth:`open_round` registers the round id, the finite candidate roster and
  this broker's confirmed ids;
* :meth:`build_summary` produces the fixed-size summary to send;
* :meth:`receive_summary` subtracts the peer summary, peels, reviews every
  bucket and records which buckets need exact details;
* :meth:`create_detail_request` / :meth:`answer_detail_request` implement the
  selective detail fallback;
* :meth:`receive_detail_response` correlates the response by round + request id
  against the checkpoint -- including responses for old rounds arriving after
  newer rounds have progressed -- and returns the final add/remove diff.

:func:`reconcile_sets` is an in-process reference driver that runs both sides
and the fallback automatically; it is convenient for tests and local
synthetic validation.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Callable

from .checkpoint import MemoryCheckpointStore, CheckpointStore
from .config import ReconcileConfig
from .errors import DetailProtocolError, ReconcileError
from .messages import DetailRequest, DetailResponse, SummaryMessage
from .round_id import RoundId
from .session import FinalDiff, ReconcileReport, RoundSession


@dataclass
class ReconcileOutcome:
    round_id: str
    result: FinalDiff
    report: ReconcileReport
    detail_buckets: tuple[int, ...]
    used_details: bool

    @property
    def expected_local_only(self) -> frozenset[int]:
        return self.result.local_only

    @property
    def expected_peer_only(self) -> frozenset[int]:
        return self.result.peer_only


class ReconciliationEndpoint:
    """One broker's reconciliation engine with a checkpoint store."""

    def __init__(
        self,
        name: str,
        config: ReconcileConfig | None = None,
        store: CheckpointStore | None = None,
        check_fn: Callable[[int], int] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.name = name
        self.config = config or ReconcileConfig()
        self.store = store or MemoryCheckpointStore()
        self.check_fn = check_fn
        self._clock = clock or time.time
        self._cache: dict[str, RoundSession] = {}

    # -- round lifecycle ----------------------------------------------------

    def open_round(
        self,
        *,
        round_id: str | RoundId | None = None,
        sequence: int | None = None,
        candidates: list[int] | set[int],
        local_confirmed: list[int] | set[int],
        nonce: str | None = None,
        created_at: float | None = None,
    ) -> RoundSession:
        if round_id is None:
            seq = sequence if sequence is not None else len(self.store.list_rounds()) + 1
            rid = RoundId.create(seq, nonce=nonce, created_at=created_at or self._clock())
            rid_str = rid.value
            seq_int = rid.sequence
        elif isinstance(round_id, RoundId):
            rid_str = round_id.value
            seq_int = round_id.sequence
        else:
            rid_str = str(round_id)
            seq_int = sequence if sequence is not None else len(self.store.list_rounds()) + 1

        if self.store.get(rid_str) is not None:
            raise ReconcileError(f"round {rid_str!r} is already open in this checkpoint store")

        session = RoundSession.create(
            round_id=rid_str,
            sequence=seq_int,
            broker=self.name,
            candidates=candidates,
            local_confirmed=local_confirmed,
            config=self.config,
            check_fn=self.check_fn,
            created_at=created_at or self._clock(),
        )
        self.store.put(session.checkpoint())
        self._cache[rid_str] = session
        return session

    def get_round(self, round_id: str | RoundId) -> RoundSession:
        rid = str(round_id)
        cached = self._cache.get(rid)
        if cached is not None:
            return cached
        checkpoint = self.store.get(rid)
        if checkpoint is None:
            from .errors import UnknownRoundError

            raise UnknownRoundError(rid)
        session = RoundSession(checkpoint, self.config, self.check_fn)
        self._cache[rid] = session
        return session

    def list_rounds(self) -> list[str]:
        return self.store.list_rounds()

    def is_finalized(self, round_id: str | RoundId) -> bool:
        return self.get_round(round_id).final_diff is not None

    def final_result(self, round_id: str | RoundId) -> FinalDiff:
        return self.get_round(round_id).final_result()

    def _persist(self, session: RoundSession) -> None:
        self.store.put(session.checkpoint())

    # -- normal summary exchange -------------------------------------------

    def build_summary(self, round_id: str | RoundId) -> SummaryMessage:
        return self.get_round(round_id).local_summary()

    def receive_summary(
        self, round_id: str | RoundId, summary: SummaryMessage
    ) -> ReconcileReport:
        session = self.get_round(round_id)
        report = session.apply_peer_summary(summary)
        self._persist(session)
        return report

    # -- detail fallback ----------------------------------------------------

    def create_detail_request(
        self,
        round_id: str | RoundId,
        buckets: list[int] | tuple[int, ...] | None = None,
    ) -> DetailRequest:
        session = self.get_round(round_id)
        if buckets is None:
            buckets = session.buckets_needing_details()
        buckets = sorted({int(b) for b in buckets})
        if not buckets:
            raise ReconcileError(
                f"no bucket needs details for round {session.round_id}; "
                "all buckets passed bucket-level review"
            )
        for b in buckets:
            if not 0 <= b < self.config.num_buckets:
                raise ReconcileError(f"bucket {b} out of range [0, {self.config.num_buckets})")

        request_id = uuid.uuid4().hex
        request = DetailRequest(
            round_id=session.round_id,
            request_id=request_id,
            buckets=buckets,
            created_at=self._clock(),
        )
        session.mark_detail_requested(request_id, buckets)
        self._persist(session)
        return request

    def answer_detail_request(self, request: DetailRequest) -> DetailResponse:
        """Produce exact bucket details from this broker's checkpointed set.

        Old rounds are answered as long as their checkpoint was retained.
        """
        session = self.get_round(request.round_id)
        buckets: dict[int, list[int]] = {}
        for raw_bucket in request.buckets:
            bucket = int(raw_bucket)
            if not 0 <= bucket < self.config.num_buckets:
                raise ReconcileError(f"detail request references unknown bucket {bucket}")
            buckets[bucket] = session.local_ids_in_bucket(bucket)
        return DetailResponse(
            round_id=request.round_id,
            request_id=request.request_id,
            buckets=buckets,
            responder=self.name,
            created_at=self._clock(),
        )

    def receive_detail_response(self, response: DetailResponse) -> FinalDiff:
        """Apply a detail response and return the round's final diff.

        Idempotent for repeated delivery of the same ``request_id``.  A response
        for an unknown round raises :class:`UnknownRoundError`; a response for
        an unknown request id raises :class:`DetailProtocolError`.
        """
        session = self.get_round(response.round_id)

        if response.request_id in session.applied_requests:
            # Duplicate/late re-delivery of an already applied response.
            return session.final_result()

        if response.request_id not in session.pending_requests:
            raise DetailProtocolError(
                f"detail response request_id {response.request_id!r} is not pending "
                f"for round {response.round_id!r} (applied={session.applied_requests})"
            )

        result = session.apply_detail_response(response)
        self._persist(session)
        if result is None:
            remaining = session.buckets_needing_details()
            raise ReconcileError(
                f"detail response for round {response.round_id} left buckets "
                f"unresolved: {remaining}"
            )
        return result


def reconcile_sets(
    local_ids: set[int] | list[int],
    peer_ids: set[int] | list[int],
    *,
    candidates: set[int] | list[int] | None = None,
    config: ReconcileConfig | None = None,
    round_id: str | RoundId | None = None,
    check_fn: Callable[[int], int] | None = None,
) -> ReconcileOutcome:
    """Run the complete two-broker protocol in-process and return the result.

    This is the reference driver used by the synthetic validation tests.  It
    builds both summaries, performs peel + bucket review on the local side, and
    transparently runs the exact-detail fallback for any bucket that stalls or
    fails review.  The returned :class:`FinalDiff` is always the exact set
    difference (the same result a full detail exchange would produce).
    """
    config = config or ReconcileConfig()
    local_set = {int(x) for x in local_ids}
    peer_set = {int(x) for x in peer_ids}
    if candidates is None:
        candidate_set = set(local_set) | set(peer_set)
    else:
        candidate_set = {int(x) for x in candidates}
    outside = (local_set | peer_set) - candidate_set
    if outside:
        raise ReconcileError(
            f"confirmed ids outside the finite candidate set: {sorted(outside)[:5]}"
        )

    local = ReconciliationEndpoint("local-broker", config, MemoryCheckpointStore(), check_fn)
    peer = ReconciliationEndpoint("peer-broker", config, MemoryCheckpointStore(), check_fn)

    if round_id is None:
        rid = RoundId.create(1, nonce="0" * 32).value
    elif isinstance(round_id, RoundId):
        rid = round_id.value
    else:
        rid = str(round_id)

    local.open_round(round_id=rid, candidates=candidate_set, local_confirmed=local_set)
    peer.open_round(round_id=rid, candidates=candidate_set, local_confirmed=peer_set)

    local_summary = local.build_summary(rid)
    peer_summary = peer.build_summary(rid)

    report = local.receive_summary(rid, peer_summary)
    needed = report.buckets_needing_details()
    detail_buckets: tuple[int, ...] = ()
    if needed:
        request = local.create_detail_request(rid, needed)
        response = peer.answer_detail_request(request)
        local.receive_detail_response(response)
        detail_buckets = tuple(needed)

    result = local.final_result(rid)
    return ReconcileOutcome(
        round_id=rid,
        result=result,
        report=report,
        detail_buckets=detail_buckets,
        used_details=bool(detail_buckets),
    )
