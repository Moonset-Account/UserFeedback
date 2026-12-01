"""Round checkpoints and checkpoint stores.

A checkpoint captures everything needed to resume or to correlate a late
detail response with its round: round id/sequence, the resolved config, the
finite candidate roster, the local confirmed set, per-bucket status and
provisional results, outstanding detail requests and applied responses, and
the final diff once the round is complete.

:class:`JsonCheckpointStore` writes atomically (temp file + ``os.replace``) so
a process restart can reload old rounds and still answer/apply their delayed
detail packets.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import CheckpointError  # noqa: F401  (re-exported for convenience)

# Lifecycle phases.
PHASE_INIT = "init"
PHASE_SUMMARY_RECEIVED = "summary_received"
PHASE_PEELED = "peeled"
PHASE_AWAIT_DETAILS = "await_details"
PHASE_DETAILS_PARTIAL = "details_partial"
PHASE_FINALIZED = "finalized"

CHECKPOINT_FORMAT = "set-reconcile-checkpoints/v1"


@dataclass
class BucketCheckpoint:
    bucket: int
    status: str = "pending"
    provisional: dict[str, int] = field(default_factory=dict)
    review_ok: bool | None = None
    reason: str | None = None
    detail_requested: bool = False
    detail_received: bool = False
    exact_local_only: list[int] = field(default_factory=list)
    exact_peer_only: list[int] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "status": self.status,
            "provisional": {str(k): int(v) for k, v in self.provisional.items()},
            "review_ok": self.review_ok,
            "reason": self.reason,
            "detail_requested": self.detail_requested,
            "detail_received": self.detail_received,
            "exact_local_only": [int(x) for x in self.exact_local_only],
            "exact_peer_only": [int(x) for x in self.exact_peer_only],
            "steps": self.steps,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BucketCheckpoint":
        return cls(
            bucket=int(data["bucket"]),
            status=data.get("status", "pending"),
            provisional={str(k): int(v) for k, v in data.get("provisional", {}).items()},
            review_ok=data.get("review_ok"),
            reason=data.get("reason"),
            detail_requested=bool(data.get("detail_requested", False)),
            detail_received=bool(data.get("detail_received", False)),
            exact_local_only=[int(x) for x in data.get("exact_local_only", [])],
            exact_peer_only=[int(x) for x in data.get("exact_peer_only", [])],
            steps=list(data.get("steps", [])),
        )


@dataclass
class RoundCheckpoint:
    round_id: str
    sequence: int
    broker: str
    phase: str = PHASE_INIT
    revision: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    config: dict[str, Any] = field(default_factory=dict)
    candidates: list[int] = field(default_factory=list)
    local_confirmed: list[int] = field(default_factory=list)
    buckets: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_requests: dict[str, list[int]] = field(default_factory=dict)
    applied_requests: list[str] = field(default_factory=list)
    final_diff: dict[str, Any] | None = None

    def bump(self, phase: str | None = None, *, now: float | None = None) -> None:
        self.revision += 1
        self.updated_at = time.time() if now is None else now
        if phase is not None:
            self.phase = phase

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_id": self.round_id,
            "sequence": self.sequence,
            "broker": self.broker,
            "phase": self.phase,
            "revision": self.revision,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "config": self.config,
            "candidates": [int(x) for x in self.candidates],
            "local_confirmed": [int(x) for x in self.local_confirmed],
            "buckets": {str(k): v for k, v in self.buckets.items()},
            "pending_requests": {
                str(k): [int(b) for b in v] for k, v in self.pending_requests.items()
            },
            "applied_requests": [str(x) for x in self.applied_requests],
            "final_diff": self.final_diff,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RoundCheckpoint":
        return cls(
            round_id=data["round_id"],
            sequence=int(data.get("sequence", 0)),
            broker=data.get("broker", "unknown"),
            phase=data.get("phase", PHASE_INIT),
            revision=int(data.get("revision", 0)),
            created_at=float(data.get("created_at", 0.0)),
            updated_at=float(data.get("updated_at", 0.0)),
            config=dict(data.get("config", {})),
            candidates=[int(x) for x in data.get("candidates", [])],
            local_confirmed=[int(x) for x in data.get("local_confirmed", [])],
            buckets={str(k): dict(v) for k, v in data.get("buckets", {}).items()},
            pending_requests={
                str(k): [int(b) for b in v]
                for k, v in data.get("pending_requests", {}).items()
            },
            applied_requests=[str(x) for x in data.get("applied_requests", [])],
            final_diff=data.get("final_diff"),
        )


class CheckpointStore:
    """Abstract checkpoint storage."""

    def put(self, checkpoint: RoundCheckpoint) -> None:
        raise NotImplementedError

    def get(self, round_id: str) -> RoundCheckpoint | None:
        raise NotImplementedError

    def list_rounds(self) -> list[str]:
        raise NotImplementedError

    def __contains__(self, round_id: object) -> bool:
        return self.get(str(round_id)) is not None


class MemoryCheckpointStore(CheckpointStore):
    """In-process store (default; useful for tests and short-lived brokers)."""

    def __init__(self) -> None:
        self._rounds: dict[str, RoundCheckpoint] = {}

    def put(self, checkpoint: RoundCheckpoint) -> None:
        self._rounds[checkpoint.round_id] = checkpoint

    def get(self, round_id: str) -> RoundCheckpoint | None:
        return self._rounds.get(round_id)

    def list_rounds(self) -> list[str]:
        return sorted(self._rounds)


class JsonCheckpointStore(CheckpointStore):
    """File-backed store with atomic whole-file replacement.

    The file is a JSON document ``{"format": ..., "rounds": {round_id: cp}}``.
    All rounds are retained so a late detail response for an old round can be
    correlated and applied after newer rounds have already progressed.
    """

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self._rounds: dict[str, RoundCheckpoint] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = self.path.read_text(encoding="utf-8")
            payload = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise CheckpointError(f"cannot read checkpoint file {self.path}: {exc}") from exc
        rounds = payload.get("rounds", {}) if isinstance(payload, dict) else {}
        for round_id, data in rounds.items():
            self._rounds[str(round_id)] = RoundCheckpoint.from_dict(data)

    def put(self, checkpoint: RoundCheckpoint) -> None:
        self._rounds[checkpoint.round_id] = checkpoint
        self._flush()

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "format": CHECKPOINT_FORMAT,
            "rounds": {rid: cp.to_dict() for rid, cp in sorted(self._rounds.items())},
        }
        directory = str(self.path.parent)
        fd, tmp_name = tempfile.mkstemp(prefix=".checkpoint-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def get(self, round_id: str) -> RoundCheckpoint | None:
        return self._rounds.get(round_id)

    def list_rounds(self) -> list[str]:
        return sorted(self._rounds)
