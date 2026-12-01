"""Protocol messages exchanged between the two brokers.

* :class:`SummaryMessage` -- the normally exchanged fixed-size digest bundle
  (one :class:`BucketSummary` per configured bucket);
* :class:`DetailRequest` / :class:`DetailResponse` -- exact bucket detail
  fallback, correlated by ``(round_id, request_id)``.

Every message has a canonical JSON representation (used by checkpoints and
tests) and summaries additionally have a compact fixed-layout binary codec in
:mod:`set_reconcile.codec`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .celltable import Cell
from .digest import ListDigest

PROTOCOL_NAME = "set-reconcile/v1"


@dataclass
class BucketSummary:
    bucket: int
    cells: list[Cell] = field(default_factory=list)
    list_digest: ListDigest | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "cells": [c.to_dict() for c in self.cells],
            "list_digest": self.list_digest.to_dict() if self.list_digest else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BucketSummary":
        return cls(
            bucket=int(data["bucket"]),
            cells=[Cell.from_dict(c) for c in data.get("cells", [])],
            list_digest=ListDigest.from_dict(data["list_digest"])
            if data.get("list_digest") is not None
            else None,
        )


@dataclass
class SummaryMessage:
    round_id: str
    config_fingerprint: str
    buckets: list[BucketSummary] = field(default_factory=list)
    cells_per_bucket: int = 0
    protocol: str = PROTOCOL_NAME

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol,
            "round_id": self.round_id,
            "config_fingerprint": self.config_fingerprint,
            "cells_per_bucket": self.cells_per_bucket,
            "buckets": [b.to_dict() for b in self.buckets],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SummaryMessage":
        return cls(
            protocol=data.get("protocol", PROTOCOL_NAME),
            round_id=data["round_id"],
            config_fingerprint=data["config_fingerprint"],
            cells_per_bucket=int(data.get("cells_per_bucket", 0)),
            buckets=[BucketSummary.from_dict(b) for b in data.get("buckets", [])],
        )

    def to_bytes(self) -> bytes:
        from .codec import encode_summary

        return encode_summary(self)

    @classmethod
    def from_bytes(cls, data: bytes) -> "SummaryMessage":
        from .codec import decode_summary

        return decode_summary(data)


@dataclass
class DetailRequest:
    round_id: str
    request_id: str
    buckets: list[int] = field(default_factory=list)
    created_at: float = 0.0
    kind: str = "detail_request"

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = time.time()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "round_id": self.round_id,
            "request_id": self.request_id,
            "buckets": [int(b) for b in self.buckets],
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DetailRequest":
        return cls(
            round_id=data["round_id"],
            request_id=data["request_id"],
            buckets=[int(b) for b in data.get("buckets", [])],
            created_at=float(data.get("created_at", 0.0)),
            kind=data.get("kind", "detail_request"),
        )


@dataclass
class DetailResponse:
    round_id: str
    request_id: str
    buckets: dict[int, list[int]] = field(default_factory=dict)
    responder: str | None = None
    created_at: float = 0.0
    kind: str = "detail_response"

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = time.time()
        self.buckets = {int(b): [int(x) for x in ids] for b, ids in self.buckets.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "round_id": self.round_id,
            "request_id": self.request_id,
            "buckets": {str(b): list(ids) for b, ids in self.buckets.items()},
            "responder": self.responder,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DetailResponse":
        return cls(
            round_id=data["round_id"],
            request_id=data["request_id"],
            buckets={int(b): [int(x) for x in ids] for b, ids in data.get("buckets", {}).items()},
            responder=data.get("responder"),
            created_at=float(data.get("created_at", 0.0)),
            kind=data.get("kind", "detail_response"),
        )
