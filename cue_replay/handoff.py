"""Read-end handoff for a subtitle replay.

A replay has one active *read end* (a consumer connection with its own parser
and receive buffer).  When the reviewer switches read ends -- including while
the old end is parked in the middle of a NOTE remark -- the manager:

1. closes the old read end, dropping its parser and its input buffer
   (``ReadEnd.close`` / ``StreamingCueParser.release``);
2. creates a fresh parser positioned at the handoff byte offset;
3. lets the new end continue from that arbitrary byte.

The fresh block parser cannot promote the NOTE's decoy timeline or a truncated
fragment into a cue, so the switch produces no phantom hints.  Closed ends are
only held through ``weakref`` so callers can observe (via ``gc``) that the old
connection and its input are actually released.
"""

from __future__ import annotations

import gc
import weakref
from dataclasses import dataclass, field
from typing import Optional

from .model import Cue
from .parser import RESUME_BYTE_BUDGET, StreamingCueParser


class ReadEndClosedError(RuntimeError):
    """Raised when data is delivered to a read end that has been handed off."""


@dataclass
class ReadEnd:
    """One consumer connection / read endpoint."""

    name: str
    start_offset: int = 0
    resume_budget: int = RESUME_BYTE_BUDGET
    parser: Optional[StreamingCueParser] = None
    #: Bytes received from the replay source but not yet handed to the parser.
    receive_buffer: bytearray = field(default_factory=bytearray)
    closed: bool = False
    bytes_received: int = 0
    deliveries: int = 0

    def __post_init__(self) -> None:
        if self.parser is None:
            self.parser = StreamingCueParser(start_offset=self.start_offset)

    @property
    def position(self) -> int:
        return self.parser.position if self.parser is not None else self.start_offset

    @property
    def cues(self) -> list[Cue]:
        return self.parser.cues if self.parser is not None else []

    def receive(self, data: bytes | bytearray | str) -> list[Cue]:
        """Deliver raw replay bytes to this read end and return new cues."""
        if self.closed or self.parser is None:
            raise ReadEndClosedError(f"read end {self.name!r} is closed")
        if isinstance(data, str):
            data = data.encode("utf-8")
        data = bytes(data)
        if not data:
            return []
        # The connection's input buffer holds the incoming segment briefly;
        # the parser consumes it immediately, after which the queue is empty.
        self.receive_buffer.extend(data)
        chunk = bytes(self.receive_buffer)
        self.receive_buffer.clear()
        self.bytes_received += len(chunk)
        self.deliveries += 1
        return self.parser.feed(chunk)

    def close(self) -> None:
        """Release the connection and all of its input/parser state."""
        if self.closed:
            return
        self.closed = True
        self.receive_buffer.clear()
        if self.parser is not None:
            self.parser.release()
            self.parser = None


class HandoffManager:
    """Owns the active read end and performs handoffs."""

    def __init__(self, wire: bytes | bytearray, resume_budget: int = RESUME_BYTE_BUDGET) -> None:
        self.wire = bytes(wire)
        self.resume_budget = resume_budget
        self.active: Optional[ReadEnd] = None
        #: Weak references to retired ends; the manager never keeps them alive.
        self.retired: list[weakref.ref] = []
        self.handoff_count = 0

    def open(self, offset: int = 0, name: str = "read-end-0") -> ReadEnd:
        if self.active is not None and not self.active.closed:
            raise RuntimeError("an active read end already exists; hand off first")
        end = ReadEnd(name=name, start_offset=offset, resume_budget=self.resume_budget)
        self.active = end
        return end

    def handoff(self, offset: int, name: Optional[str] = None) -> ReadEnd:
        """Close the current end and open a new one at ``offset``."""
        old = self.active
        if old is not None:
            if not old.closed:
                self.retired.append(weakref.ref(old))
                old.close()
        self.handoff_count += 1
        new_name = name or f"read-end-{self.handoff_count}"
        new = ReadEnd(name=new_name, start_offset=offset, resume_budget=self.resume_budget)
        self.active = new
        return new

    def close_all(self) -> None:
        if self.active is not None:
            self.active.close()
            self.active = None

    def retired_alive(self) -> int:
        return sum(1 for ref in self.retired if ref() is not None)


def force_collect() -> None:
    """Best-effort deterministic garbage collection for release checks."""
    gc.collect()


def mid_note_handoff_scenario(
    wire: bytes,
    handoff_k: int,
    chunk_size_before: int = 0,
    chunk_size_after: int = 64,
) -> dict:
    """Run the canonical "switch read end inside a NOTE" scenario.

    Reader A consumes ``wire[:handoff_k]`` (parked mid-remark).  The manager
    hands off to reader B at ``handoff_k``; B consumes the tail in bounded
    chunks.  Returns observations used by ``verify.py``.
    """
    manager = HandoffManager(wire)
    reader_a = manager.open(offset=0, name="A")

    prefix = wire[:handoff_k]
    if chunk_size_before and chunk_size_before > 0:
        for i in range(0, len(prefix), chunk_size_before):
            reader_a.receive(prefix[i : i + chunk_size_before])
    else:
        reader_a.receive(prefix)

    cues_a = list(reader_a.cues)
    a_parser_ref = weakref.ref(reader_a.parser) if reader_a.parser else None
    a_buffer_len = len(reader_a.receive_buffer)

    reader_b = manager.handoff(handoff_k, name="B")
    old_ref = weakref.ref(reader_a)
    old_parser_ref = a_parser_ref

    tail = wire[handoff_k:]
    cues_b: list[Cue] = []
    if chunk_size_after and chunk_size_after > 0:
        for i in range(0, len(tail), chunk_size_after):
            cues_b.extend(reader_b.receive(tail[i : i + chunk_size_after]))
    else:
        cues_b.extend(reader_b.receive(tail))

    # Drop the test's strong reference and prove the old connection is released.
    del reader_a
    force_collect()
    old_alive = old_ref() is not None
    old_parser_alive = old_parser_ref() is not None if old_parser_ref is not None else False

    manager.close_all()
    return {
        "cues_a": cues_a,
        "cues_b": cues_b,
        "handoff_offset": handoff_k,
        "old_buffer_len_before_close": a_buffer_len,
        "old_connection_alive_after_gc": old_alive,
        "old_parser_alive_after_gc": old_parser_alive,
        "manager_retired_alive": manager.retired_alive(),
        "handoff_count": manager.handoff_count,
        "b_closed": reader_b.closed,
        "b_cues": list(reader_b.cues),
    }
