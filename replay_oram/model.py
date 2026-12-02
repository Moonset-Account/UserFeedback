"""Core data model: blocks, storage events and request results."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

#: Block number used for equal-length filler (padding) blocks.
FILLER_BID: int = -1


@dataclass(frozen=True, slots=True)
class Block:
    """One fixed-length block.

    Real data blocks have a non-negative :attr:`bid`; filler blocks use
    :data:`FILLER_BID`.  ``data`` is always exactly the session block
    length.  Blocks are immutable: a write replaces the block object.
    """

    bid: int
    data: bytes


@dataclass(frozen=True, slots=True)
class BucketOp:
    """One bucket-level operation as observed by the storage side.

    ``block_ids`` lists the block numbers in slot order (``FILLER_BID``
    marks padding slots).  For a read it is the bucket contents before the
    read; for a write it is the exact slot image written.
    """

    seq: int
    request_id: int
    phase: str  # "read" | "write" | "init_write"
    depth: int
    address: int
    block_ids: tuple[int, ...]

    @property
    def is_read(self) -> bool:
        return self.phase == "read"

    @property
    def real_ids(self) -> tuple[int, ...]:
        return tuple(b for b in self.block_ids if b != FILLER_BID)

    @property
    def filler_count(self) -> int:
        return sum(1 for b in self.block_ids if b == FILLER_BID)

    def compact(self) -> tuple[str, int]:
        """Return ``(phase marker, physical address)``.

        Phase markers: ``R`` bucket read, ``W`` bucket write, ``I`` initial
        provisioning write.
        """
        marker = {"read": "R", "write": "W", "init_write": "I"}.get(
            self.phase, self.phase[0].upper()
        )
        return (marker, self.address)

    def describe(self) -> str:
        ids = ",".join("·" if b == FILLER_BID else str(b) for b in self.block_ids)
        return (
            f"#{self.seq:03d} req={self.request_id} {self.phase:<10} "
            f"d={self.depth} addr={self.address:<3} slots=[{ids}]"
        )


@dataclass(frozen=True, slots=True)
class ClientAnswer:
    """The client-visible outcome of one request."""

    request_id: int
    op: str  # "read" | "write"
    bid: int
    found: bool
    data: Optional[bytes]
    path_leaf: int
    decoy: bool
    tape_leaves: tuple[int, ...]
    stash_size_after: int


@dataclass(frozen=True, slots=True)
class RequestResult:
    """Everything produced by one request.

    ``answer`` is the client result; ``ops`` is the ordered bucket
    read/write sequence seen by the storage side for this request.
    """

    answer: ClientAnswer
    ops: tuple[BucketOp, ...]

    @property
    def found(self) -> bool:
        return self.answer.found

    @property
    def data(self) -> Optional[bytes]:
        return self.answer.data

    @property
    def sequence(self) -> tuple[tuple[str, int], ...]:
        """Compact storage sequence for this request: ``(marker, addr)``."""
        return tuple(op.compact() for op in self.ops)

    def describe_storage(self) -> str:
        return "\n".join(op.describe() for op in self.ops)


@dataclass(frozen=True, slots=True)
class ScriptStep:
    """One scripted request: ``op`` is ``"read"`` or ``"write"``."""

    op: str
    bid: int
    data: Optional[bytes] = None

    @staticmethod
    def coerce(step: "ScriptStep | tuple") -> "ScriptStep":
        if isinstance(step, ScriptStep):
            return step
        if isinstance(step, tuple):
            if len(step) == 2:
                op, bid = step
                return ScriptStep(op, bid, None)
            if len(step) == 3:
                op, bid, data = step
                return ScriptStep(op, bid, data)
        raise TypeError(f"unsupported script step: {step!r}")


@dataclass(slots=True)
class ScriptRun:
    """Result of :meth:`ReplayORAM.run_script`."""

    results: list[RequestResult] = field(default_factory=list)
    failure: Optional[Exception] = None
    failure_index: Optional[int] = None

    @property
    def ok(self) -> bool:
        return self.failure is None

    def client_values(self) -> list[Optional[bytes]]:
        """Client-visible payload for every completed step."""
        return [r.data for r in self.results]


def bucket_address(depth_total: int, leaf: int, depth: int) -> int:
    """Physical heap address of the bucket at ``depth`` on the path to ``leaf``.

    The tree uses zero-based heap indexing: root address ``0``, children of
    address ``a`` are ``2a+1`` and ``2a+2``.  ``depth`` ranges from ``0``
    (root) to ``depth_total`` (leaf level); ``leaf`` ranges from
    ``0`` to ``2**depth_total - 1``.
    """
    if depth_total < 0 or depth < 0 or depth > depth_total:
        raise ValueError(f"bad depth (total={depth_total}, depth={depth})")
    num_leaves = 1 << depth_total
    if not isinstance(leaf, int) or isinstance(leaf, bool):
        raise TypeError("leaf must be an int")
    if not 0 <= leaf < num_leaves:
        raise ValueError(f"leaf {leaf} out of range [0, {num_leaves})")
    return (1 << depth) - 1 + (leaf >> (depth_total - depth))


def path_addresses(leaf: int, depth_total: int) -> list[int]:
    """Root-to-leaf physical bucket addresses for ``leaf``."""
    return [bucket_address(depth_total, leaf, d) for d in range(depth_total + 1)]


def depth_of_address(address: int) -> int:
    """Inverse of heap addressing: depth of a bucket address."""
    if address < 0:
        raise ValueError("address must be non-negative")
    return (address + 1).bit_length() - 1


def make_payload(bid: int, block_size: int) -> bytes:
    """Deterministic exactly-``block_size``-byte synthetic payload for ``bid``."""
    if block_size < 1:
        raise ValueError("block_size must be >= 1")
    return bytes(((bid + i) * 0x9E3779B1 + (i * 0x85EBCA77)) & 0xFF
                 for i in range(block_size))


def coerce_script(script: Sequence["ScriptStep | tuple"]) -> list[ScriptStep]:
    return [ScriptStep.coerce(step) for step in script]
