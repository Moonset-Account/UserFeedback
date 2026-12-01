"""Byte-cost tables for the supported encoding expressions.

The optimizer is deliberately driven by an explicit table rather than by a
single hidden compression setting.  Every price is a non-negative integer and
represents the byte fee for one counted encoding unit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .codec import CoordinateCodec, rle_runs
from .model import Cell

DEFAULT_PRICES: dict[str, int] = {
    # Fixed container and per-version tree topology.
    "archive_header": 16,
    "version_record": 1,
    # Stroke dictionary: one record plus author/color UTF-8 bytes.
    "stroke_record": 2,
    "text_byte": 1,
    # Packaging of adjacent operations.
    "block_header": 2,
    "operation_record": 1,
    # Keyframe snapshots and retained layers.
    "keyframe_header": 5,
    "keyframe_layer": 1,
    # Stroke-id references and renumbering.
    "compact_id": 1,
    "source_id_byte": 1,
    # Coordinate encodings.  absolute_cell is a complete (x, y) dot.
    "absolute_cell": 2,
    # One additional delta dot (two small signed coordinate deltas).
    "delta_cell": 2,
    # One horizontal RLE run carrying y, start-x and length.
    "rle_run": 3,
    # Tag/mode byte for one coordinate payload.
    "codec_tag": 1,
}


@dataclass(frozen=True)
class ByteCostTable:
    prices: Mapping[str, int] = field(default_factory=lambda: dict(DEFAULT_PRICES))

    def __post_init__(self) -> None:
        normalized = dict(self.prices)
        for key, value in normalized.items():
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"cost price {key!r} must be a non-negative integer")
        # Required keys have stable defaults; unknown keys are ignored by the
        # calculator but retained for caller-provided accounting.
        merged = dict(DEFAULT_PRICES)
        merged.update(normalized)
        object.__setattr__(self, "prices", merged)

    def price(self, key: str) -> int:
        return int(self.prices[key])

    def coordinate_sequence_cost(self, cells: tuple[Cell, ...] | list[Cell],
                                 codec: CoordinateCodec | str) -> int:
        """Return the table cost for one coordinate sequence."""
        codec = CoordinateCodec(codec)
        count = len(cells)
        if count == 0:
            return 0
        cost = self.price("codec_tag")
        if codec is CoordinateCodec.ABSOLUTE:
            cost += count * self.price("absolute_cell")
        elif codec is CoordinateCodec.DELTA:
            cost += self.price("absolute_cell")
            cost += max(0, count - 1) * self.price("delta_cell")
        elif codec is CoordinateCodec.RLE:
            cost += len(rle_runs(cells)) * self.price("rle_run")
        else:  # pragma: no cover
            raise ValueError(f"unknown codec {codec!r}")
        return cost

    def best_coordinate_codec(
        self, cells: tuple[Cell, ...] | list[Cell]
    ) -> tuple[CoordinateCodec, int]:
        choices = [
            (codec, self.coordinate_sequence_cost(cells, codec))
            for codec in CoordinateCodec
        ]
        return min(choices, key=lambda item: (item[1], item[0].value))


def default_cost_table() -> ByteCostTable:
    return ByteCostTable()
