"""Morton (Z-order) bit interleaving for two integer coordinates.

两个 B 位整数坐标 ``x``、``y`` 的位从高到低交错成一个 ``2*B`` 位的一维键。
第 ``l`` 个四叉层（最顶层为第 1 层）由 ``(x_{B-l}, y_{B-l})`` 两位构成，
因此完整四叉层前缀的位长恒为偶数：层 ``d`` 的前缀位长为 ``2*d``。

键内位布局（位编号从最低位 0 开始）::

    bit 2*i+1 = x 的第 i 位
    bit 2*i   = y 的第 i 位

于是从最高位向下读就是 ``x_{B-1}, y_{B-1}, x_{B-2}, y_{B-2}, ...``。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cell:
    """一个完整四叉层前缀对应的正方形网格单元。

    Attributes:
        level: 四叉层号，1..B；根（空前缀）用 level=0 表示。
        prefix: 长度为 ``2*level`` 的位前缀；level=0 时为 0。
        lo: 该前缀在一维键空间中覆盖的最小键（含）。
        hi: 该前缀在一维键空间中覆盖的最大键（含）。
    """

    level: int
    prefix: int
    lo: int
    hi: int

    @property
    def span(self) -> int:
        """覆盖的键数（恒为 4 的幂）。"""
        return self.hi - self.lo + 1

    def contains(self, key: int) -> bool:
        return self.lo <= key <= self.hi


def spread(x: int) -> int:
    """把整数 x 的各位之间插入一个 0 位（x 的第 i 位 -> 结果第 2i 位）。

    标准 part1by1：输出比特落在偶数位 0,2,4,...，供 y 通道使用；
    x 通道左移一位后落在奇数位 1,3,5,...。支持 64 位输入。
    """
    x &= 0xFFFFFFFFFFFFFFFF
    x = (x | (x << 32)) & 0x00000000FFFFFFFF00000000FFFFFFFF
    x = (x | (x << 16)) & 0x0000FFFF0000FFFF0000FFFF0000FFFF
    x = (x | (x << 8)) & 0x00FF00FF00FF00FF00FF00FF00FF00FF
    x = (x | (x << 4)) & 0x0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F
    x = (x | (x << 2)) & 0x33333333333333333333333333333333
    x = (x | (x << 1)) & 0x55555555555555555555555555555555
    return x


def compact(z: int) -> int:
    """``spread`` 的逆运算：取出偶数位上的比特。"""
    z &= 0x55555555555555555555555555555555
    z = (z | (z >> 1)) & 0x33333333333333333333333333333333
    z = (z | (z >> 2)) & 0x0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F
    z = (z | (z >> 4)) & 0x00FF00FF00FF00FF00FF00FF00FF00FF
    z = (z | (z >> 8)) & 0x0000FFFF0000FFFF0000FFFF0000FFFF
    z = (z | (z >> 16)) & 0x00000000FFFFFFFF00000000FFFFFFFF
    z = (z | (z >> 32)) & 0x00000000FFFFFFFFFFFFFFFF
    return z


def encode(x: int, y: int) -> int:
    """把两个整数坐标交错成一维 Morton 键。"""
    return (spread(x) << 1) | spread(y)


def decode(z: int) -> tuple[int, int]:
    """把一维 Morton 键还原为 ``(x, y)``。"""
    return compact(z >> 1), compact(z)


def cell_at(bits: int, level: int, prefix: int) -> Cell:
    """构造指定位宽下、给定层和前缀的四叉单元。

    Args:
        bits: 每个坐标的位宽 B（键宽为 2B）。
        level: 四叉层，0 <= level <= B。
        prefix: 长度 2*level 的位前缀（level=0 时必须为 0）。
    """
    if not (0 <= level <= bits):
        raise ValueError(f"level {level} 超出位宽 {bits}")
    if level == 0:
        if prefix:
            raise ValueError("根单元的前缀必须为 0")
        return Cell(0, 0, 0, (1 << (2 * bits)) - 1)
    if prefix < 0 or prefix >= (1 << (2 * level)):
        raise ValueError(f"前缀 {prefix} 不是合法的 {level} 层前缀")
    shift = 2 * (bits - level)
    lo = prefix << shift
    hi = lo + (1 << shift) - 1
    return Cell(level, prefix, lo, hi)


def child_cells(bits: int, cell: Cell) -> tuple[Cell, ...]:
    """返回单元的 4 个直接子单元（按子索引 0..3 顺序）。

    子索引（两位）的高位是本层 x 位、低位是本层 y 位：
    ``index = 2*x_bit + y_bit``，与 :func:`encode` 的交错顺序一致。
    """
    if cell.level >= bits:
        return ()
    base_prefix = cell.prefix << 2
    child_level = cell.level + 1
    return tuple(
        cell_at(bits, child_level, base_prefix | q) for q in range(4)
    )
