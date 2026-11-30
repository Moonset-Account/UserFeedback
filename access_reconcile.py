"""通行状态核对模块。

背景
----
同一张员工卡可能在两台离线闸机上留下时间窗重叠的进出记录。设备内部的
先后顺序（``seq``）可信，但跨设备没有全局序号，因此需要在满足区域衔接、
设备内顺序与时间窗约束的前提下，枚举出所有合法串联方式，并回答：

1. 所有合法串联（极大合法链）后持卡人可能到达的终点区域集合；
2. 指定某条记录发生之前，持卡人是否**确定**处于某个区域；
3. 无法解释全部记录时，给出一条最长可解释前缀以及每笔剩余记录无法
   续接的理由；存在多条等长前缀时取流水号序列字典序最小的一条。

本模块只做题面规定的防御性一致性核对，不生成任何利用/攻击载荷。

约定
----
* 时间可以是任意可比较数值（int/float/Decimal 等）；同一核对任务内的
  时间应使用同一度量。时刻相等视为可衔接（非严格递增）。
* 区域用可哈希的值表示（字符串、整数等）。
* 记录数最多 18 笔，使用位掩码 DP（状态数至多 2**18）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

__all__ = [
    "Record",
    "BlockedRecord",
    "Certainty",
    "ReconcileResult",
    "Reconciler",
    "reconcile",
    "DuplicateRecordError",
    "InvalidRecordError",
    "REASON_AREA_MISMATCH",
    "REASON_DEVICE_ORDER",
    "REASON_TIME_CONFLICT",
    "MAX_RECORDS",
]

MAX_RECORDS = 18

# 无法续接的原因代码（机读）。
REASON_DEVICE_ORDER = "device_order_violation"
REASON_AREA_MISMATCH = "area_mismatch"
REASON_TIME_CONFLICT = "time_conflict"

# 原因代码 -> 中文说明（人读）。
REASON_TEXT = {
    REASON_DEVICE_ORDER: "同设备前序记录尚未串联，不能先使用本记录",
    REASON_AREA_MISMATCH: "当前所在区域与本记录起点区域不一致",
    REASON_TIME_CONFLICT: "当前链最早时刻已晚于本记录时间窗上界",
}

# 位掩码中用于表示“空链也可达”的哨兵位（第 n 位，不与任何记录索引冲突）。
_EMPTY_MARKER_SHIFT = MAX_RECORDS


class InvalidRecordError(ValueError):
    """记录本身或输入参数不合法（时间窗倒置、流水号缺失等）。"""


class DuplicateRecordError(ValueError):
    """同一 (device, seq) 被重复上传，且内容不一致。"""


@dataclass(frozen=True)
class Record:
    """一笔闸机流水记录。

    Attributes:
        serial: 流水号，用于平局时的字典序比较；去重后必须唯一。
        device: 设备标识。
        seq: 设备内部顺序号，同一设备内必须按 seq 升序串联。
        area_from: 本笔记录的起点区域（刷卡前持卡人应在的区域）。
        area_to: 本笔记录的终点区域（刷卡后持卡人到达的区域）。
        t_min: 可能发生时间窗下界（含）。
        t_max: 可能发生时间窗上界（含）。
    """

    serial: int
    device: str
    seq: int
    area_from: object
    area_to: object
    t_min: float
    t_max: float

    def __post_init__(self) -> None:
        if not isinstance(self.serial, int) or isinstance(self.serial, bool):
            raise InvalidRecordError("serial 必须为整数")
        if not isinstance(self.seq, int) or isinstance(self.seq, bool):
            raise InvalidRecordError("seq 必须为整数")
        if self.t_min > self.t_max:
            raise InvalidRecordError(
                f"记录 serial={self.serial} 的时间窗倒置: t_min={self.t_min!r} > t_max={self.t_max!r}"
            )


@dataclass(frozen=True)
class BlockedRecord:
    """无法续接的记录及其原因。"""

    serial: int
    reason: str
    reason_text: str


@dataclass(frozen=True)
class Certainty:
    """“指定记录之前是否确定在某区”的判定结果。

    Attributes:
        serial: 被询问的记录流水号。
        record_usable: 该记录是否能出现在至少一条合法链中。
        in_all_maximal_chains: 该记录是否出现在每一条极大合法链中
            （只有此时“记录之前”的位置才在所有解释下都存在）。
        possible_areas: 该记录作为下一笔被追加时，其前方所有可能的
            区域集合（合法链保证它等于该记录的 area_from）。
        certain: 持卡人是否在该记录之前**确定**处于 area。
        area: 确定时给出的区域，否则为 None。
    """

    serial: int
    record_usable: bool
    in_all_maximal_chains: bool
    possible_areas: tuple
    certain: bool
    area: Optional[object]


@dataclass(frozen=True)
class ReconcileResult:
    """核对结果。

    Attributes:
        start_area: 起始区域。
        possible_end_areas: 所有极大合法链可能到达的终点区域（已排序）。
        complete: 全部记录是否能被一条合法链解释。
        longest_prefix_serials: 一条最长可解释前缀的流水号序列；
            平局时取字典序最小者。
        prefix_end_area: 上述前缀结束后持卡人所在区域（空前缀为起始区域）。
        blocked: 无法续接到该前缀之后的剩余记录及原因（按流水号排序）。
        n_raw / n_unique: 去重前/去重后的记录数。
    """

    start_area: object
    possible_end_areas: list
    complete: bool
    longest_prefix_serials: tuple
    prefix_end_area: object
    blocked: tuple = field(default_factory=tuple)
    n_raw: int = 0
    n_unique: int = 0


class Reconciler:
    """通行状态核对器。

    用法::

        result = Reconciler(start_area="A", records=records).solve()
        certainty = Reconciler("A", records).before_record(serial=3, area="A")
    """

    def __init__(self, start_area: object, records: Iterable[Record]) -> None:
        self._start_area = start_area
        unique, n_raw = self._deduplicate(list(records))
        # 按流水号升序建立索引，保证平局比较与索引顺序一致。
        unique.sort(key=lambda r: r.serial)
        if len(unique) > MAX_RECORDS:
            raise InvalidRecordError(
                f"记录数 {len(unique)} 超过上限 {MAX_RECORDS}"
            )
        serials = [r.serial for r in unique]
        if len(set(serials)) != len(serials):
            raise InvalidRecordError("去重后流水号必须唯一")

        self._records: list[Record] = unique
        self._n = len(unique)
        self._n_raw = n_raw
        self._serial_to_index = {r.serial: i for i, r in enumerate(unique)}
        self._solved = False

    # ------------------------------------------------------------------ #
    # 输入处理
    # ------------------------------------------------------------------ #
    @staticmethod
    def _deduplicate(records: Sequence[Record]) -> tuple[list[Record], int]:
        """按 (device, seq) 去重；完全相同的重复上传只保留一笔。

        同一 (device, seq) 若内容冲突则抛出 :class:`DuplicateRecordError`。
        """
        seen: dict[tuple[object, int], Record] = {}
        ordered: list[Record] = []
        for rec in records:
            if not isinstance(rec, Record):
                raise InvalidRecordError("records 中的元素必须是 Record")
            key = (rec.device, rec.seq)
            prev = seen.get(key)
            if prev is None:
                seen[key] = rec
                ordered.append(rec)
                continue
            if (
                prev.serial != rec.serial
                or prev.area_from != rec.area_from
                or prev.area_to != rec.area_to
                or prev.t_min != rec.t_min
                or prev.t_max != rec.t_max
            ):
                raise DuplicateRecordError(
                    f"设备 {rec.device!r} 序号 {rec.seq} 的重复上传内容不一致: "
                    f"{prev!r} vs {rec!r}"
                )
            # 完全相同的重复上传：静默忽略，只算一次。
        return ordered, len(records)

    # ------------------------------------------------------------------ #
    # 核心 DP
    # ------------------------------------------------------------------ #
    def solve(self) -> ReconcileResult:
        """执行核对，返回 :class:`ReconcileResult`。"""
        n = self._n
        records = self._records
        size = 1 << n
        empty_bit = 1 << _EMPTY_MARKER_SHIFT

        # 每笔记录的同设备前置记录位掩码（必须全部出现后才能使用本记录）。
        prereq = [0] * n
        last_index_by_device: dict[object, int] = {}
        for i, rec in enumerate(records):
            prev_idx = last_index_by_device.get(rec.device)
            if prev_idx is not None:
                prereq[i] = prereq[prev_idx] | (1 << prev_idx)
            last_index_by_device[rec.device] = i

        # 起点区域 -> 以该区域为 area_from 的记录位掩码，用于 O(1) 区域过滤。
        area_masks: dict[object, int] = {}
        for i, rec in enumerate(records):
            area_masks[rec.area_from] = area_masks.get(rec.area_from, 0) | (1 << i)
        t_max_list = [rec.t_max for rec in records]
        t_min_list = [rec.t_min for rec in records]
        area_to_list = [rec.area_to for rec in records]

        # reach[mask]：使用记录集合恰为 mask 的可达状态。
        # 位 i 置位表示存在以记录 i 结尾的合法链；empty_bit 表示空链（mask=0）。
        reach = [0] * size
        # earliest[mask]：mask 对应合法链可达到的最早当前时刻
        # （链上各时间窗下界的前缀最大值）。
        earliest = [float("inf")] * size
        # end_area[mask]：mask 对应合法链结束后的区域。
        # 对固定的记录集合（有向边多重集）与固定起点，覆盖该集合的任意
        # 合法链其终点顶点由各边出入度唯一决定，与排列无关，因此首次
        # 转移到达时赋值即可。
        end_area: list[Optional[object]] = [None] * size
        reach[0] = empty_bit
        earliest[0] = float("-inf")
        end_area[0] = self._start_area

        has_outgoing = [False] * size
        full_mask = size - 1

        for mask in range(size):
            if reach[mask] == 0:
                continue
            t_cur = earliest[mask]
            # 候选 = 起点区域匹配 且 尚未使用 且 同设备前序均已在链上。
            candidates = (
                area_masks.get(end_area[mask], 0) & ~mask & full_mask
            )
            bits = candidates
            while bits:
                low = bits & -bits
                j = low.bit_length() - 1
                # 设备内顺序：同设备所有前置记录必须已在链上。
                if prereq[j] & ~mask:
                    bits ^= low
                    continue
                # 时间窗：当前最早时刻不晚于本笔上界。
                if t_cur > t_max_list[j]:
                    bits ^= low
                    continue
                new_mask = mask | low
                reach[new_mask] |= low
                new_time = max(t_cur, t_min_list[j])
                if new_time < earliest[new_mask]:
                    earliest[new_mask] = new_time
                if end_area[new_mask] is None:
                    end_area[new_mask] = area_to_list[j]
                has_outgoing[mask] = True
                bits ^= low

        # 极大合法链：可达且无法再追加任何记录。
        maximal_masks = [
            mask for mask in range(size) if reach[mask] and not has_outgoing[mask]
        ]

        end_areas = set()
        for mask in maximal_masks:
            end_areas.add(end_area[mask])
        possible_end_areas = sorted(end_areas, key=_sort_key)

        complete = bool(reach[full_mask])

        # 最长可解释前缀：先求每个可达 mask 还能再追加多少笔。
        good = [0] * size
        for mask in range(size - 1, -1, -1):
            if reach[mask] == 0:
                continue
            best = 0
            remaining = (~mask) & full_mask
            bits = remaining
            while bits:
                low = bits & -bits
                j = low.bit_length() - 1
                if reach[mask | low] & (1 << j):
                    cand = 1 + good[mask | low]
                    if cand > best:
                        best = cand
                bits ^= low
            good[mask] = best

        # 从空链贪心重建字典序最小的最长链（每步选索引最小且仍可达成最优）。
        prefix_indices: list[int] = []
        mask = 0
        while good[mask] > 0:
            chosen: Optional[int] = None
            bits = (~mask) & full_mask
            while bits:
                low = bits & -bits
                j = low.bit_length() - 1
                if reach[mask | low] & (1 << j) and 1 + good[mask | low] == good[mask]:
                    chosen = j
                    break
                bits ^= low
            if chosen is None:  # 理论上不可达，防御性处理。
                break
            prefix_indices.append(chosen)
            mask |= 1 << chosen

        prefix_mask = mask
        prefix_serials = tuple(records[i].serial for i in prefix_indices)
        prefix_end_area = end_area[prefix_mask]

        blocked = self._explain_blocked(prefix_mask, reach, earliest, prereq, end_area)

        result = ReconcileResult(
            start_area=self._start_area,
            possible_end_areas=possible_end_areas,
            complete=complete,
            longest_prefix_serials=prefix_serials,
            prefix_end_area=prefix_end_area,
            blocked=tuple(blocked),
            n_raw=self._n_raw,
            n_unique=self._n,
        )
        # 缓存供 before_record 使用。
        self._reach = reach
        self._earliest = earliest
        self._prereq = prereq
        self._end_area = end_area
        self._maximal_masks = maximal_masks
        self._solved = True
        return result

    def _explain_blocked(
        self,
        prefix_mask: int,
        reach: Sequence[int],
        earliest: Sequence[float],
        prereq: Sequence[int],
        end_area: Sequence[Optional[object]],
    ) -> list[BlockedRecord]:
        """对前缀之外的每笔记录，判定它无法续接的首要原因。"""
        n = self._n
        records = self._records
        full_mask = (1 << n) - 1
        cur_area = end_area[prefix_mask]
        t_cur = earliest[prefix_mask]
        blocked: list[BlockedRecord] = []

        for j in range(n):
            bit = 1 << j
            if prefix_mask & bit:
                continue
            rec = records[j]
            # 首要原因优先级：区域衔接 > 设备内顺序 > 时间窗。
            # 区域不通意味着持卡人当前位置与记录起点无关，是最直接的
            # “接不上”；区域匹配但同设备前序未到，则是顺序问题；
            # 两者都满足才归因于时间窗。
            if cur_area != rec.area_from:
                reason = REASON_AREA_MISMATCH
            elif prereq[j] & ~prefix_mask:
                reason = REASON_DEVICE_ORDER
            elif t_cur > rec.t_max:
                reason = REASON_TIME_CONFLICT
            else:
                # 三项都满足却仍不可达不应发生（该笔本可追加，前缀就不是极大）。
                # 保留防御性分支，避免静默吞掉异常。
                raise RuntimeError(
                    f"内部错误: 记录 serial={rec.serial} 看似可追加却被判定为阻塞"
                )
            blocked.append(
                BlockedRecord(
                    serial=rec.serial,
                    reason=reason,
                    reason_text=REASON_TEXT[reason],
                )
            )
        blocked.sort(key=lambda b: b.serial)
        return blocked

    # ------------------------------------------------------------------ #
    # “记录之前是否确定在某区”查询
    # ------------------------------------------------------------------ #
    def before_record(self, serial: int, area: object) -> Certainty:
        """判断记录 ``serial`` 发生之前持卡人是否确定处于 ``area``。

        判定语义：

        * 若该记录无法进入任何合法链，``record_usable=False``，不确定；
        * 若存在不包含该记录的极大合法链，则存在“该记录根本不发生”的
          合法解释，``in_all_maximal_chains=False``，不确定；
        * 否则每条极大合法链都包含它。合法链的区域衔接约束保证：记录
          发生前的区域必然等于该记录的 ``area_from``，因此当且仅当
          ``area == record.area_from`` 时确定。
        """
        if not self._solved:
            self.solve()
        if serial not in self._serial_to_index:
            raise InvalidRecordError(f"未知流水号: {serial}")
        j = self._serial_to_index[serial]
        rec = self._records[j]
        n = self._n
        full_mask = (1 << n) - 1
        reach = self._reach
        bit_j = 1 << j

        # 该记录能否作为某条合法链的下一笔（即存在 mask，j 可追加到 mask）。
        usable = False
        for mask in range(1 << n):
            if reach[mask] == 0 or (mask & bit_j):
                continue
            if reach[mask | bit_j] & bit_j:
                usable = True
                break

        if not usable:
            return Certainty(
                serial=serial,
                record_usable=False,
                in_all_maximal_chains=False,
                possible_areas=(),
                certain=False,
                area=None,
            )

        in_all = all(mask & bit_j for mask in self._maximal_masks)
        if not in_all:
            return Certainty(
                serial=serial,
                record_usable=True,
                in_all_maximal_chains=False,
                possible_areas=(rec.area_from,),
                certain=False,
                area=None,
            )

        certain = area == rec.area_from
        return Certainty(
            serial=serial,
            record_usable=True,
            in_all_maximal_chains=True,
            possible_areas=(rec.area_from,),
            certain=certain,
            area=rec.area_from if certain else None,
        )


def _sort_key(value: object):
    """让混合类型的区域集合也能稳定排序（同类型优先按自然序）。"""
    return (type(value).__name__, value)


def reconcile(
    start_area: object, records: Iterable[Record]
) -> ReconcileResult:
    """便捷函数：一步完成核对。等价于 ``Reconciler(...).solve()``。"""
    return Reconciler(start_area, records).solve()
