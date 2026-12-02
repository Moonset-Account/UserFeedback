"""Replayable bucket-tree read/write engine.

Protocol summary (see README for the full contract):

1. A request names one block number and an operation (``read``/``write``).
2. If the client position map knows the block, the request reads the whole
   root-to-leaf path of its currently mapped leaf (root -> leaf order).
   Otherwise the next leaf of the deterministic random tape is consumed as
   a decoy path and the query returns "not found".
3. All real blocks found in the path buckets are merged into the client
   staging area (the buckets are fully rewritten afterwards).
4. The requested block is located (path or pre-existing stash); a write
   replaces its fixed-length payload.  A known block is reassigned to the
   next tape leaf after the path read, exactly as specified.
5. Write-back runs from the leaf level up to the root.  At each path bucket
   it takes the eligible staged blocks whose mapped leaf lies in that
   bucket's subtree, orders them by block number and fills up to
   ``bucket_capacity`` slots; remaining slots become equal-length filler.
   Thus every block is placed into the deepest bucket on the current path
   that it is allowed to reach.
6. If after maximal write-back more real blocks remain in the staging area
   than ``stash_capacity`` allows, :class:`StashCapacityError` is raised and
   the tree contents, position map, stash and tape cursor are restored to
   the pre-request snapshot.  Replaying the same input reproduces the same
   failure point.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Optional, Union

from .errors import ReplayORAMError, StashCapacityError
from .model import (
    FILLER_BID,
    Block,
    ClientAnswer,
    RequestResult,
    ScriptRun,
    ScriptStep,
    bucket_address,
    coerce_script,
    depth_of_address,
    path_addresses,
)
from .storage import BucketStorage
from .tape import RandomTape

InitialBlocks = Union[Mapping[int, bytes], Sequence[tuple[int, bytes]], None]


class ReplayORAM:
    def __init__(
        self,
        depth: int = 3,
        bucket_capacity: int = 4,
        block_size: int = 32,
        tape: Sequence[int] | RandomTape = (),
        initial_blocks: InitialBlocks = None,
        stash_capacity: Optional[int] = None,
        filler_byte: int = 0xA7,
    ):
        self.depth = depth
        self.bucket_capacity = bucket_capacity
        self.block_size = block_size
        self.num_leaves = 1 << depth

        if stash_capacity is not None:
            if isinstance(stash_capacity, bool) or not isinstance(stash_capacity, int):
                raise TypeError("stash_capacity must be an int or None")
            if stash_capacity < 0:
                raise ValueError("stash_capacity must be >= 0")
        self.stash_capacity = stash_capacity

        self.storage = BucketStorage(
            depth=depth,
            bucket_capacity=bucket_capacity,
            block_size=block_size,
            filler_byte=filler_byte,
        )
        self.tape = tape if isinstance(tape, RandomTape) else RandomTape(tape)

        #: Client-side block-number -> leaf position map.
        self.position: dict[int, int] = {}
        #: Client staging area: real blocks not currently stored in buckets.
        self.stash: list[Block] = []

        self._request_seq = 0

        if initial_blocks is not None:
            self._load_initial(initial_blocks)

    # ---------------------------------------------------------- setup/load
    def _load_initial(self, initial_blocks: InitialBlocks) -> None:
        if isinstance(initial_blocks, Mapping):
            items = list(initial_blocks.items())
        else:
            items = list(initial_blocks)
        # Deterministic order: block numbers ascending.
        items.sort(key=lambda kv: kv[0])

        occupancy = [0] * self.storage.num_buckets
        for bid, data in items:
            self._validate_bid(bid)
            self._validate_payload(data)
            leaf = bid % self.num_leaves
            block = Block(bid, bytes(data))
            placed = False
            # Deepest bucket on the leaf path with a free slot first.
            for d in range(self.depth, -1, -1):
                addr = bucket_address(self.depth, leaf, d)
                if occupancy[addr] < self.bucket_capacity:
                    slots = self.storage.buckets[addr]
                    slots[occupancy[addr]] = block
                    occupancy[addr] += 1
                    self.position[bid] = leaf
                    placed = True
                    break
            if not placed:
                raise ReplayORAMError(
                    f"initial batch of {len(items)} blocks exceeds total "
                    f"tree capacity {self.storage.num_buckets * self.bucket_capacity}"
                )

        # Normalize every bucket: real blocks sorted by block number in the
        # leading slots, equal-length filler in the trailing slots.  Emit
        # provisioning writes so the storage audit shows the initial image.
        for addr in range(self.storage.num_buckets):
            slots = self.storage.buckets[addr]
            real = sorted(
                (b for b in slots if b.bid != FILLER_BID),
                key=lambda b: b.bid,
            )
            final_slots: list[Block] = list(real)
            final_slots.extend(
                [self.storage.filler] * (self.bucket_capacity - len(real))
            )
            self.storage.write_bucket(
                addr, final_slots, request_id=-1,
                depth=depth_of_address(addr), phase="init_write",
            )

    # ------------------------------------------------------------- public API
    def read(self, bid: int) -> RequestResult:
        """Execute a read request for ``bid``; returns client result + trace."""
        return self.execute("read", bid)

    def write(self, bid: int, data: bytes) -> RequestResult:
        """Execute a write request updating ``bid`` to the fixed-length ``data``."""
        return self.execute("write", bid, data)

    def execute(
        self,
        op: str,
        bid: int,
        data: Optional[bytes] = None,
        *,
        request_id: Optional[int] = None,
    ) -> RequestResult:
        """Run one request with atomic rollback on any failure.

        On :class:`StashCapacityError` the session state is restored to the
        pre-request snapshot before the exception propagates.
        """
        if op not in ("read", "write"):
            raise ValueError(f"unknown op {op!r}; expected 'read' or 'write'")
        self._validate_bid(bid)
        if op == "write":
            self._validate_payload(data)
        elif data is not None:
            raise ValueError("read requests do not carry data")

        if request_id is None:
            request_id = self._request_seq
            self._request_seq += 1

        snapshot = self._snapshot()
        attempt_ops: list = []
        try:
            return self._execute_request(request_id, op, bid, data, attempt_ops)
        except Exception:
            # Atomicity contract: data tree, position map, stash and tape
            # cursor all return to the state before this request.  The
            # append-only storage event log is intentionally NOT rolled back.
            self._restore(snapshot)
            raise

    def run_script(self, script: Sequence[ScriptStep | tuple]) -> ScriptRun:
        """Run a deterministic script of ``(op, bid[, data])`` steps.

        The first :class:`StashCapacityError` stops the script (the failed
        request has already been rolled back) and is returned in the
        :class:`ScriptRun`.
        """
        steps = coerce_script(script)
        run = ScriptRun()
        for index, step in enumerate(steps):
            try:
                result = self.execute(step.op, step.bid, step.data)
            except StashCapacityError as exc:
                run.failure = exc
                run.failure_index = index
                return run
            run.results.append(result)
        return run

    # ------------------------------------------------------------- internals
    def _execute_request(
        self,
        request_id: int,
        op: str,
        bid: int,
        data: Optional[bytes],
        attempt_ops: list,
    ) -> RequestResult:
        D = self.depth
        K = self.bucket_capacity
        known = bid in self.position

        # ---- 1. Choose the path leaf and read the full root-to-leaf path.
        tape_leaves: list[int] = []
        if known:
            read_leaf = self.position[bid]
            decoy = False
        else:
            # Unknown block: the tape designates the mandatory decoy path.
            read_leaf = self.tape.next_leaf(self.num_leaves)
            tape_leaves.append(read_leaf)
            decoy = True

        path = path_addresses(read_leaf, D)

        collected: list[Block] = []
        for depth, addr in enumerate(path):
            event, slots = self.storage.read_bucket(
                addr, request_id, depth=depth, phase="read"
            )
            attempt_ops.append(event)
            collected.extend(slots)

        # Real blocks swept from the path enter the staging area.  Filler
        # blocks stay as bucket padding and are not staged as data blocks.
        path_real = [b for b in collected if b.bid != FILLER_BID]
        self.stash.extend(path_real)

        target = self._find_stash_block(bid)
        found = target is not None

        # ---- 2. Apply the client operation and remap the accessed block.
        if op == "read":
            client_data = target.data if target is not None else None
            if known:
                new_leaf = self.tape.next_leaf(self.num_leaves)
                tape_leaves.append(new_leaf)
                self.position[bid] = new_leaf
        else:  # write
            assert data is not None
            if known:
                assert target is not None, "known block must be reachable"
                updated = Block(bid, bytes(data))
                self._replace_stash_block(bid, updated)
                target = updated
                client_data = updated.data
                new_leaf = self.tape.next_leaf(self.num_leaves)
                tape_leaves.append(new_leaf)
                # Reassign the really accessed block to the next tape leaf.
                self.position[bid] = new_leaf
            else:
                # Extension: creating a previously unknown block.  The tape
                # leaf that designated the decoy-style read path becomes its
                # initial mapped leaf (canonical first-access behaviour); the
                # request consumes exactly one tape symbol.
                created = Block(bid, bytes(data))
                self.stash.append(created)
                self.position[bid] = read_leaf
                target = created
                client_data = created.data
                found = True

        # ---- 3. Deepest-first greedy write-back.
        for depth in range(D, -1, -1):
            addr = path[depth]
            eligible = [
                block
                for block in self.stash
                if bucket_address(D, self.position[block.bid], depth) == addr
            ]
            # Deterministic tie-break / slot order: same depth -> block no.
            eligible.sort(key=lambda block: block.bid)
            chosen = eligible[:K]

            chosen_ids = {id(block) for block in chosen}
            self.stash = [
                block for block in self.stash if id(block) not in chosen_ids
            ]

            slots: list[Block] = list(chosen)
            slots.extend([self.storage.filler] * (K - len(chosen)))
            event = self.storage.write_bucket(
                addr, slots, request_id, depth=depth, phase="write"
            )
            attempt_ops.append(event)

        # ---- 4. Commit-time staging capacity check.
        if self.stash_capacity is not None and len(self.stash) > self.stash_capacity:
            raise StashCapacityError(
                request_id=request_id,
                bid=bid,
                capacity=self.stash_capacity,
                remaining=len(self.stash),
                ops=attempt_ops,
                tape_cursor=self.tape.cursor,
            )

        answer = ClientAnswer(
            request_id=request_id,
            op=op,
            bid=bid,
            found=found,
            data=client_data,
            path_leaf=read_leaf,
            decoy=decoy,
            tape_leaves=tuple(tape_leaves),
            stash_size_after=len(self.stash),
        )
        return RequestResult(answer=answer, ops=tuple(attempt_ops))

    # ------------------------------------------------------------- helpers
    def _validate_bid(self, bid: int) -> None:
        if isinstance(bid, bool) or not isinstance(bid, int):
            raise TypeError(f"block number must be an int, got {type(bid).__name__}")
        if bid < 0:
            raise ValueError(f"real block number must be non-negative, got {bid}")

    def _validate_payload(self, data: Optional[bytes]) -> None:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("block data must be bytes")
        if len(data) != self.block_size:
            raise ValueError(
                f"block data length {len(data)} != fixed block_size {self.block_size}"
            )

    def _find_stash_block(self, bid: int) -> Optional[Block]:
        for block in self.stash:
            if block.bid == bid:
                return block
        return None

    def _replace_stash_block(self, bid: int, new_block: Block) -> None:
        for index, block in enumerate(self.stash):
            if block.bid == bid:
                self.stash[index] = new_block
                return
        raise RuntimeError(f"block {bid} expected in staging area but was absent")

    def _snapshot(self) -> dict:
        return {
            "buckets": [list(slots) for slots in self.storage.buckets],
            "position": dict(self.position),
            "stash": list(self.stash),
            "cursor": self.tape.cursor,
        }

    def _restore(self, snapshot: dict) -> None:
        self.storage.buckets = [list(slots) for slots in snapshot["buckets"]]
        self.position = dict(snapshot["position"])
        self.stash = list(snapshot["stash"])
        self.tape.restore_cursor(snapshot["cursor"])

    # ----------------------------------------------------------- inspection
    def fingerprint(self) -> tuple:
        """Deterministic full-state fingerprint for replay/rollback checks."""
        buckets_fp = tuple(
            (
                addr,
                tuple((block.bid, block.data) for block in slots),
            )
            for addr, slots in enumerate(self.storage.buckets)
        )
        return (
            buckets_fp,
            tuple(sorted(self.position.items())),
            tuple((block.bid, block.data) for block in self.stash),
            self.tape.cursor,
        )

    def storage_sequence(self) -> list[tuple[str, int]]:
        """The storage side's complete bucket read/write sequence."""
        return self.storage.compact_sequence()

    def assert_invariants(self) -> None:
        """Validate the structural invariants after a state."""
        seen: dict[int, str] = {}
        # Stash blocks.
        for block in self.stash:
            assert block.bid != FILLER_BID, "filler must not enter stash"
            assert len(block.data) == self.block_size
            assert block.bid in self.position, f"stash bid {block.bid} lacks position"
            assert block.bid not in seen, f"duplicate bid {block.bid} in stash"
            seen[block.bid] = "stash"

        # Bucket blocks.
        for addr, slots in enumerate(self.storage.buckets):
            assert len(slots) == self.bucket_capacity, f"bucket {addr} not full"
            depth = depth_of_address(addr)
            real_bids: list[int] = []
            for block in slots:
                assert isinstance(block, Block)
                assert len(block.data) == self.block_size
                if block.bid == FILLER_BID:
                    continue
                real_bids.append(block.bid)
                assert block.bid in self.position, (
                    f"bucket {addr} holds unknown bid {block.bid}"
                )
                # The bucket must be an ancestor of the block's mapped leaf.
                ancestor_addr = bucket_address(
                    self.depth, self.position[block.bid], depth
                )
                assert ancestor_addr == addr, (
                    f"bid {block.bid} in bucket addr={addr} d={depth} but its "
                    f"mapped leaf {self.position[block.bid]} is not in that "
                    f"bucket's subtree (ancestor={ancestor_addr})"
                )
                assert block.bid not in seen, (
                    f"bid {block.bid} duplicated at bucket {addr} and {seen[block.bid]}"
                )
                seen[block.bid] = f"bucket {addr}"
            # Same-depth slot ordering rule: real ids ascending, fillers last.
            assert real_bids == sorted(real_bids), (
                f"bucket {addr} slots not ordered by block number: {real_bids}"
            )

        # Every mapped real block is present exactly once.
        assert set(seen) == set(self.position), (
            f"position map bids {set(self.position) - set(seen)} missing from "
            f"tree/stash; extra {set(seen) - set(self.position)}"
        )
