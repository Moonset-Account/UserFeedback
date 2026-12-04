"""随机舍入算子（stochastic rounding of sparse gradients）。

需求概述
--------
训练后端把稀疏梯度（有理数）舍入成低精度整数。完整流水线：

1. 按全局坐标合并同一 (步号 step, 张量 tensor, 坐标 coordinate) 下、
   分布在各工作机/各分片上的重复项（分数精确相加）。
2. 对合并后的有理数 p/q 做随机舍入：以小数部分 r/q 的概率向上取整、
   以 (q-r)/q 的概率向下取整，其中 r = p - floor(p/q)*q，0 <= r < q。
3. 每个 (step, tensor, coordinate) 拥有一条独立、可延续（append/resume）
   的公平随机位带。位带按位消费；位用完时该坐标被暂停（PAUSED），
   追加快照公平位后可继续；已经完成的坐标随时可取回结果。
4. 只使用公平比特（fair bits），通过比较 p/q 的二进制展开与位带序列，
   对任意分母（任意 q）实现无偏选择，不做拒绝采样之外的近似。
5. 恰好为整数的项直接返回该整数、不消费任何位；负数按数学定义
   （floor 向负无穷、小数部分为正）处理。

公平比特 -> 任意分母的无偏选择（可枚举的短循环）
-------------------------------------------------
逐位比较 f = r/q 与位带 S = 0.b1 b2 ...（S in [0,1)）：S < f 则 UP，
S > f 则 DOWN，前缀相等则继续。长除法给出 f 的第 i 个二进制位及余数：

    z_0 = r
    b_i = 1 if 2*z_{i-1} >= q else 0
    z_i = (2*z_{i-1}) mod q          （仅当 z_{i-1} != 0）

状态机（输入公平位 x_i，维护余数 z 与“前缀相等”不变量）：

    2*z <  q            : z <- 2*z
        x_i == 1 -> DOWN（位带前缀已大于 f 的前缀）
        x_i == 0 -> 继续
    2*z >= q            : z <- 2*z - q
        x_i == 0 -> UP
        x_i == 1 且 z != 0 -> 继续
        x_i == 1 且 z == 0 -> DOWN（f 展开恰在此位用尽，S == f 的
            零测 tie，按 S >= f 归 DOWN）
    z == 0（f 在有限位后用尽）: 剩余 f 位全为 0；x_i == 1 -> DOWN，
        x_i == 0 -> 继续且永远不会 UP。若流恰在相等前缀处耗尽则暂停，
        追加位后仍按同一规则续跑。

余数 z 只可能取 {1, ..., q-1}，转移是有限自动机，其状态序列必然进入
可枚举的短循环（z=0 为终止态），因此上下舍入概率可用精确分数枚举
（见 ``enumerate_outcomes`` / ``remainder_cycle``）。

本模块只使用 Python 标准库（fractions/decimal/dataclasses/...），
不依赖任何第三方包。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Hashable, Iterable, Optional

__all__ = [
    "Status",
    "RoundingResult",
    "CoordSnapshot",
    "Stats",
    "StochasticRounder",
    "stochastic_round_once",
    "enumerate_outcomes",
    "exact_probabilities",
    "remainder_cycle",
    "fair_bits",
]


# --------------------------------------------------------------------------- #
# 状态枚举与结果对象
# ---------------------------------------------------------------------------
class Status:
    """坐标处理状态（字符串常量，便于序列化与断言）。"""

    PENDING = "pending"      # 已有分片，尚未开始处理
    PAUSED = "paused"        # 位带用尽，等待追加公平位后续跑
    COMPLETED = "completed"  # 已得到确定的整数舍入结果
    EMPTY = "empty"          # 该坐标没有任何分片值


@dataclass(frozen=True)
class RoundingResult:
    """单个坐标的随机舍入结果。

    Attributes:
        value: 合并后的精确有理数（``fractions.Fraction``）。
        result: 舍入后的整数；未完成时为 ``None``。
        status: :class:`Status` 之一。
        bits_consumed: 本次/累计实际消费的公平比特数。
        floor_value / ceil_value: 两个邻近整数（数学 floor/ceil）。
        fraction_up: 向上舍入的精确概率 = 小数部分 r/q（信息字段）。
    """

    value: Optional[Fraction]
    result: Optional[int]
    status: str
    bits_consumed: int
    floor_value: Optional[int]
    ceil_value: Optional[int]
    fraction_up: Optional[Fraction]

    @property
    def done(self) -> bool:
        return self.status == Status.COMPLETED


@dataclass(frozen=True)
class CoordSnapshot:
    """一个坐标位带的可延续快照（可用于检查/迁移状态）。"""

    step: int
    tensor: Hashable
    coordinate: Hashable
    value: Optional[Fraction]
    result: Optional[int]
    status: str
    bits_total: int
    bits_consumed: int
    pending_bits: str
    remainder: Optional[int]
    denominator: Optional[int]


@dataclass(frozen=True)
class Stats:
    """算子级统计。"""

    coordinates: int
    pending: int
    paused: int
    completed: int
    empty: int
    bits_consumed: int
    bits_buffered: int


# --------------------------------------------------------------------------- #
# 工具函数
# ---------------------------------------------------------------------------
def _to_fraction(x: Any) -> Fraction:
    """把 int/Fraction/Decimal/浮点字符串/有限 float 转成精确 Fraction。

    拒绝 bool（避免 True/1 混淆）与 NaN/Infinity。二进制 float 会被当作
    其精确值（短的十进制输入请传 str/Decimal 以保持十进制语义）。
    """
    if isinstance(x, bool):
        raise TypeError("bool 不是合法的梯度值，请显式转换为 int")
    if isinstance(x, int):
        return Fraction(x)
    if isinstance(x, Fraction):
        return x
    if isinstance(x, Decimal):
        if not x.is_finite():
            raise ValueError(f"梯度值必须有限: {x!r}")
        return Fraction(x)
    if isinstance(x, float):
        if x != x or x in (float("inf"), float("-inf")):
            raise ValueError(f"梯度值必须有限: {x!r}")
        return Fraction(x)
    if isinstance(x, str):
        text = x.strip()
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"无法解析为有理数的字符串: {x!r}") from exc
    raise TypeError(f"不支持的梯度值类型: {type(x).__name__}")


def _normalize_bits(bits: Any) -> str:
    """把公平位输入规范化为仅含 '0'/'1' 的字符串。

    接受 str、bytes/bytearray（ASCII 48/49）、以及由 0/1（int，拒绝 bool）
    组成的可迭代对象。空输入返回空串。
    """
    if isinstance(bits, str):
        text = bits
    elif isinstance(bits, (bytes, bytearray)):
        text = bytes(bits).decode("ascii")
    elif isinstance(bits, Iterable):
        chars = []
        for b in bits:
            if isinstance(b, bool) or not isinstance(b, int) or b not in (0, 1):
                raise ValueError("公平位必须是 0 或 1（拒绝 bool）")
            chars.append("1" if b else "0")
        text = "".join(chars)
    else:
        raise TypeError(f"不支持的公平位类型: {type(bits).__name__}")
    if any(c not in "01" for c in text):
        raise ValueError("公平位串只能包含 '0' 与 '1'")
    return text


def _normalize_coord(coordinate: Any) -> Hashable:
    """把坐标规范化为可哈希键（tuple 原样保留，list 转 tuple）。"""
    if isinstance(coordinate, list):
        return tuple(_normalize_coord(c) for c in coordinate)
    if not isinstance(coordinate, Hashable):
        raise TypeError(f"坐标必须可哈希: {coordinate!r}")
    return coordinate


def fair_bits(seed: int, n: int) -> str:
    """确定性公平位源（仅用于演示/测试，核心算子本身不内置随机源）。

    基于 64 位 LCG（Knuth MMIX 常数），每次取一个最高有效位。
    """
    if n < 0:
        raise ValueError("n 必须非负")
    state = int(seed) & ((1 << 64) - 1)
    out = []
    for _ in range(n):
        state = (state * 6364136223846793005 + 1442695040888963407) & ((1 << 64) - 1)
        out.append("1" if (state >> 63) & 1 else "0")
    return "".join(out)


# --------------------------------------------------------------------------- #
# 无状态的一次性随机舍入（便于直接调用与单测）
# ---------------------------------------------------------------------------
def stochastic_round_once(
    value: Any,
    bits: Any,
) -> tuple[int, int, str]:
    """对单个有理数执行随机舍入。

    Args:
        value: 有理数（int / Fraction / Decimal / 数值字符串 / 有限 float）。
        bits: 公平位串（见 :func:`_normalize_bits`）。

    Returns:
        ``(result, bits_consumed, status)`` 三元组；位不足时 ``result`` 为
        ``None``、``status == Status.PAUSED``，且已消费的位全部计入
        ``bits_consumed``（下次用续接的位带重跑时应从断点续传，而不是
        重新开始——有状态接口 :class:`StochasticRounder` 自动处理这一点）。
    """
    frac = _to_fraction(value)
    stream = _normalize_bits(bits)
    p, q = frac.numerator, frac.denominator
    base = p // q
    r = p - base * q
    if r == 0:
        return base, 0, Status.COMPLETED

    z = r
    consumed = 0
    for x in stream:
        consumed += 1
        if z == 0:
            # f 的有限展开已用尽，后续 f 位恒为 0：位带出现 1 -> S > f ->
            # DOWN；位 0 保持前缀相等（流尽则暂停，续跑仍可 DOWN）。
            if x == "1":
                return base, consumed, Status.COMPLETED  # DOWN
            continue
        two_z = 2 * z
        if two_z < q:
            z = two_z
            if x == "1":
                return base, consumed, Status.COMPLETED  # DOWN
        else:
            z = two_z - q
            if x == "0":
                return base + 1, consumed, Status.COMPLETED  # UP
            if z == 0 and x == "1":
                # 本步 f 位为 1 且展开恰在此位用尽，位带也是 1：S == f
                # （零测事件），按 S >= f 的 tie-break 立即 DOWN。
                return base, consumed, Status.COMPLETED  # DOWN
    return None, consumed, Status.PAUSED


# --------------------------------------------------------------------------- #
# 有状态算子：合并分片 + 独立可延续位带
# ---------------------------------------------------------------------------
class _CoordState:
    """单个 (step, tensor, coordinate) 的内部状态。"""

    __slots__ = (
        "step",
        "tensor",
        "coordinate",
        "value",
        "has_value",
        "result",
        "status",
        "bit_buffer",
        "consumed",
        "remainder",
        "denominator",
        "floor_value",
        "ceil_value",
    )

    def __init__(self, step: int, tensor: Hashable, coordinate: Hashable) -> None:
        self.step = step
        self.tensor = tensor
        self.coordinate = coordinate
        self.value: Fraction = Fraction(0)
        self.has_value: bool = False
        self.result: Optional[int] = None
        self.status: str = Status.EMPTY
        self.bit_buffer: list[str] = []
        self.consumed: int = 0
        # 长除法状态：remainder z（r/q 中的当前余数），denominator q
        self.remainder: Optional[int] = None
        self.denominator: Optional[int] = None
        self.floor_value: Optional[int] = None
        self.ceil_value: Optional[int] = None

    @property
    def pending_bits(self) -> str:
        return "".join(self.bit_buffer[self.consumed:])

    def as_result(self) -> RoundingResult:
        frac_up = None
        if self.has_value and self.denominator is not None and self.remainder is not None:
            # 注意：完成后 remainder 可能已归零，概率信息以 value 为准
            r = self.value.numerator - (self.value.numerator // self.value.denominator) * self.value.denominator
            frac_up = Fraction(r, self.value.denominator)
        return RoundingResult(
            value=self.value if self.has_value else None,
            result=self.result,
            status=self.status,
            bits_consumed=self.consumed,
            floor_value=self.floor_value,
            ceil_value=self.ceil_value,
            fraction_up=frac_up,
        )

    def as_snapshot(self) -> CoordSnapshot:
        return CoordSnapshot(
            step=self.step,
            tensor=self.tensor,
            coordinate=self.coordinate,
            value=self.value if self.has_value else None,
            result=self.result,
            status=self.status,
            bits_total=len(self.bit_buffer),
            bits_consumed=self.consumed,
            pending_bits=self.pending_bits,
            remainder=self.remainder,
            denominator=self.denominator,
        )


class StochasticRounder:
    """分布式稀疏梯度的随机舍入算子。

    生命周期::

        rounder = StochasticRounder()
        rounder.submit_shard(step, tensor, items, worker=..., shard_id=...)
        rounder.append_bits(step, tensor, coordinate, bits)
        results = rounder.process(step, tensor)          # 处理所有坐标
        r = rounder.get_result(step, tensor, coordinate)  # 已完成坐标可取回

    每个 (step, tensor, coordinate) 拥有独立位带；位带只追加、消费位置单调
    前进，因此同一步换并行度（分片切分/合并方式不同）只要喂入相同位带，
    结果逐坐标一致——合并是有理数加法（交换律/结合律），位带按全局坐标寻址。
    """

    def __init__(self) -> None:
        # (step, tensor, coordinate) -> _CoordState
        self._states: dict[tuple[int, Hashable, Hashable], _CoordState] = {}
        # (step, tensor) -> 有序坐标列表（提交顺序）
        self._order: dict[tuple[int, Hashable], list[Hashable]] = {}
        # (step, tensor, shard_id) -> 幂等去重集合
        self._seen_shards: dict[tuple[int, Hashable, Hashable], set[Hashable]] = {}

    # ------------------------------------------------------------------ #
    # 内部辅助
    # ------------------------------------------------------------------
    def _key(self, step: int, tensor: Hashable, coordinate: Any):
        if not isinstance(step, int) or isinstance(step, bool):
            raise TypeError("step 必须是 int")
        coord = _normalize_coord(coordinate)
        return step, tensor, coord

    def _get(self, key: tuple[int, Hashable, Hashable]) -> _CoordState:
        st = self._states.get(key)
        if st is None:
            raise KeyError(f"未知坐标: step={key[0]!r}, tensor={key[1]!r}, coordinate={key[2]!r}")
        return st

    def coordinates(self, step: int, tensor: Hashable) -> list[Hashable]:
        """返回某 (step, tensor) 下全部已知坐标（首次提交顺序）。"""
        return list(self._order.get((step, tensor), []))

    # ------------------------------------------------------------------ #
    # 阶段 1：分片提交与全局坐标合并
    # ------------------------------------------------------------------
    def submit_shard(
        self,
        step: int,
        tensor: Hashable,
        items: Iterable[tuple[Any, Any]],
        *,
        worker: Optional[Hashable] = None,
        shard_id: Optional[Hashable] = None,
    ) -> None:
        """提交一个工作机分片，按全局坐标累加合并。

        Args:
            step: 训练步号。
            tensor: 张量标识（任意可哈希对象）。
            items: ``(coordinate, value)`` 可迭代对象；value 为有理数，
                同一坐标在同一分片内可出现多次（同样累加）。
            worker: 工作机标识（仅记录用途，不参与语义）。
            shard_id: 分片标识；提供后同一 (step, tensor, shard_id)
                重复提交会被整体幂等忽略（用于重发/重试场景）。
        """
        del worker  # 显式标注：worker 不影响合并语义
        if not isinstance(step, int) or isinstance(step, bool):
            raise TypeError("step 必须是 int")
        scope = (step, tensor)
        if shard_id is not None:
            seen = self._seen_shards.setdefault(scope, set())
            if shard_id in seen:
                return  # 幂等：重发的同一分片直接忽略
        materialized = list(items)
        if shard_id is not None:
            self._seen_shards[scope].add(shard_id)

        order = self._order.setdefault(scope, [])
        for raw_coord, raw_value in materialized:
            key = self._key(step, tensor, raw_coord)
            st = self._states.get(key)
            if st is None:
                st = _CoordState(step, tensor, key[2])
                self._states[key] = st
                order.append(key[2])
            if st.status in (Status.PAUSED, Status.COMPLETED):
                raise RuntimeError(
                    f"坐标 {key[2]!r} 已开始/完成舍入，禁止再合并分片"
                )
            st.value += _to_fraction(raw_value)
            st.has_value = True
            st.status = Status.PENDING

    # ------------------------------------------------------------------
    # 位带管理：独立、可追加、可延续
    # ------------------------------------------------------------------
    def append_bits(self, step: int, tensor: Hashable, coordinate: Any, bits: Any) -> int:
        """向某坐标的独立位带追加公平位，返回追加后待消费的位数。

        位带只追加；已完成坐标的多余位会被保留但不再消费。
        """
        key = self._key(step, tensor, coordinate)
        st = self._get(key)
        chunk = _normalize_bits(bits)
        st.bit_buffer.extend(chunk)
        return len(st.bit_buffer) - st.consumed

    def pending_bits(self, step: int, tensor: Hashable, coordinate: Any) -> str:
        """返回某坐标尚未消费的公平位串。"""
        key = self._key(step, tensor, coordinate)
        return self._get(key).pending_bits

    # ------------------------------------------------------------------
    # 阶段 2：随机舍入状态机
    # ------------------------------------------------------------------
    def process_coordinate(self, step: int, tensor: Hashable, coordinate: Any) -> RoundingResult:
        """推进单个坐标的随机舍入，返回最新结果。"""
        key = self._key(step, tensor, coordinate)
        st = self._get(key)

        if st.status == Status.COMPLETED:
            return st.as_result()
        if not st.has_value:
            st.status = Status.EMPTY
            return st.as_result()

        frac = st.value
        p, q = frac.numerator, frac.denominator
        base = p // q  # floor，向负无穷；负数也按数学定义
        r = p - base * q
        st.floor_value = base
        st.ceil_value = base if r == 0 else base + 1

        # 恰好为整数：直接确定，不消费任何位
        if r == 0:
            st.result = base
            st.status = Status.COMPLETED
            st.remainder = 0
            st.denominator = q
            return st.as_result()

        if st.remainder is None:
            # 首次处理：初始化长除法余数
            st.remainder = r
            st.denominator = q
        st.status = Status.PAUSED

        buf = st.bit_buffer
        i = st.consumed
        n = len(buf)
        z = st.remainder
        while i < n:
            x = buf[i]
            i += 1
            if z == 0:
                # f 的有限展开已用尽，后续 f 位恒为 0；位带 1 -> DOWN，
                # 位带 0 保持前缀相等并继续（流尽则保持 PAUSED 可续）。
                if x == "1":
                    st.result = base  # DOWN
                    st.status = Status.COMPLETED
                    break
                continue
            two_z = 2 * z
            if two_z < q:
                z = two_z
                if x == "1":
                    st.result = base  # DOWN
                    st.status = Status.COMPLETED
                    break
            else:
                z = two_z - q
                if x == "0":
                    st.result = base + 1  # UP
                    st.status = Status.COMPLETED
                    break
                if z == 0:
                    # f 展开恰在本位用尽且本位双方都为 1：S == f（零测），
                    # 按 S >= f 的 tie-break 立即 DOWN。
                    st.result = base  # DOWN
                    st.status = Status.COMPLETED
                    break

        st.consumed = i
        st.remainder = z
        return st.as_result()

    def process(
        self,
        step: Optional[int] = None,
        tensor: Optional[Hashable] = None,
    ) -> dict[Hashable, RoundingResult]:
        """推进（或全量处理）坐标。

        - 不传参数：处理所有已知坐标；
        - 只传 step：处理该步所有张量；
        - 同时传 step/tensor：处理该张量的全部坐标（按提交顺序）。

        返回 ``{coordinate: RoundingResult}``。
        """
        if step is None:
            targets = list(self._states.keys())
        elif tensor is None:
            targets = [k for k in self._states if k[0] == step]
        else:
            scope = (step, tensor)
            targets = [self._key(step, tensor, c) for c in self._order.get(scope, [])]

        out: dict[Hashable, RoundingResult] = {}
        for key in targets:
            st = self._states[key]
            res = self.process_coordinate(st.step, st.tensor, st.coordinate)
            out[st.coordinate] = res
        return out

    # ------------------------------------------------------------------
    # 结果取回 / 快照 / 统计
    # ------------------------------------------------------------------
    def get_result(self, step: int, tensor: Hashable, coordinate: Any) -> RoundingResult:
        """取回坐标当前结果（已完成坐标随时可取回，不改变任何状态）。"""
        key = self._key(step, tensor, coordinate)
        return self._get(key).as_result()

    def snapshot(self, step: int, tensor: Hashable, coordinate: Any) -> CoordSnapshot:
        """返回坐标的可延续状态快照（位带、消费位置、长除法余数）。"""
        key = self._key(step, tensor, coordinate)
        return self._get(key).as_snapshot()

    def stats(self) -> Stats:
        """返回算子级汇总统计。"""
        counts = {Status.PENDING: 0, Status.PAUSED: 0, Status.COMPLETED: 0, Status.EMPTY: 0}
        consumed = 0
        buffered = 0
        for st in self._states.values():
            counts[st.status] += 1
            consumed += st.consumed
            buffered += len(st.bit_buffer) - st.consumed
        return Stats(
            coordinates=len(self._states),
            pending=counts[Status.PENDING],
            paused=counts[Status.PAUSED],
            completed=counts[Status.COMPLETED],
            empty=counts[Status.EMPTY],
            bits_consumed=consumed,
            bits_buffered=buffered,
        )


# --------------------------------------------------------------------------- #
# 精确概率枚举（可枚举的短循环 + 后续公平位比较）
# ---------------------------------------------------------------------------
def remainder_cycle(r: int, q: int) -> list[int]:
    """枚举长除法余数序列 z_0, z_1, ... 直到余数归零或回到已见状态。

    返回的列表即“可枚举的短循环”路径（含环的入口）；以 0 结尾表示 f 的
    二进制展开有限，否则列表尾部构成一个循环。
    """
    if q <= 0:
        raise ValueError("分母 q 必须为正")
    if not (0 <= r < q):
        raise ValueError("余数 r 必须满足 0 <= r < q")
    seq: list[int] = []
    seen: dict[int, int] = {}
    z = r
    while z != 0 and z not in seen:
        seen[z] = len(seq)
        seq.append(z)
        z = (2 * z) % q
    if z == 0:
        seq.append(0)
    return seq


def enumerate_outcomes(r: int, q: int, max_depth: int) -> dict[str, Fraction]:
    """枚举至多 ``max_depth`` 个公平位下 UP / DOWN / PENDING 的精确概率。

    与状态机同构的递归枚举：每条长度为 k 的位串概率为 1/2^k。
    返回 ``{"up": Fraction, "down": Fraction, "pending": Fraction}``，
    三者之和恒为 1。
    """
    if q <= 0:
        raise ValueError("分母 q 必须为正")
    if not (0 <= r < q):
        raise ValueError("余数 r 必须满足 0 <= r < q")
    if max_depth < 0:
        raise ValueError("max_depth 必须非负")

    up = Fraction(0)
    down = Fraction(0)

    def walk(z: int, depth: int, prefix_weight: Fraction) -> None:
        """枚举以当前前缀（概率质量 prefix_weight）继续的所有分支。

        每个公平位把当前前缀质量对半分；终止分支立即入账，未终止分支
        带着自己的半份质量递归。不同前缀即使余数状态相同也保持独立质量，
        因此重新进入同一短循环状态时不会串味。
        """
        nonlocal up, down
        if depth == max_depth:
            return
        half = prefix_weight / 2
        if z == 0:
            # f 已用尽：位 0 继续（永不 UP），位 1 -> DOWN
            walk(0, depth + 1, half)
            down += half
            return
        two_z = 2 * z
        if two_z < q:
            # 位 0：继续，z -> 2z；位 1：DOWN
            walk(two_z, depth + 1, half)
            down += half
        else:
            nz = two_z - q
            # 位 0：UP
            up += half
            if nz == 0:
                # f 展开恰在本位用尽且位带同为 1：S == f 的零测 tie，
                # 与状态机一致地归 DOWN（不影响 r/q 的极限概率）。
                down += half
            else:
                # 位 1：继续，z -> 2z-q
                walk(nz, depth + 1, half)

    if r != 0:
        walk(r, 0, Fraction(1))
    pending = Fraction(1) - up - down
    return {"up": up, "down": down, "pending": pending}


def exact_probabilities(r: int, q: int) -> dict[str, Fraction]:
    """无限公平位下的精确上下舍入概率（闭式，作为枚举的收敛目标）。

    UP = r/q，DOWN = (q-r)/q。
    """
    if q <= 0:
        raise ValueError("分母 q 必须为正")
    if not (0 <= r < q):
        raise ValueError("余数 r 必须满足 0 <= r < q")
    return {"up": Fraction(r, q), "down": Fraction(q - r, q), "pending": Fraction(0)}
