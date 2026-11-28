"""Record-aware index over archived log shards.

Layers:

* :mod:`logindex.fm` — last-column transform (Burrows-Wheeler) with sampled
  suffix-array positions, so a hit is located in a bounded number of LF steps;
* :mod:`logindex.shard` — the record table that converts payload positions to
  ``(record, offset)`` and rejects matches crossing a record junction;
* :mod:`logindex.serialize` — a JSON round-trip that needs no original data.

Typical use::

    from logindex import ShardIndex, split_records, merge_hits

    payloads = [r.payload for r in split_records(shard_bytes, b"\\n")]
    index = ShardIndex.build(payloads, sampling_interval=8)
    index.save("shard.idx")

    reopened = ShardIndex.load("shard.idx")
    reopened.count(b"ERROR")              # number of in-record occurrences
    reopened.grep(b"ERROR")               # [RecordLocation(record, offset)]
    reopened.grep([b"E", (0x52, 0x72)])   # last byte is a finite byte class
"""

from .errors import IndexFormatError, PatternError
from .records import Record, split_records, reassemble_payloads
from .shard import (
    Hit,
    RecordLocation,
    ShardIndex,
    count_shards,
    grep_shards,
    merge_hits,
    normalize_pattern,
)

__all__ = [
    "IndexFormatError",
    "PatternError",
    "Record",
    "Hit",
    "RecordLocation",
    "ShardIndex",
    "split_records",
    "reassemble_payloads",
    "merge_hits",
    "grep_shards",
    "count_shards",
    "normalize_pattern",
]

__version__ = "1.0.0"
