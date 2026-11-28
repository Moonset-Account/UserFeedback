"""Small helper for constructing event streams in tests and demos.

The builder only fills in event envelopes; it deliberately does *not* decide
whether a receipt is allowed.  Verification results are supplied explicitly, as
the real system would carry them in the stream.
"""

from __future__ import annotations

from typing import List, Optional

from .model import (
    DeviceEvent,
    DeviceRegistration,
    EventKind,
    ReceiptKind,
    ReceiptResult,
)

__all__ = ["EventBuilder"]


class EventBuilder:
    """Assigns increasing ``seq`` values and stable ``event_id`` values."""

    def __init__(self, device_id: str, generation: int = 0, start_seq: int = 0) -> None:
        self.device_id = device_id
        self.generation = generation
        self._seq = start_seq
        self.events: List[DeviceEvent] = []

    def _next(self) -> int:
        seq = self._seq
        self._seq += 1
        return seq

    def register(self, generation: Optional[int] = None) -> DeviceEvent:
        gen = self.generation if generation is None else generation
        seq = self._next()
        ev = DeviceEvent(
            seq=seq,
            event_id=f"{self.device_id}-{seq}-register",
            kind=EventKind.REGISTER,
            device_id=self.device_id,
            generation=gen,
        )
        self.events.append(ev)
        return ev

    def request(self, request_id: str, from_team: str, to_team: str,
                generation: Optional[int] = None) -> DeviceEvent:
        gen = self.generation if generation is None else generation
        seq = self._next()
        ev = DeviceEvent(
            seq=seq,
            event_id=f"{self.device_id}-{seq}-request-{request_id}",
            kind=EventKind.REQUEST,
            device_id=self.device_id,
            generation=gen,
            request_id=request_id,
            from_team=from_team,
            to_team=to_team,
        )
        self.events.append(ev)
        return ev

    def confirm(self, receipt_id: str, kind: ReceiptKind, request_id: str,
                operator_id: str, generation: Optional[int] = None,
                verified: bool = True) -> DeviceEvent:
        gen = self.generation if generation is None else generation
        seq = self._next()
        ev = DeviceEvent(
            seq=seq,
            event_id=f"{self.device_id}-{seq}-confirm-{receipt_id}",
            kind=EventKind.CONFIRM,
            device_id=self.device_id,
            generation=gen,
            receipt=ReceiptResult(
                receipt_id=receipt_id,
                kind=kind,
                request_id=request_id,
                operator_id=operator_id,
                registration=DeviceRegistration(self.device_id, gen),
                verified=verified,
            ),
        )
        self.events.append(ev)
        return ev

    def cancel(self, request_id: str, generation: Optional[int] = None) -> DeviceEvent:
        gen = self.generation if generation is None else generation
        seq = self._next()
        ev = DeviceEvent(
            seq=seq,
            event_id=f"{self.device_id}-{seq}-cancel-{request_id}",
            kind=EventKind.CANCEL,
            device_id=self.device_id,
            generation=gen,
            request_id=request_id,
        )
        self.events.append(ev)
        return ev

    def reopen(self, request_id: str, generation: Optional[int] = None) -> DeviceEvent:
        gen = self.generation if generation is None else generation
        seq = self._next()
        ev = DeviceEvent(
            seq=seq,
            event_id=f"{self.device_id}-{seq}-reopen-{request_id}",
            kind=EventKind.REOPEN,
            device_id=self.device_id,
            generation=gen,
            request_id=request_id,
        )
        self.events.append(ev)
        return ev
