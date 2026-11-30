"""离线专线发送编排模块。

模型约定（与 README 一致）：

* 时间被离散化为定长单元 cell，从 0 开始编号；
* 一个发送档位（tier）块占用 ``capacity`` 个连续 cell；
* 相邻两个块档位不同时，中间插入 ``switch_pause`` 个停顿 cell，
  停顿 cell 不可承载任何通知；
* 一条通知 (arrival, size) 的可放置窗口为 ``[arrival, arrival + wait_limit]``，
  通知占用 size 个连续 cell；
* 同一不可拆通知组（group）内的通知合并为一个整体，必须完整落在
  同一个档位块的连续 cell 中，组窗口为
  ``[max(arrival), min(arrival + wait_limit)]``；
* 一张共同时间表对外只暴露块/停顿结构；每个到达记录独立回放分配；
* 档位块中未被某条记录使用的 cell 即该记录的填充（padding）计费量。

优化目标：

1. 最小化最坏情况下的填充量
   （所有记录在同一张表上的填充量的最大值）；
2. 等价地最小化对外供应的总 cell 数（见 README 推导）；
3. 供应量并列时，按完整槽位编码元组的字典序选最小方案。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

PAUSE_LABEL = "P"
"""停顿 cell 在槽位编码中的标签。"""


class OrchestrationError(ValueError):
    """编排输入或求解过程中的基础异常。"""


class InfeasibleScheduleError(OrchestrationError):
    """不存在能承载所有到达记录的共同时间表。

    ``conflicts`` 中给出相冲突的窗口与容量信息。
    """

    def __init__(self, message: str, conflicts: Sequence["Conflict"]):
        super().__init__(message)
        self.conflicts: List["Conflict"] = list(conflicts)


@dataclass(frozen=True)
class TierConfig:
    """发送档位配置。

    :param name: 档位名（时间表中的槽位标签），需全局唯一。
    :param capacity: 该档位一个块包含的定长 cell 数，至少为 1。
    """

    name: str
    capacity: int


@dataclass(frozen=True)
class Arrival:
    """单条通知的到达记录。

    :param notification_id: 通知标识，同一到达记录内唯一。
    :param size: 占用的定长单元数，至少为 1。
    :param arrival: 到达 cell 时刻，非负整数。
    :param group_id: 不可拆通知组标识；为 None 表示独立通知。
    """

    notification_id: str
    size: int
    arrival: int
    group_id: Optional[str] = None


@dataclass(frozen=True)
class ArrivalRecord:
    """一组可能的到达记录，可在共同时间表上独立回放。"""

    record_id: str
    arrivals: Tuple[Arrival, ...]


@dataclass(frozen=True)
class Block:
    """时间表中的一个档位块。

    cell 区间为闭区间 ``[start_cell, end_cell]``。
    """

    tier: str
    capacity: int
    start_cell: int
    end_cell: int

    @property
    def cells(self) -> range:
        return range(self.start_cell, self.end_cell + 1)


@dataclass(frozen=True)
class Placement:
    """一条通知或一个不可拆组在时间表上的落位。"""

    item_id: str
    """通知 id；不可拆组使用 ``"group:<组id>"``。"""

    member_ids: Tuple[str, ...]
    """被承载的通知 id 序列。"""

    block_index: int
    start_cell: int
    end_cell: int

    @property
    def size(self) -> int:
        return self.end_cell - self.start_cell + 1


@dataclass(frozen=True)
class Timetable:
    """对外可见的共同发送时间表。"""

    blocks: Tuple[Block, ...]
    slot_codes: Tuple[str, ...]
    """完整槽位编码：档位 cell 记档位名，停顿 cell 记 ``PAUSE_LABEL``。"""

    switch_pause: int

    @property
    def provisioned_cells(self) -> int:
        """对外供应的总 cell 数（块间停顿不计入档位供应）。"""

        return sum(b.capacity for b in self.blocks)

    @property
    def total_span_cells(self) -> int:
        """时间表占用的时间轴长度（含块间停顿）。"""

        return len(self.slot_codes)


@dataclass(frozen=True)
class ReplayResult:
    """单条到达记录在共同时间表上的独立回放结果。"""

    record_id: str
    placements: Tuple[Placement, ...]
    used_cells: int
    provisioned_cells: int

    @property
    def padding_cells(self) -> int:
        return self.provisioned_cells - self.used_cells


@dataclass(frozen=True)
class Conflict:
    """不可行时的冲突窗口与容量描述。"""

    record_id: str
    window: Tuple[int, int]
    """冲突窗口 ``[release, deadline]``（闭区间，cell 编号）。"""

    required_capacity: int
    """窗口内至少需要的 cell 数。"""

    available_capacity: int
    """诊断时间表在该窗口内实际可用的 cell 数。"""

    reason: str
    item_id: str
    """触发冲突的通知或 ``group:<组id>``。"""


@dataclass(frozen=True)
class SchedulingResult:
    """求解结果。"""

    timetable: Timetable
    replays: Tuple[ReplayResult, ...]
    worst_padding: int
    padding_by_record: Dict[str, int]
    optimal_provisioned_cells: int
    explored_nodes: int


# ---------------------------------------------------------------------------
# 内部归一化结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Group:
    """归一化后的可调度单元（单条通知或不可拆组）。"""

    item_id: str
    member_ids: Tuple[str, ...]
    size: int
    release: int
    deadline: int
    is_group: bool


def _normalize_record(
    record: ArrivalRecord, wait_limit: int
) -> Tuple[_Group, ...]:
    grouped: Dict[str, List[Arrival]] = {}
    singles: List[Arrival] = []
    for arr in record.arrivals:
        if arr.group_id is None:
            singles.append(arr)
        else:
            grouped.setdefault(arr.group_id, []).append(arr)

    groups: List[_Group] = []
    for arr in singles:
        groups.append(
            _Group(
                item_id=arr.notification_id,
                member_ids=(arr.notification_id,),
                size=arr.size,
                release=arr.arrival,
                deadline=arr.arrival + wait_limit,
                is_group=False,
            )
        )
    for group_id, members in sorted(grouped.items()):
        release = max(m.arrival for m in members)
        deadline = min(m.arrival + wait_limit for m in members)
        groups.append(
            _Group(
                item_id=f"group:{group_id}",
                member_ids=tuple(m.notification_id for m in members),
                size=sum(m.size for m in members),
                release=release,
                deadline=deadline,
                is_group=True,
            )
        )
    # 确定性顺序：早到、大件、紧窗口优先。
    groups.sort(key=lambda g: (g.release, -g.size, g.deadline, g.item_id))
    return tuple(groups)


def _candidate_cells(
    group: _Group, blocks: Sequence[Block]
) -> List[Tuple[int, int, int]]:
    """返回 ``(block_index, start, end)`` 候选，忽略已占用 cell。"""

    candidates: List[Tuple[int, int, int]] = []
    for idx, block in enumerate(blocks):
        lo = max(block.start_cell, group.release)
        hi = min(block.end_cell, group.deadline)
        if hi - lo + 1 < group.size:
            continue
        for start in range(lo, hi - group.size + 2):
            candidates.append((idx, start, start + group.size - 1))
    return candidates


def can_replay(
    groups: Sequence[_Group], timetable: Timetable
) -> Optional[Tuple[Placement, ...]]:
    """判断一组归一化单元能否在给定时间表上完整落位。

    成功时返回确定性选择的落位元组，失败返回 None。
    """

    blocks = timetable.blocks
    candidate_cache = [_candidate_cells(g, blocks) for g in groups]
    order = sorted(
        range(len(groups)),
        key=lambda i: (
            len(candidate_cache[i]),
            groups[i].release,
            -groups[i].size,
            groups[i].item_id,
        ),
    )
    placements: Dict[int, Placement] = {}
    used: set[int] = set()

    def backtrack(pos: int) -> bool:
        if pos == len(order):
            return True
        gi = order[pos]
        group = groups[gi]
        for block_index, start, end in candidate_cache[gi]:
            cells = range(start, end + 1)
            if any(cell in used for cell in cells):
                continue
            for cell in cells:
                used.add(cell)
            placements[gi] = Placement(
                item_id=group.item_id,
                member_ids=group.member_ids,
                block_index=block_index,
                start_cell=start,
                end_cell=end,
            )
            if backtrack(pos + 1):
                return True
            for cell in cells:
                used.remove(cell)
            del placements[gi]
        return False

    if not backtrack(0):
        return None
    return tuple(placements[i] for i in range(len(groups)))


# ---------------------------------------------------------------------------
# 主求解器
# ---------------------------------------------------------------------------


class Orchestrator:
    """离线编排器：构建共同发送时间表并支持逐记录回放。"""

    def __init__(
        self,
        tiers: Iterable[TierConfig],
        wait_limit: int,
        switch_pause: int,
        node_limit: int = 5_000_000,
    ):
        self.tiers: Tuple[TierConfig, ...] = tuple(tiers)
        self.wait_limit = wait_limit
        self.switch_pause = switch_pause
        self.node_limit = node_limit
        self._validate_config()
        self._records: Dict[str, ArrivalRecord] = {}
        self._normalized: Dict[str, Tuple[_Group, ...]] = {}

    # -- 输入校验 ---------------------------------------------------------

    def _validate_config(self) -> None:
        if not isinstance(self.wait_limit, int) or self.wait_limit <= 0:
            raise OrchestrationError("wait_limit 必须为正整数")
        if not isinstance(self.switch_pause, int) or self.switch_pause < 0:
            raise OrchestrationError("switch_pause 必须为非负整数")
        if not self.tiers:
            raise OrchestrationError("至少需要一个发送档位")
        names = [t.name for t in self.tiers]
        if len(set(names)) != len(names):
            raise OrchestrationError("档位名必须唯一")
        for tier in self.tiers:
            if (
                not isinstance(tier.capacity, int)
                or tier.capacity <= 0
            ):
                raise OrchestrationError(
                    f"档位 {tier.name} 的 capacity 必须为正整数"
                )

    def add_record(self, record: ArrivalRecord) -> None:
        """登记一条到达记录并做输入校验。"""

        if record.record_id in self._records:
            raise OrchestrationError(f"记录 id 重复: {record.record_id}")
        seen: set[str] = set()
        for arr in record.arrivals:
            if arr.notification_id in seen:
                raise OrchestrationError(
                    f"记录 {record.record_id} 内通知 id 重复: "
                    f"{arr.notification_id}"
                )
            seen.add(arr.notification_id)
            if arr.size <= 0:
                raise OrchestrationError("通知 size 必须为正整数")
            if arr.arrival < 0:
                raise OrchestrationError("通知 arrival 必须为非负整数")
        self._records[record.record_id] = record
        self._normalized[record.record_id] = _normalize_record(
            record, self.wait_limit
        )

    # -- 求解 -------------------------------------------------------------

    def solve(self) -> SchedulingResult:
        """寻找最优共同时间表；不可行时抛出 :class:`InfeasibleScheduleError`。"""

        if not self._records:
            raise OrchestrationError("尚未登记任何到达记录")

        if all(not gs for gs in self._normalized.values()):
            empty = Timetable((), (), self.switch_pause)
            return self._build_result(empty, nodes=1)

        horizon = max(
            g.deadline for gs in self._normalized.values() for g in gs
        )
        all_groups = list(self._normalized.items())

        # 先做内在不可行检查（窗口短于占用量等），直接产出冲突。
        intrinsic = self._intrinsic_conflicts()
        if intrinsic:
            raise InfeasibleScheduleError(
                "不存在满足全部到达记录的共同发送时间表", intrinsic
            )

        best_provisioned = self._upper_bound_provisioned(horizon)
        best_slots: Optional[Tuple[str, ...]] = None
        best_blocks: Optional[Tuple[Block, ...]] = None
        nodes = 0

        def dfs(
            blocks: List[Block],
            slot_codes: List[str],
            cursor: int,
            provisioned: int,
        ) -> None:
            nonlocal best_provisioned, best_slots, best_blocks, nodes
            nodes += 1
            if nodes > self.node_limit:
                raise OrchestrationError(
                    f"搜索节点超过上限 {self.node_limit}，请缩小实例规模"
                )

            timetable = Timetable(
                blocks=tuple(blocks),
                slot_codes=tuple(slot_codes),
                switch_pause=self.switch_pause,
            )
            if all(
                can_replay(groups, timetable) is not None
                for _, groups in all_groups
            ):
                code = tuple(slot_codes)
                if best_slots is None or (
                    provisioned,
                    code,
                ) < (best_provisioned, best_slots):
                    best_provisioned = provisioned
                    best_slots = code
                    best_blocks = tuple(blocks)
                # 再追加块只会增加供应量，当前子树可剪枝。
                return

            # 供应量已不优于已知最优，继续追加无意义。
            if provisioned >= best_provisioned:
                return
            if not self._optimistically_feasible(all_groups, blocks, cursor):
                return

            for tier in self.tiers:
                inserted_pause = (
                    self.switch_pause
                    if blocks and blocks[-1].tier != tier.name
                    else 0
                )
                start = cursor + inserted_pause
                # 块起点越过最晚截止时刻后，其最早 cell 已不在任何窗口内。
                if start > horizon:
                    continue
                end = start + tier.capacity - 1
                new_slot: List[str] = []
                if inserted_pause:
                    new_slot.extend([PAUSE_LABEL] * inserted_pause)
                new_slot.extend([tier.name] * tier.capacity)
                blocks.append(
                    Block(
                        tier=tier.name,
                        capacity=tier.capacity,
                        start_cell=start,
                        end_cell=end,
                    )
                )
                slot_codes.extend(new_slot)
                dfs(
                    blocks,
                    slot_codes,
                    end + 1,
                    provisioned + tier.capacity,
                )
                del slot_codes[len(slot_codes) - len(new_slot):]
                blocks.pop()

        dfs([], [], 0, 0)

        if best_blocks is None or best_slots is None:
            conflicts = self._diagnose(horizon)
            raise InfeasibleScheduleError(
                "不存在满足全部到达记录的共同发送时间表", conflicts
            )

        timetable = Timetable(
            blocks=best_blocks,
            slot_codes=best_slots,
            switch_pause=self.switch_pause,
        )
        return self._build_result(timetable, nodes)

    def replay(self, timetable: Timetable, record_id: str) -> ReplayResult:
        """在给定时间表上独立回放单条到达记录。"""

        if record_id not in self._normalized:
            raise OrchestrationError(f"未知记录: {record_id}")
        groups = self._normalized[record_id]
        placements = can_replay(groups, timetable)
        if placements is None:
            raise InfeasibleScheduleError(
                f"记录 {record_id} 无法在给定时间表上回放",
                self._diagnose_timetable(record_id, groups, timetable),
            )
        used = sum(p.size for p in placements)
        return ReplayResult(
            record_id=record_id,
            placements=placements,
            used_cells=used,
            provisioned_cells=timetable.provisioned_cells,
        )

    # -- 内部辅助 ---------------------------------------------------------

    def _upper_bound_provisioned(self, horizon: int) -> int:
        """供应量上界：按声明顺序循环档位铺到 horizon 之外，再加一块余量。"""

        blocks: List[Block] = []
        cursor = 0
        ti = 0
        while cursor <= horizon:
            tier = self.tiers[ti % len(self.tiers)]
            inserted_pause = (
                self.switch_pause
                if blocks and blocks[-1].tier != tier.name
                else 0
            )
            start = cursor + inserted_pause
            end = start + tier.capacity - 1
            blocks.append(Block(tier.name, tier.capacity, start, end))
            cursor = end + 1
            ti += 1
        return sum(b.capacity for b in blocks) + max(
            t.capacity for t in self.tiers
        )

    def _intrinsic_conflicts(self) -> List[Conflict]:
        """与时间表无关的内在不可行：可放置窗口短于占用量。"""

        conflicts: List[Conflict] = []
        for record_id, groups in self._normalized.items():
            total_demand = sum(g.size for g in groups)
            earliest = min(g.release for g in groups)
            latest = max(g.deadline for g in groups)
            if total_demand > latest - earliest + 1:
                conflicts.append(
                    Conflict(
                        record_id=record_id,
                        window=(earliest, latest),
                        required_capacity=total_demand,
                        available_capacity=latest - earliest + 1,
                        reason="等待上限内时间轴总 cell 数不足以承载全部通知",
                        item_id="<record-total>",
                    )
                )
            for group in groups:
                window_length = group.deadline - group.release + 1
                if window_length < group.size:
                    conflicts.append(
                        Conflict(
                            record_id=record_id,
                            window=(group.release, group.deadline),
                            required_capacity=group.size,
                            available_capacity=max(window_length, 0),
                            reason=(
                                "不可拆组的可放置窗口短于其合并占用量"
                                if group.is_group
                                else "通知等待窗口短于其占用单元数"
                            ),
                            item_id=group.item_id,
                        )
                    )
        conflicts.sort(key=lambda c: (c.record_id, c.window, c.item_id))
        return conflicts

    def _optimistically_feasible(
        self,
        all_groups: Sequence[Tuple[str, Sequence[_Group]]],
        blocks: Sequence[Block],
        cursor: int,
    ) -> bool:
        """必要条件快速剪枝（乐观估计：未来还能追加块，故不可误杀）。"""

        for _record_id, groups in all_groups:
            for group in groups:
                # 后续块只能从 cursor 开始；若窗口已经完全落在 cursor 之前，
                # 则只能依赖已有块。
                if cursor > group.deadline:
                    best_block_free = 0
                    for block in blocks:
                        lo = max(block.start_cell, group.release)
                        hi = min(block.end_cell, group.deadline)
                        if hi >= lo:
                            best_block_free = max(
                                best_block_free, hi - lo + 1
                            )
                    if best_block_free < group.size:
                        return False
        return True

    def _build_result(
        self, timetable: Timetable, nodes: int
    ) -> SchedulingResult:
        replays: List[ReplayResult] = []
        padding: Dict[str, int] = {}
        for record_id in sorted(self._normalized):
            result = self.replay(timetable, record_id)
            replays.append(result)
            padding[record_id] = result.padding_cells
        worst = max(padding.values(), default=0)
        return SchedulingResult(
            timetable=timetable,
            replays=tuple(replays),
            worst_padding=worst,
            padding_by_record=padding,
            optimal_provisioned_cells=timetable.provisioned_cells,
            explored_nodes=nodes,
        )

    def _diagnostic_timetable(self, horizon: int) -> Timetable:
        """诊断用：按声明档位循环铺设一张覆盖整个 horizon 的时间表。"""

        blocks: List[Block] = []
        slot_codes: List[str] = []
        cursor = 0
        ti = 0
        guard = 0
        while cursor <= horizon and guard < 10_000:
            tier = self.tiers[ti % len(self.tiers)]
            inserted_pause = (
                self.switch_pause
                if blocks and blocks[-1].tier != tier.name
                else 0
            )
            start = cursor + inserted_pause
            if inserted_pause:
                slot_codes.extend([PAUSE_LABEL] * inserted_pause)
            end = start + tier.capacity - 1
            blocks.append(Block(tier.name, tier.capacity, start, end))
            slot_codes.extend([tier.name] * tier.capacity)
            cursor = end + 1
            ti += 1
            guard += 1
        return Timetable(tuple(blocks), tuple(slot_codes), self.switch_pause)

    def _diagnose(self, horizon: int) -> List[Conflict]:
        conflicts: List[Conflict] = []
        diag = self._diagnostic_timetable(horizon)
        for record_id, groups in self._normalized.items():
            conflicts.extend(
                self._diagnose_timetable(record_id, groups, diag)
            )
        conflicts.sort(key=lambda c: (c.record_id, c.window, c.item_id))
        return conflicts

    def _diagnose_timetable(
        self,
        record_id: str,
        groups: Sequence[_Group],
        timetable: Timetable,
    ) -> List[Conflict]:
        conflicts: List[Conflict] = []
        blocks = timetable.blocks

        for group in groups:
            window_length = group.deadline - group.release + 1
            if window_length < group.size:
                conflicts.append(
                    Conflict(
                        record_id=record_id,
                        window=(group.release, group.deadline),
                        required_capacity=group.size,
                        available_capacity=max(window_length, 0),
                        reason=(
                            "不可拆组的可放置窗口短于其合并占用量"
                            if group.is_group
                            else "通知等待窗口短于其占用单元数"
                        ),
                        item_id=group.item_id,
                    )
                )
                continue

            best_block_free = 0
            window_free = 0
            for block in blocks:
                lo = max(block.start_cell, group.release)
                hi = min(block.end_cell, group.deadline)
                if hi >= lo:
                    free = hi - lo + 1
                    window_free += free
                    best_block_free = max(best_block_free, free)
            if best_block_free < group.size:
                conflicts.append(
                    Conflict(
                        record_id=record_id,
                        window=(group.release, group.deadline),
                        required_capacity=group.size,
                        available_capacity=best_block_free,
                        reason=(
                            "等待窗口内没有任何单个档位块能容纳该不可拆组"
                            if group.is_group
                            else "等待窗口内没有任何单个档位块能容纳该通知"
                        ),
                        item_id=group.item_id,
                    )
                )

        if not conflicts and can_replay(groups, timetable) is None:
            # 单窗口容量都够但相互争抢/被停顿切割：报告候选最少的单元。
            scarcest: Optional[Tuple[int, _Group, int]] = None
            for group in groups:
                free_cands = len(_candidate_cells(group, blocks))
                window_free = 0
                for block in blocks:
                    lo = max(block.start_cell, group.release)
                    hi = min(block.end_cell, group.deadline)
                    if hi >= lo:
                        window_free += hi - lo + 1
                if scarcest is None or free_cands < scarcest[0]:
                    scarcest = (free_cands, group, window_free)
            assert scarcest is not None
            _count, group, window_free = scarcest
            conflicts.append(
                Conflict(
                    record_id=record_id,
                    window=(group.release, group.deadline),
                    required_capacity=group.size,
                    available_capacity=window_free,
                    reason="窗口内容量被其他通知争抢或被停顿切割，无法同时落位",
                    item_id=group.item_id,
                )
            )
        return conflicts


# ---------------------------------------------------------------------------
# 便捷函数
# ---------------------------------------------------------------------------


def build_common_timetable(
    tiers: Iterable[TierConfig],
    records: Iterable[ArrivalRecord],
    wait_limit: int,
    switch_pause: int,
) -> SchedulingResult:
    """一次性构建共同发送时间表的便捷入口。"""

    orchestrator = Orchestrator(
        tiers=tiers, wait_limit=wait_limit, switch_pause=switch_pause
    )
    for record in records:
        orchestrator.add_record(record)
    return orchestrator.solve()
