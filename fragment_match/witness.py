"""布局见证的可重画表示：ASCII 网格与 JSON 往返。"""

from __future__ import annotations

from typing import Any

from .geometry import LayoutWitness, PlacedPiece, Segment


def render_ascii(witness: LayoutWitness) -> str:
    """把布局见证画成 ASCII 网格。

    每个格子显示所属片号的最后两个字符（不足左侧补 ``_``），
    碎片轮廓之外的位置显示 ``.``。坐标 y 越大越靠上。
    """
    all_cells = [cell for placed in witness.pieces for cell in placed.cells]
    if not all_cells:
        return ""
    min_x = min(x for x, _ in all_cells)
    max_x = max(x for x, _ in all_cells)
    min_y = min(y for _, y in all_cells)
    max_y = max(y for _, y in all_cells)

    grid: dict[tuple[int, int], str] = {}
    for placed in witness.pieces:
        tag = placed.piece_id[-2:].rjust(2, "_")
        for cell in placed.cells:
            grid[cell] = tag

    lines = []
    for y in range(max_y, min_y - 1, -1):
        row = [grid.get((x, y), ".") for x in range(min_x, max_x + 1)]
        lines.append(" ".join(row))
    lines.append(
        f"matched_teeth={witness.matched_teeth} "
        f"unexplained_markers={witness.unexplained_markers}"
    )
    return "\n".join(lines)


def _segment_to_dict(seg: Segment) -> dict[str, Any]:
    return {
        "p": list(seg.p),
        "q": list(seg.q),
        "tooth": seg.tooth,
        "markers": [[list(pt), label] for pt, label in seg.markers],
    }


def _segment_from_dict(data: dict[str, Any]) -> Segment:
    return Segment(
        p=tuple(data["p"]),
        q=tuple(data["q"]),
        tooth=data["tooth"],
        markers=tuple((tuple(pt), label) for pt, label in data["markers"]),
    )


def _placed_to_dict(placed: PlacedPiece) -> dict[str, Any]:
    return {
        "piece_id": placed.piece_id,
        "rotation": placed.rotation,
        "flipped": placed.flipped,
        "translation": list(placed.translation),
        "cells": [list(cell) for cell in placed.cells],
        "segments": [_segment_to_dict(seg) for seg in placed.segments],
    }


def _placed_from_dict(data: dict[str, Any]) -> PlacedPiece:
    return PlacedPiece(
        piece_id=data["piece_id"],
        rotation=data["rotation"],
        flipped=data["flipped"],
        translation=tuple(data["translation"]),
        cells=tuple(tuple(cell) for cell in data["cells"]),
        segments=tuple(_segment_from_dict(seg) for seg in data["segments"]),
    )


def witness_to_json(witness: LayoutWitness) -> dict[str, Any]:
    """把见证转成可 ``json.dumps`` 的普通字典。"""
    return {
        "pieces": [_placed_to_dict(p) for p in witness.pieces],
        "seams": [
            {"pair": list(pair), "edges": [list(e) for e in edges]}
            for pair, edges in witness.seams
        ],
        "matched_teeth": witness.matched_teeth,
        "unexplained_markers": witness.unexplained_markers,
    }


def witness_from_json(data: dict[str, Any]) -> LayoutWitness:
    """从普通字典重建见证（与 :func:`witness_to_json` 互逆）。"""
    pieces = tuple(_placed_from_dict(p) for p in data["pieces"])
    seams = tuple(
        (
            (item["pair"][0], item["pair"][1]),
            tuple((tuple(e[0]), tuple(e[1])) for e in item["edges"]),
        )
        for item in data["seams"]
    )
    return LayoutWitness(
        pieces=pieces,
        seams=seams,
        matched_teeth=data["matched_teeth"],
        unexplained_markers=data["unexplained_markers"],
    )
