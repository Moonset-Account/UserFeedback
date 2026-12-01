"""JSON-safe coordinate encodings and their deterministic decoders."""

from __future__ import annotations

from enum import Enum
from typing import Any, Iterable, Sequence

from .model import Cell, GridSpec, as_cell


class CoordinateCodec(str, Enum):
    ABSOLUTE = "absolute"
    DELTA = "delta"
    RLE = "rle"


CODEC_ORDER: tuple[CoordinateCodec, ...] = (
    CoordinateCodec.ABSOLUTE,
    CoordinateCodec.DELTA,
    CoordinateCodec.RLE,
)


def row_major_cells(cells: Iterable[Cell]) -> tuple[Cell, ...]:
    """Return unique cells sorted by row then column."""
    return tuple(sorted(set(cells), key=lambda cell: (cell[1], cell[0])))


def rle_runs(cells: Sequence[Cell]) -> tuple[tuple[int, int, int], ...]:
    """Encode a cell set as ``(y, first_x, run_length)`` horizontal runs."""
    ordered = row_major_cells(cells)
    runs: list[tuple[int, int, int]] = []
    for x, y in ordered:
        if runs and runs[-1][0] == y and runs[-1][1] + runs[-1][2] == x:
            y0, x0, length = runs[-1]
            runs[-1] = (y0, x0, length + 1)
        else:
            runs.append((y, x, 1))
    return tuple(runs)


def encode_coordinates(cells: Sequence[Cell], codec: CoordinateCodec | str) -> dict[str, Any]:
    """Encode cells into a small JSON-safe expression."""
    codec = CoordinateCodec(codec)
    cells = tuple(as_cell(cell) for cell in cells)
    if codec is CoordinateCodec.ABSOLUTE:
        return {"codec": CoordinateCodec.ABSOLUTE.value, "points": [[x, y] for x, y in cells]}
    if codec is CoordinateCodec.DELTA:
        if not cells:
            return {"codec": CoordinateCodec.DELTA.value, "first": [0, 0], "deltas": []}
        first_x, first_y = cells[0]
        deltas = [
            [cells[i][0] - cells[i - 1][0], cells[i][1] - cells[i - 1][1]]
            for i in range(1, len(cells))
        ]
        return {
            "codec": CoordinateCodec.DELTA.value,
            "first": [first_x, first_y],
            "deltas": deltas,
        }
    if codec is CoordinateCodec.RLE:
        return {
            "codec": CoordinateCodec.RLE.value,
            "runs": [[y, x, length] for y, x, length in rle_runs(cells)],
        }
    raise ValueError(f"unknown coordinate codec {codec!r}")  # pragma: no cover


def decode_coordinates(payload: MappingLike, grid: GridSpec | None = None) -> tuple[Cell, ...]:
    """Decode :func:`encode_coordinates` output back to cells."""
    if not isinstance(payload, dict):
        raise TypeError("coordinate payload must be a mapping")
    codec = CoordinateCodec(payload.get("codec"))
    cells: list[Cell] = []

    if codec is CoordinateCodec.ABSOLUTE:
        points = payload.get("points", ())
        cells = [as_cell(point) for point in points]
    elif codec is CoordinateCodec.DELTA:
        first = payload.get("first")
        if first is None:
            raise ValueError("delta payload is missing first coordinate")
        current = as_cell(first)
        cells.append(current)
        for delta in payload.get("deltas", ()):
            dx, dy = as_cell(delta)
            current = (current[0] + dx, current[1] + dy)
            cells.append(current)
    elif codec is CoordinateCodec.RLE:
        for run in payload.get("runs", ()):
            y, x_start, length = run
            if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
                raise ValueError(f"invalid RLE run length {length!r}")
            for offset in range(length):
                cells.append((x_start + offset, y))
    else:  # pragma: no cover
        raise ValueError(f"unknown coordinate codec {codec!r}")

    result = tuple(cells)
    if grid is not None:
        grid.validate_cells(result)
    return result


# A small structural alias avoids importing typing.Mapping at runtime in annotations.
MappingLike = dict[str, Any]
