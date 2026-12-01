"""碎片的静态数据模型。

边的编号与序列方向遵循纸面正面、绕碎片逆时针的边界走向：

    north : 西 -> 东
    east  : 北 -> 南
    south : 东 -> 西
    west  : 南 -> 北

因此两条相互贴合的边在几何上同号位置对应的齿，在输入序列里位于相反
下标处，天然满足“配对需反向吻合”。

齿形取值为整数（齿形类别）或 ``None``。``None`` 表示该位置连续缺齿中的
一个缺口，可与任意齿形（包括另一侧的缺口）配对；两个非空齿形必须相等。

横线交点 :class:`Marker` 记录一条保存完好的纸面横线与某条边的交点，
``offset`` 是交点在该边逆时针序列中的格点坐标，取值闭区间 ``[0, 边长]``；
``label`` 用于区分不同横线（同一 label 才允许跨缝对接）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

SIDES = ("north", "east", "south", "west")
OPPOSITE_SIDE = {"north": "south", "south": "north", "east": "west", "west": "east"}


@dataclass(frozen=True, slots=True)
class Marker:
    """一条纸面横线与碎片边的交点。"""

    side: str
    offset: int
    label: object

    def __post_init__(self) -> None:
        if self.side not in SIDES:
            raise ValueError(f"未知边: {self.side!r}")
        if not isinstance(self.offset, int) or isinstance(self.offset, bool):
            raise TypeError("marker.offset 必须是整数")
        if self.offset < 0:
            raise ValueError("marker.offset 不能为负")


def _normalize_teeth(
    teeth: Optional[Mapping[str, Sequence[Optional[int]]]],
    width: int,
    height: int,
) -> dict[str, tuple[Optional[int], ...]]:
    expected = {"north": width, "south": width, "east": height, "west": height}
    raw = dict(teeth or {})
    out: dict[str, tuple[Optional[int], ...]] = {}
    for side in SIDES:
        if side not in raw:
            out[side] = tuple([None] * expected[side])
            continue
        seq = raw[side]
        if len(seq) != expected[side]:
            raise ValueError(
                f"边 {side} 齿形长度应为 {expected[side]}，实际为 {len(seq)}"
            )
        norm = []
        for value in seq:
            if value is None:
                norm.append(None)
            elif isinstance(value, bool) or not isinstance(value, int):
                raise TypeError("齿形必须是 int 或 None")
            else:
                norm.append(value)
        out[side] = tuple(norm)
    return out


def _default_cells(width: int, height: int) -> frozenset[tuple[int, int]]:
    return frozenset((x, y) for y in range(height) for x in range(width))


def _normalize_cells(
    cells: Optional[Sequence[tuple[int, int]]],
    width: int,
    height: int,
) -> frozenset[tuple[int, int]]:
    if cells is None:
        return _default_cells(width, height)
    norm = set()
    for cell in cells:
        x, y = cell
        if not isinstance(x, int) or not isinstance(y, int):
            raise TypeError("cells 坐标必须是整数")
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError(f"cell {cell} 越出 {width}x{height} 包围盒")
        norm.add((x, y))
    if not norm:
        raise ValueError("cells 不能为空")
    # 四连通检查
    for x, y in norm:
        if not any(
            (x + dx, y + dy) in norm
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        ):
            # 单格情形允许
            if len(norm) != 1:
                raise ValueError(f"cell {cell} 与其余格子不四连通")
    return frozenset(norm)


@dataclass(frozen=True, slots=True)
class Piece:
    """一片待拼合的纸件碎片（整数网格轮廓）。

    Attributes:
        piece_id: 双面片号，全局唯一。
        width / height: 网格包围盒尺寸（格数）。
        teeth: 四条边的齿形序列，缺齿用 None。
        markers: 保存完好的纸面横线与边的交点。
        cells: 可选的非矩形轮廓；缺省为整块 width×height 矩形。
    """

    piece_id: str
    width: int
    height: int
    teeth: Optional[Mapping[str, Sequence[Optional[int]]]] = None
    markers: Sequence[Marker] = ()
    cells: Optional[frozenset[tuple[int, int]]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.piece_id, str) or not self.piece_id:
            raise ValueError("piece_id 必须是非空字符串")
        if (
            not isinstance(self.width, int)
            or not isinstance(self.height, int)
            or isinstance(self.width, bool)
            or isinstance(self.height, bool)
        ):
            raise TypeError("width/height 必须是整数")
        if self.width < 1 or self.height < 1:
            raise ValueError("width/height 至少为 1")
        teeth = _normalize_teeth(self.teeth, self.width, self.height)
        markers = tuple(self.markers or ())
        seen_markers: set[tuple[str, int]] = set()
        edge_len = {"north": self.width, "south": self.width,
                    "east": self.height, "west": self.height}
        for marker in markers:
            if not isinstance(marker, Marker):
                raise TypeError("markers 必须全部是 Marker 实例")
            if marker.offset > edge_len[marker.side]:
                raise ValueError(
                    f"marker 偏移 {marker.offset} 超出边 {marker.side} 长度"
                )
            key = (marker.side, marker.offset)
            if key in seen_markers:
                raise ValueError(f"同一点位存在重复 marker: {key}")
            seen_markers.add(key)
        cells = _normalize_cells(self.cells, self.width, self.height)
        object.__setattr__(self, "teeth", teeth)
        object.__setattr__(self, "markers", markers)
        object.__setattr__(self, "cells", cells)

    @classmethod
    def rectangle(
        cls,
        piece_id: str,
        width: int,
        height: int,
        teeth: Optional[Mapping[str, Sequence[Optional[int]]]] = None,
        markers: Sequence[Marker] = (),
    ) -> "Piece":
        """构造矩形碎片。"""
        return cls(piece_id, width, height, teeth or {}, markers, None)

    def to_dict(self) -> dict:
        """序列化为可 JSON 化的普通字典。"""
        return {
            "piece_id": self.piece_id,
            "width": self.width,
            "height": self.height,
            "teeth": {side: list(seq) for side, seq in self.teeth.items()},
            "markers": [
                {"side": m.side, "offset": m.offset, "label": m.label}
                for m in self.markers
            ],
            "cells": [list(cell) for cell in sorted(self.cells)],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "Piece":
        """从普通字典构造碎片。"""
        cells_raw = data.get("cells")
        if cells_raw is None:
            cells = None
        else:
            cells = [tuple(cell) for cell in cells_raw]  # type: ignore[arg-type]
        markers = [
            Marker(m["side"], int(m["offset"]), m["label"])
            for m in data.get("markers", [])  # type: ignore[union-attr]
        ]
        return cls(
            piece_id=str(data["piece_id"]),
            width=int(data["width"]),  # type: ignore[arg-type]
            height=int(data["height"]),  # type: ignore[arg-type]
            teeth={
                side: list(seq)
                for side, seq in data.get("teeth", {}).items()  # type: ignore[union-attr]
            },
            markers=markers,
            cells=cells,
        )
