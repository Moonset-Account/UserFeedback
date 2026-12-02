"""The storage side: fixed-slot buckets in a binary tree with an audit log.

The storage side only sees bucket-level operations and records the physical
heap address of every bucket it touches.  Its event log is append-only:
even a request that the client later rolls back leaves the operations that
the storage side actually observed.
"""

from __future__ import annotations

from .model import (
    FILLER_BID,
    Block,
    BucketOp,
    depth_of_address,
)


class BucketStorage:
    def __init__(
        self,
        depth: int = 3,
        bucket_capacity: int = 4,
        block_size: int = 32,
        filler_byte: int = 0xA7,
    ):
        if isinstance(depth, bool) or not isinstance(depth, int) or depth < 0:
            raise ValueError("depth must be a non-negative int")
        if isinstance(bucket_capacity, bool) or not isinstance(bucket_capacity, int) or bucket_capacity < 1:
            raise ValueError("bucket_capacity must be a positive int")
        if isinstance(block_size, bool) or not isinstance(block_size, int) or block_size < 1:
            raise ValueError("block_size must be a positive int")
        if not 0 <= filler_byte <= 0xFF:
            raise ValueError("filler_byte must be in [0, 255]")

        self.depth = depth
        self.capacity = bucket_capacity
        self.block_size = block_size
        self.num_leaves = 1 << depth
        self.num_buckets = (1 << (depth + 1)) - 1

        # Shared immutable equal-length filler block for every empty slot.
        self.filler = Block(FILLER_BID, bytes([filler_byte]) * block_size)

        # buckets[address] is always a list of exactly ``capacity`` Blocks.
        self.buckets: list[list[Block]] = [
            [self.filler for _ in range(bucket_capacity)]
            for _ in range(self.num_buckets)
        ]
        self.events: list[BucketOp] = []
        self._seq = 0

    # ------------------------------------------------------------------ ops
    def read_bucket(
        self, address: int, request_id: int, depth: int | None = None,
        phase: str = "read",
    ) -> tuple[BucketOp, list[Block]]:
        """Record and perform a bucket read; return (event, slot blocks)."""
        self._check_address(address)
        if depth is None:
            depth = depth_of_address(address)
        slots = list(self.buckets[address])
        op = BucketOp(
            seq=self._seq,
            request_id=request_id,
            phase=phase,
            depth=depth,
            address=address,
            block_ids=tuple(b.bid for b in slots),
        )
        self._seq += 1
        self.events.append(op)
        return op, slots

    def write_bucket(
        self,
        address: int,
        blocks: list[Block] | tuple[Block, ...],
        request_id: int,
        depth: int | None = None,
        phase: str = "write",
    ) -> BucketOp:
        """Record and perform a bucket write of exactly ``capacity`` blocks."""
        self._check_address(address)
        blocks = tuple(blocks)
        if len(blocks) != self.capacity:
            raise ValueError(
                f"bucket {address} needs exactly {self.capacity} slots, "
                f"got {len(blocks)}"
            )
        for block in blocks:
            if not isinstance(block, Block):
                raise TypeError("bucket slots must be Block instances")
            if len(block.data) != self.block_size:
                raise ValueError(
                    f"block bid={block.bid} has length {len(block.data)} "
                    f"but block_size={self.block_size}"
                )
        if depth is None:
            depth = depth_of_address(address)
        self.buckets[address] = list(blocks)
        op = BucketOp(
            seq=self._seq,
            request_id=request_id,
            phase=phase,
            depth=depth,
            address=address,
            block_ids=tuple(b.bid for b in blocks),
        )
        self._seq += 1
        self.events.append(op)
        return op

    # -------------------------------------------------------------- views
    def compact_sequence(self) -> list[tuple[str, int]]:
        """All recorded storage operations as ``(marker, address)`` pairs."""
        return [op.compact() for op in self.events]

    def ops_for_request(self, request_id: int) -> list[BucketOp]:
        return [op for op in self.events if op.request_id == request_id]

    def _check_address(self, address: int) -> None:
        if not isinstance(address, int) or isinstance(address, bool):
            raise TypeError("address must be an int")
        if not 0 <= address < self.num_buckets:
            raise IndexError(
                f"physical address {address} out of range "
                f"[0, {self.num_buckets}) for depth={self.depth}"
            )
