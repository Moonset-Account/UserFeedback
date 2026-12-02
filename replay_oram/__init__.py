"""Replayable fixed-bucket binary-tree read/write module.

This package implements a deterministic, replayable Path-ORAM-style
access protocol:

* fixed-length blocks live in fixed-capacity buckets arranged as a
  binary tree;
* every request reads the complete root-to-leaf path;
* the requested (really accessed) block is reassigned to the next leaf
  supplied by an external deterministic random tape;
* staged blocks are written back deepest-bucket-first, each into the
  deepest bucket on the current path that is an ancestor of its mapped
  leaf, with same-depth slots ordered by block number;
* empty slots are occupied by equal-length filler blocks;
* queries for block numbers that the client does not know still walk a
  tape-designated decoy path;
* when the staging area genuinely cannot drain within its capacity the
  whole request is rolled back (tree data, position map, stash and tape
  cursor) and replaying the same input reaches the same failure point.

The engine never uses a randomness source of its own: all leaf choices
come from :class:`~replay_oram.tape.RandomTape`.
"""

from .errors import (
    ReplayORAMError,
    TapeExhaustedError,
    StashCapacityError,
)
from .model import (
    FILLER_BID,
    Block,
    BucketOp,
    ClientAnswer,
    RequestResult,
    ScriptStep,
    ScriptRun,
    bucket_address,
    depth_of_address,
    path_addresses,
    make_payload,
)
from .tape import RandomTape
from .storage import BucketStorage
from .engine import ReplayORAM

__all__ = [
    "ReplayORAM",
    "RandomTape",
    "BucketStorage",
    "Block",
    "BucketOp",
    "ClientAnswer",
    "RequestResult",
    "ScriptStep",
    "ScriptRun",
    "FILLER_BID",
    "ReplayORAMError",
    "TapeExhaustedError",
    "StashCapacityError",
    "bucket_address",
    "depth_of_address",
    "path_addresses",
    "make_payload",
]

__version__ = "1.0.0"
