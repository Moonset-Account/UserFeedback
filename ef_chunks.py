"""分块 Elias-Fano 风格编码与压缩前驱查询。

每块存放一列单调不降的非负大整数键，按输入位宽 ``l`` 拆分：

* ``low_i = key_i mod 2**l``，低位按 i 升序紧密打包（LSB 在前）；
* ``high_i = key_i >> l``，高位用一个比特向量表示：第 i 个值在
  位置 ``high_i + i`` 处置 1，其余位置 0，i 从 0 开始。

高位向量长度为 ``n + max(high)``（空块为 0），其中恰有 n 个 1、
``max(high)`` 个 0。第 h 个高位桶包含的秩区间可完全由 0 的位置推出，
因此前驱查询只需解码候选桶内的低位。

所有键都使用 Python 任意精度整数，可处理“大整数”。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

__all__ = [
    "PredecessorResult",
    "EncodedChunk",
    "ChunkedColumn",
    "encode_chunk",
    "read_at_rank",
    "chunk_predecessor",
    "append_chunk",
]


def _check_nonneg_int(value, name: str) -> None:
    # 显式拒绝 bool：bool 是 int 的子类，但语义上不是键。
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} 必须是非负整数，得到 {value!r}")


# ---------------------------------------------------------------------------
# 低位：紧密打包的比特流
# ---------------------------------------------------------------------------
class _LowBits:
    """按 LSB 在前紧密打包的低位比特流。

    第 i 个低位存放在 ``bits[i*l : (i+1)*l]``（低地址为低位）。
    ``l == 0`` 时不保存任何比特，读取结果恒为 0。
    """

    __slots__ = ("width", "count", "bits")

    def __init__(self, width: int, count: int, bits: int) -> None:
        self.width = width
        self.count = count
        self.bits = bits

    @staticmethod
    def pack(values: Sequence[int], width: int) -> "_LowBits":
        if width == 0:
            return _LowBits(0, len(values), 0)
        acc = 0
        for i, v in enumerate(values):
            if v >> width:
                raise ValueError(f"低位值 {v} 超出位宽 {width}")
            acc |= v << (i * width)
        return _LowBits(width, len(values), acc)

    def get(self, rank: int) -> int:
        if not 0 <= rank < self.count:
            raise IndexError(f"秩 {rank} 超出范围 [0, {self.count})")
        if self.width == 0:
            return 0
        return (self.bits >> (rank * self.width)) & ((1 << self.width) - 1)


# ---------------------------------------------------------------------------
# 高位：在 high_i + i 处置 1 的比特向量
# ---------------------------------------------------------------------------
class _HighVector:
    """高位单调查找向量，位置 p 上的位为 1 当且仅当存在 i 使 p = high_i + i。

    逻辑上它是长度 ``n + max(high)`` 的比特向量，但位位置可能随键的
    高位值达到任意大（大整数键），无法按位密集分配。因此只保存 1 的
    位置（本身严格递增）：

        positions[i] = high_i + i

    所有 rank/select/桶边界操作都在该有序数组上以二分完成，结果与
    密集比特向量完全一致，且与高位值的绝对大小无关。
    """

    __slots__ = ("length", "ones", "positions")

    def __init__(self, length: int, ones: int, positions: Sequence[int]) -> None:
        self.length = length
        self.ones = ones  # 1 的总数，等于块内键数 n
        self.positions: List[int] = list(positions)

    @staticmethod
    def build(highs: Sequence[int]) -> "_HighVector":
        n = len(highs)
        if n == 0:
            return _HighVector(0, 0, [])
        max_high = highs[-1]  # highs 单调不降
        length = n + max_high
        positions = [h + i for i, h in enumerate(highs)]
        return _HighVector(length, n, positions)

    def get(self, pos: int) -> int:
        """逻辑比特向量在 pos 处的位值（0 或 1）。"""
        if not 0 <= pos < self.length:
            raise IndexError(f"位置 {pos} 超出高位向量长度 {self.length}")
        i = bisect_left(self.positions, pos)
        return 1 if i < self.ones and self.positions[i] == pos else 0

    def rank_ones(self, pos: int) -> int:
        """返回 [0, pos) 中 1 的个数。"""
        if pos <= 0:
            return 0
        if pos > self.length:
            pos = self.length
        return bisect_left(self.positions, pos)

    def rank_zeros(self, pos: int) -> int:
        """返回 [0, pos) 中 0 的个数。"""
        if pos <= 0:
            return 0
        if pos > self.length:
            pos = self.length
        return pos - self.rank_ones(pos)

    def select_one(self, k: int) -> int:
        """第 k 个 1（k 从 0 起）的位置；不存在时抛出 IndexError。"""
        if not 0 <= k < self.ones:
            raise IndexError(f"第 {k} 个 1 不存在（共 {self.ones} 个）")
        return self.positions[k]

    def select_zero(self, k: int) -> int:
        """第 k 个 0（k 从 0 起）的位置；不存在时抛出 IndexError。"""
        zeros = self.length - self.ones
        if not 0 <= k < zeros:
            raise IndexError(f"第 {k} 个 0 不存在（共 {zeros} 个）")
        # 在逻辑比特向量上二分最小 p，使 [0, p) 内恰有 k+1 个 0。
        lo, hi = 0, self.length
        while lo < hi:
            mid = (lo + hi) // 2
            if self.rank_zeros(mid) >= k + 1:
                hi = mid
            else:
                lo = mid + 1
        return lo

    def bucket_bounds(self, h: int) -> Tuple[int, int]:
        """返回高位桶 h 中秩的半开区间 [lo, hi)。

        核心不变量：秩 i 属于桶 h 当且仅当 ``high_i = positions[i] - i = h``。
        由于 high_i 单调不降，桶 h 的秩构成一个连续区间（可能为空）：

        * ``lo`` = 满足 ``positions[i] - i >= h`` 的最小 i；
        * ``hi`` = 满足 ``positions[i] - i <= h`` 的最大 i 再加 1。

        两种判定分别等价于在严格递增序列 ``positions[i] - i`` 上做
        下界/上界二分，空桶返回 lo == hi；h 超过最大高位值时返回 (n, n)。
        """
        n = self.ones
        zeros = self.length - n  # 等于 max(high)
        if h < 0:
            return (0, 0)
        if h > zeros:
            return (n, n)

        # lo：最小 i 使 positions[i] - i >= h，即 positions[i] >= i + h。
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.positions[mid] - mid >= h:
                hi = mid
            else:
                lo = mid + 1
        i_lo = lo

        # hi-1：最大 i 使 positions[i] - i <= h，即 positions[i] <= i + h。
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.positions[mid] - mid <= h:
                lo = mid + 1
            else:
                hi = mid
        i_hi = lo
        return (i_lo, i_hi)


# ---------------------------------------------------------------------------
# 结果对象
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PredecessorResult:
    """前驱查询结果。

    Attributes:
        row: 命中行的全局行号（从 0 起）；无前驱时为 None。
        value: 命中行的键；无前驱时为 None。
        found: 是否存在不大于 target 的键。
        checked: 查询过程中检查过的 ``(块序号, 高位桶)`` 列表（检查顺序）。
        decoded_ranks: 实际解码了低位的块内秩（全局行号），仅来自候选桶。
    """

    row: Optional[int]
    value: Optional[int]
    found: bool
    checked: List[Tuple[int, int]] = field(default_factory=list)
    decoded_ranks: List[int] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 编码块
# ---------------------------------------------------------------------------
class EncodedChunk:
    """一块已编码数据及其解码所需的全部信息。"""

    def __init__(self, keys: Sequence[int], low_width: int) -> None:
        if isinstance(low_width, bool) or not isinstance(low_width, int) or low_width < 0:
            raise ValueError(f"low_width 必须是非负整数，得到 {low_width!r}")

        lows: List[int] = []
        highs: List[int] = []
        prev: Optional[int] = None
        mask = (1 << low_width) - 1
        for key in keys:
            _check_nonneg_int(key, "键")
            if prev is not None and key < prev:
                raise ValueError("块内键必须单调不降")
            prev = key
            lows.append(key & mask)
            highs.append(key >> low_width)

        self.keys_count: int = len(keys)
        self.low_width: int = low_width
        self.low_bits: _LowBits = _LowBits.pack(lows, low_width)
        self.high_vector: _HighVector = _HighVector.build(highs)
        # 缓存 min/max，供跨块二分，不必为元数据再解码整桶。
        self.min_value: Optional[int] = keys[0] if keys else None
        self.max_value: Optional[int] = keys[-1] if keys else None

    # -- 按秩读值 ----------------------------------------------------------
    def read_at_rank(self, rank: int) -> int:
        """读取块内第 rank 行（rank 从 0 起）的原始键。"""
        if not 0 <= rank < self.keys_count:
            raise IndexError(f"秩 {rank} 超出块范围 [0, {self.keys_count})")
        high = self._high_at_rank(rank)
        return (high << self.low_width) | self.low_bits.get(rank)

    def _high_at_rank(self, rank: int) -> int:
        # 位置 p = high + rank 上是 1，故 high = p - rank。
        return self.high_vector.select_one(rank) - rank

    def bucket_bounds(self, high: int) -> Tuple[int, int]:
        return self.high_vector.bucket_bounds(high)

    # -- 块内前驱 ----------------------------------------------------------
    def predecessor(
        self, target: int, chunk_index: int = 0, row_base: int = 0
    ) -> PredecessorResult:
        """在块内查找不大于 target 的最后一行。

        只解码候选高位桶内的低位：先查 target 自身的高位桶，未命中再
        向前回退到最近的非空桶。``checked`` 记录每个被检查的
        (chunk_index, 桶号)，``decoded_ranks`` 记录实际解码低位的全局行号。
        """
        _check_nonneg_int(target, "target")
        n = self.keys_count
        checked: List[Tuple[int, int]] = []
        decoded: List[int] = []
        if n == 0:
            return PredecessorResult(None, None, False, checked, decoded)

        target_high = target >> self.low_width
        target_low = target & ((1 << self.low_width) - 1)
        max_high = self.high_vector.length - n  # 即最大高位值

        # target_high 超过块内最大高位值时，封顶到最高桶；此时该桶的
        # 整键必小于 target，无需再比低位。
        capped = target_high > max_high
        h = max_high if capped else target_high
        while h >= 0:
            lo, hi = self.high_vector.bucket_bounds(h)
            checked.append((chunk_index, h))
            if lo < hi:
                if not capped and h == target_high:
                    # target 自身的高位桶：低位仍可能超过 target_low，
                    # 从桶尾向前扫描，只解码候选桶内的低位。
                    best = -1
                    best_low = 0
                    for rank in range(hi - 1, lo - 1, -1):
                        low = self.low_bits.get(rank)
                        decoded.append(row_base + rank)
                        if low <= target_low:
                            best = rank
                            best_low = low
                            break
                    if best < 0:
                        # 整桶低位都偏大：本桶无命中，回退到更低桶。
                        h -= 1
                        continue
                else:
                    # 更低的高位桶（或越界封顶后的最高桶）：
                    # 整键必小于 target，桶尾即前驱。
                    best = hi - 1
                    best_low = self.low_bits.get(best)
                    decoded.append(row_base + best)
                value = (h << self.low_width) | best_low
                return PredecessorResult(
                    row_base + best,
                    value,
                    True,
                    checked,
                    decoded,
                )
            # 空桶：继续回退。
            h -= 1

        return PredecessorResult(None, None, False, checked, decoded)


# ---------------------------------------------------------------------------
# 模块级便捷函数
# ---------------------------------------------------------------------------
def encode_chunk(keys: Sequence[int], low_width: int) -> EncodedChunk:
    """把一列单调不降的非负整数编码成一个块。"""
    return EncodedChunk(keys, low_width)


def read_at_rank(chunk: EncodedChunk, rank: int) -> int:
    """按块内秩（从 0 起）解码原始键。"""
    return chunk.read_at_rank(rank)


def chunk_predecessor(
    chunk: EncodedChunk,
    target: int,
    chunk_index: int = 0,
    row_base: int = 0,
) -> PredecessorResult:
    """单块前驱查询，行号按 row_base 偏移为全局行号。"""
    return chunk.predecessor(target, chunk_index, row_base)


# ---------------------------------------------------------------------------
# 分块列：追加与全局查询
# ---------------------------------------------------------------------------
class ChunkedColumn:
    """由多个 EncodedChunk 顺序追加组成的分块列。

    追加的新块允许与前块有重叠的边界值（重复键横跨多块），但块的最小
    键必须不小于前一块的最小键，以保证块区间有序、可用二分定位。
    空块可随时追加，不占用全局行号。
    """

    def __init__(self) -> None:
        self._chunks: List[EncodedChunk] = []
        # 仅为非空块维护的并行数组（第 j 项互相对应）：
        # _nonempty_index[j] -> self._chunks 中的块序号
        # _row_bases[j]      -> 该块第一个键的全局行号（空块不占号）
        # _chunk_mins[j]     -> 该块的最小键（按追加顺序不降）
        # _chunk_maxs[j]     -> 该块的最大键
        self._row_bases: List[int] = []
        self._chunk_mins: List[int] = []
        self._chunk_maxs: List[int] = []
        self._nonempty_index: List[int] = []
        self._total_rows = 0

    @property
    def chunks(self) -> Tuple[EncodedChunk, ...]:
        return tuple(self._chunks)

    @property
    def total_rows(self) -> int:
        return self._total_rows

    def append_chunk(self, chunk: EncodedChunk) -> int:
        """追加一个新块，返回该块的块序号。"""
        if not isinstance(chunk, EncodedChunk):
            raise TypeError("append_chunk 需要 EncodedChunk 实例")

        if chunk.keys_count > 0:
            if self._chunk_mins and chunk.min_value < self._chunk_mins[-1]:
                raise ValueError(
                    "新块的最小键小于前一个非空块的最小键，"
                    "分块区间必须按最小键不降排列（边界值可重叠）"
                )
            self._nonempty_index.append(len(self._chunks))
            self._row_bases.append(self._total_rows)
            self._chunk_mins.append(chunk.min_value)  # type: ignore[arg-type]
            self._chunk_maxs.append(chunk.max_value)  # type: ignore[arg-type]
            self._total_rows += chunk.keys_count

        self._chunks.append(chunk)
        return len(self._chunks) - 1

    def row_at(self, global_row: int) -> int:
        """按全局行号（从 0 起，空块不占号）解码原始键。"""
        if not 0 <= global_row < self._total_rows:
            raise IndexError(f"全局行号 {global_row} 超出范围 [0, {self._total_rows})")
        # 在非空块的行基址中定位所属块。
        j = bisect_right(self._row_bases, global_row) - 1
        chunk = self._chunks[self._nonempty_index[j]]
        return chunk.read_at_rank(global_row - self._row_bases[j])

    def predecessor(self, target: int) -> PredecessorResult:
        """在整列上查找不大于 target 的最后一行（全局行号）。

        分两阶段：

        1. 用各非空块的最小键二分，找到最靠右的、``min <= target`` 的块
           （更右的块整块都大于 target，无需考虑）；
        2. 从该块向左逐个做块内前驱查询。每个块只解码其候选高位桶的
           低位，检查轨迹累积在 ``checked`` / ``decoded_ranks`` 中。
           命中按“值更大优先、值相同则行号更大优先”择优；当某左侧块的
           最大键严格小于当前最优值时提前停止（其所有键都不可能改进，
           更早块的等值键行号也只会更小）。max 与最优值相等时不停止，
           因为更靠左的块仍可能含同值键，需要查过才能确定最后一行。
        """
        _check_nonneg_int(target, "target")
        if not self._nonempty_index:
            return PredecessorResult(None, None, False, [], [])

        # 最靠右的、min_value <= target 的非空块。
        j = bisect_right(self._chunk_mins, target) - 1
        if j < 0:
            # target 比所有块的最小键还小：在首块上做一次真实查询，
            # 留下可独立核对的检查轨迹（桶回退后仍无命中）。
            first = self._nonempty_index[0]
            return self._chunks[first].predecessor(target, first, 0)

        best: Optional[PredecessorResult] = None
        checked: List[Tuple[int, int]] = []
        decoded: List[int] = []
        k = j
        while k >= 0:
            if best is not None and self._chunk_maxs[k] < (best.value or -1):
                # 该块所有键都严格小于当前最优值；更早块的等值键行号只会
                # 更小，不可能再改进，停止。max 相等时不能停：更靠左的块
                # 仍可能含同值键，只是行号较小，需查过才能确定最后一行。
                break
            chunk_pos = self._nonempty_index[k]
            chunk = self._chunks[chunk_pos]
            result = chunk.predecessor(target, chunk_pos, self._row_bases[k])
            checked.extend(result.checked)
            decoded.extend(result.decoded_ranks)
            if result.found:
                if best is None or result.value > best.value or (
                    result.value == best.value and result.row > best.row
                ):
                    best = result
            k -= 1

        if best is None:
            return PredecessorResult(None, None, False, checked, decoded)
        return PredecessorResult(best.row, best.value, True, checked, decoded)


def append_chunk(column: ChunkedColumn, chunk: EncodedChunk) -> int:
    """模块级追加便捷函数，返回新块序号。"""
    return column.append_chunk(chunk)
