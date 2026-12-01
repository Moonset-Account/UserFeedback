"""本地合成数据：在工作区内生成确定性的纸件碎片场景。

所有数据均为合成构造，不读取任何外部凭据、不访问网络。
场景命名见 README“验证范围”。
"""

from __future__ import annotations

from typing import Optional, Sequence

from .model import Marker, Piece


def complementary(teeth: Sequence[Optional[int]]) -> list[Optional[int]]:
    """返回按反向吻合规则贴合的对侧齿形序列。"""
    return list(reversed(teeth))


def two_piece_strip() -> tuple[Piece, Piece]:
    """两片 1x1 碎片，齿形完全吻合、横线跨缝连续。"""
    a = Piece.rectangle(
        "A", 1, 1,
        teeth={"south": [1], "north": [0], "east": [0], "west": [0]},
        markers=[Marker("south", 0, "L1"), Marker("south", 1, "L2")],
    )
    b = Piece.rectangle(
        "B", 1, 1,
        teeth={"north": complementary([1]),
               "south": [0], "east": [0], "west": [0]},
        markers=[Marker("north", 1, "L1"), Marker("north", 0, "L2")],
    )
    return a, b


def two_piece_missing_teeth() -> tuple[Piece, Piece]:
    """边长 3，中段连续两齿缺失，缺齿位按通配处理，两侧实齿仍需吻合。"""
    a_south = [2, None, None]
    b_north = complementary([2, 7, 7])  # 反向后为 [7, 7, 2]
    a = Piece.rectangle(
        "A", 3, 1,
        teeth={"south": a_south, "north": [0, 0, 0],
               "east": [0], "west": [0]},
        markers=[Marker("south", 0, "line-x")],
    )
    b = Piece.rectangle(
        "B", 3, 1,
        teeth={"north": b_north, "south": [0, 0, 0],
               "east": [0], "west": [0]},
        markers=[Marker("north", 3, "line-x")],
    )
    return a, b


def two_piece_line_broken() -> tuple[Piece, Piece]:
    """齿形吻合但横线只在一侧出现：可拼，该横线两端点均无法解释。"""
    a = Piece.rectangle(
        "A", 1, 1,
        teeth={"south": [1], "north": [0], "east": [0], "west": [0]},
        markers=[Marker("south", 0, "orphan")],
    )
    b = Piece.rectangle(
        "B", 1, 1,
        teeth={"north": complementary([1]),
               "south": [0], "east": [0], "west": [0]},
    )
    return a, b


def three_piece_optional_seam() -> tuple[Piece, ...]:
    """三片二选一局面：A 只在南边开放一条唯一齿接缝。

    B 与 C 都能以完全相同的齿形贴上 A，但它们彼此齿形冲突，不能同时
    占据 A 南侧；又因为整体必须连通，第三片只能贴在入选者的外侧。
    因此最优解集合里 (A,B)、(A,C) 都是 optional，而 (B,C) 被排除。
    """
    a = Piece.rectangle(
        "A", 1, 1,
        # 南北两条接口齿不同，分别只接纳 B 与 C。
        teeth={"south": [7], "north": [8],
               "east": [None], "west": [None]},
    )
    # B 只能用齿 7 贴 A 的南边；外露齿取互不相交的 20~22。
    b = Piece.rectangle(
        "B", 1, 1,
        teeth={"north": [7], "south": [20],
               "east": [21], "west": [22]},
    )
    # C 只能用齿 8 贴 A 的北边；外露齿取另一组互不相交值。
    c = Piece.rectangle(
        "C", 1, 1,
        teeth={"south": [8], "north": [50],
               "east": [51], "west": [52]},
    )
    return a, b, c


def two_piece_conflict() -> tuple[Piece, Piece]:
    """非空齿形集合互不相交，任何朝向组合都无法贴合。"""
    a = Piece.rectangle(
        "A", 1, 1,
        teeth={"north": [1], "south": [1], "east": [1], "west": [1]},
    )
    b = Piece.rectangle(
        "B", 1, 1,
        teeth={"north": [2], "south": [2], "east": [2], "west": [2]},
    )
    return a, b


def four_piece_block() -> tuple[Piece, ...]:
    """2x2 四块，四条内部接缝各有唯一齿形，绕回闭合后只剩目标拼法。

    外边界齿形全部互不兼容，防止碎片沿外侧重新排列出同等齿数的
    其他布局；内部接缝按 TL-TR、TL-BL、TR-BR、BL-BR 四条分别编号。
    """
    tl = Piece.rectangle(
        "P1", 1, 1,
        teeth={"north": [101], "west": [102], "east": [11], "south": [12]},
    )
    tr = Piece.rectangle(
        "P2", 1, 1,
        teeth={"north": [201], "east": [202],
               "west": [11], "south": [21]},
    )
    bl = Piece.rectangle(
        "P3", 1, 1,
        teeth={"west": [301], "south": [302],
               "north": [12], "east": [31]},
    )
    br = Piece.rectangle(
        "P4", 1, 1,
        teeth={"south": [401], "east": [402],
               "north": [21], "west": [31]},
    )
    return tl, tr, bl, br


def four_piece_identical() -> tuple[Piece, ...]:
    """四片完全相同的 1x1 空白片：用于统计自由多联块布局数量。"""
    return tuple(
        Piece.rectangle(f"I{i + 1}", 1, 1,
                        teeth={"north": [0], "south": [0],
                               "east": [0], "west": [0]})
        for i in range(4)
    )


def eight_piece_strip() -> tuple[Piece, ...]:
    """八片 1x1 串成长条，唯一顺序由单向齿形链强制确定。"""
    pieces = []
    n = 8
    for i in range(n):
        south_tooth = i + 1          # 与下一片 north 反向序列一致
        north_tooth = i if i > 0 else 99
        teeth = {
            "south": [south_tooth],
            "north": [north_tooth],
            "east": [900 + i],
            "west": [900 + i],
        }
        markers = []
        if i < n - 1:
            markers.append(Marker("south", 0, f"H{i}"))
        if i > 0:
            markers.append(Marker("north", 1, f"H{i - 1}"))
        pieces.append(Piece.rectangle(f"S{i + 1}", 1, 1,
                                      teeth=teeth, markers=markers))
    return tuple(pieces)


def l_shaped_polyomino() -> Piece:
    """非矩形 L 形轮廓，验证自定义整数网格轮廓与内部边不生成接缝。"""
    cells = [(0, 0), (1, 0), (2, 0), (0, 1)]
    return Piece("L1", 3, 2, cells=cells)


ALL_SCENARIOS = {
    "two_piece_strip": two_piece_strip,
    "two_piece_missing_teeth": two_piece_missing_teeth,
    "two_piece_line_broken": two_piece_line_broken,
    "two_piece_conflict": two_piece_conflict,
    "four_piece_block": four_piece_block,
    "four_piece_identical": four_piece_identical,
    "eight_piece_strip": eight_piece_strip,
}
