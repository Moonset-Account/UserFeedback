"""冷仓自检校验排程器（精确最优，离线、纯本地实现）。

问题模型
--------
一块冷介质在离散的拍 (tick) 上开放读取，每个物理块只在各自的可读窗口内可读。
若干校验任务各自需要一组物理块同时驻留在容量有限的缓存中才能完成。每拍至多
发起一次顺序读取，读取内容必须是物理块号连续的一段区间；成本由调用方给出：

* 每读取一个物理块计 ``block_cost``（区间长度，重复读取的块重复计费）；
* 每次非空读取（启动一次顺序读）计 ``startup_cost``。

校验在每拍读取之后进行：只要某未完成任务所需的块此刻全部在缓存中，该任务就在
本拍完成，且同一拍内多个任务可以共享同一块缓存。被淘汰出缓存的块不再算命中，
之后若仍有任务需要它，必须重新读取。任务必须在各自的截止拍（含）之前完成。

求解方法
--------
任务数至多 10、缓存只放得下几块，因此在拍维度上做分层动态规划：每层保存
``(已完成任务位掩码, 缓存块集合) -> 最低成本节点``，同层内做支配剪枝——缓存更
满、完成任务更多且成本不更高的状态支配另一个状态。每条转移枚举该拍可读的所有
连续区间（含空转）与读取前的淘汰子集，保证结果是全局最低成本；平局选择读取块
数更少、启动更少的确定性方案。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Iterable, Mapping, Optional, Sequence

__all__ = [
    "Task",
    "BlockWindow",
    "Problem",
    "TickRecord",
    "Schedule",
    "InfeasibleSchedule",
    "solve",
    "tasks_from_objects",
]


class InfeasibleSchedule(Exception):
    """不存在在各截止拍前完成全部任务的可行排程时抛出。"""


@dataclass(frozen=True)
class Task:
    """一个校验任务。

    ``blocks`` 为该任务所需的物理块号集合，``deadline`` 为截止拍（含）。
    """

    name: str
    blocks: frozenset[int]
    deadline: int

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("任务名不能为空")
        if not isinstance(self.blocks, frozenset):
            object.__setattr__(self, "blocks", frozenset(self.blocks))
        if not self.blocks:
            raise ValueError(f"任务 {self.name!r} 至少需要一个块")
        if any(not isinstance(b, int) or b < 0 for b in self.blocks):
            raise ValueError(f"任务 {self.name!r} 的块号必须是非负整数")
        if not isinstance(self.deadline, int) or self.deadline < 1:
            raise ValueError(f"任务 {self.name!r} 的截止拍必须是 >=1 的整数")


@dataclass(frozen=True)
class BlockWindow:
    """物理块的可读窗口 [first_tick, last_tick]，两端均含。"""

    first_tick: int
    last_tick: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.first_tick, int)
            or not isinstance(self.last_tick, int)
            or self.first_tick < 1
            or self.last_tick < self.first_tick
        ):
            raise ValueError("可读窗口需满足 1 <= first_tick <= last_tick")

    def contains(self, tick: int) -> bool:
        return self.first_tick <= tick <= self.last_tick


@dataclass(frozen=True)
class Problem:
    """一次排程问题的全部输入与单价。"""

    tasks: Sequence[Task]
    windows: Mapping[int, BlockWindow]
    cache_capacity: int
    block_cost: float
    startup_cost: float
    num_blocks: Optional[int] = None

    def __post_init__(self) -> None:
        if not 1 <= len(self.tasks) <= 10:
            raise ValueError("任务数必须在 1..10 之间")
        if len({t.name for t in self.tasks}) != len(self.tasks):
            raise ValueError("任务名必须唯一")
        if not isinstance(self.cache_capacity, int) or self.cache_capacity < 1:
            raise ValueError("缓存容量必须是 >=1 的整数")
        if self.block_cost < 0 or self.startup_cost < 0:
            raise ValueError("单价不能为负")
        for block, window in self.windows.items():
            if not isinstance(block, int) or block < 0:
                raise ValueError("窗口表的键必须是非负块号")
            if not isinstance(window, BlockWindow):
                raise ValueError("窗口表的值必须是 BlockWindow")
        all_blocks = frozenset(b for t in self.tasks for b in t.blocks)
        if self.num_blocks is None:
            object.__setattr__(self, "num_blocks", (max(all_blocks) + 1))
        elif self.num_blocks <= max(all_blocks):
            raise ValueError("num_blocks 必须大于所有被引用的块号")


@dataclass(frozen=True)
class TickRecord:
    """单拍操作记录。

    ``read_interval`` 为 ``(起始块, 结束块)`` 闭区间，空转拍为 ``None``；
    ``evicted`` 为本拍读取前淘汰的块（保持块号升序）；
    ``verified`` 为本拍读取后完成校验的任务名（按输入任务顺序）。
    """

    tick: int
    evicted: tuple[int, ...]
    read_interval: Optional[tuple[int, int]]
    blocks_read: tuple[int, ...]
    startups: int
    verified: tuple[str, ...]
    cache_after: tuple[int, ...]


@dataclass(frozen=True)
class Schedule:
    """排程结果：逐拍记录与汇总成本。"""

    records: tuple[TickRecord, ...]
    total_cost: float
    total_blocks_read: int
    total_startups: int
    horizon: int
    cache_capacity: int


@dataclass(slots=True)
class _Node:
    cost: float
    blocks_read: int
    startups: int
    parent: Optional["_Node"]
    tick: int
    evicted: tuple[int, ...]
    interval: Optional[tuple[int, int]]
    cache: tuple[int, ...]
    done: int


def _subsets(values: Sequence[int]) -> Iterable[tuple[int, ...]]:
    """按集合大小、再按元素顺序枚举所有子集（含空集），输出均为升序元组。"""
    for size in range(len(values) + 1):
        for combo in combinations(values, size):
            yield combo


def _readable_intervals(
    tick: int,
    num_blocks: int,
    windows: Mapping[int, BlockWindow],
    cap: int,
) -> tuple[tuple[int, int], ...]:
    """枚举某拍所有可读的连续块区间。

    只枚举每个可读连续段内长度不超过缓存容量的区间（更长的区间永远装不进
    缓存，不可能可行），外加由调用方单独处理的空转。
    """
    readable = [b for b in range(num_blocks) if b not in windows or windows[b].contains(tick)]
    intervals: list[tuple[int, int]] = []
    start = 0
    while start < len(readable):
        end = start
        while end + 1 < len(readable) and readable[end + 1] == readable[end] + 1:
            end += 1
        lo = readable[start]
        hi = readable[end]
        for a in range(lo, hi + 1):
            upper = min(hi, a + cap - 1)
            for b in range(a, upper + 1):
                intervals.append((a, b))
        start = end + 1
    return tuple(intervals)


def solve(problem: Problem) -> Schedule:
    """求最低成本排程；无解时抛出 :class:`InfeasibleSchedule`。"""
    if not isinstance(problem, Problem):
        raise TypeError("solve 的参数必须是 Problem")

    tasks = list(problem.tasks)
    n = len(tasks)
    cap = problem.cache_capacity
    windows = problem.windows
    num_blocks = problem.num_blocks
    block_cost = problem.block_cost
    startup_cost = problem.startup_cost
    horizon = max(t.deadline for t in tasks)
    full = (1 << n) - 1

    task_masks = [frozenset(t.blocks) for t in tasks]
    task_bits = [1 << i for i in range(n)]

    # 前置可行性检查：单个任务都装不下缓存，或某块窗口完全错过任务截止拍。
    for task in tasks:
        if len(task.blocks) > cap:
            raise InfeasibleSchedule(
                f"任务 {task.name!r} 需要 {len(task.blocks)} 块，超过缓存容量 {cap}"
            )
    for i, task in enumerate(tasks):
        for block in task.blocks:
            window = windows.get(block)
            if window is not None and window.first_tick > task.deadline:
                raise InfeasibleSchedule(
                    f"任务 {task.name!r} 的块 {block} 在截止拍 {task.deadline} 前不可读"
                )

    intervals_by_tick = [
        _readable_intervals(t, num_blocks, windows, cap) for t in range(1, horizon + 1)
    ]

    def prune(layer: dict[tuple[int, frozenset[int]], _Node]) -> None:
        """同层支配剪枝：done 更多、缓存更满、成本不更高的节点支配对方。"""
        entries = list(layer.items())
        dominated: set[tuple[int, frozenset[int]]] = set()
        for i, (key_i, node_i) in enumerate(entries):
            done_i, cache_i = key_i
            for j, (key_j, node_j) in enumerate(entries):
                if i == j or key_j in dominated:
                    continue
                done_j, cache_j = key_j
                if (
                    node_j.cost <= node_i.cost
                    and (done_j & done_i) == done_i
                    and cache_i <= cache_j
                ):
                    dominated.add(key_i)
                    break
        for key in dominated:
            del layer[key]

    root = _Node(
        cost=0.0,
        blocks_read=0,
        startups=0,
        parent=None,
        tick=0,
        evicted=(),
        interval=None,
        cache=(),
        done=0,
    )
    layer: dict[tuple[int, frozenset[int]], _Node] = {(0, frozenset()): root}

    for tick_idx, tick in enumerate(range(1, horizon + 1), start=1):
        intervals = intervals_by_tick[tick_idx - 1]
        nxt: dict[tuple[int, frozenset[int]], _Node] = {}

        for (done, cache), node in layer.items():
            cache_tuple = tuple(sorted(cache))

            # 选择一：本拍空转，只可淘汰（空转淘汰没有任何收益，仅保留空淘汰）。
            idle_done = done
            for i, needed in enumerate(task_masks):
                if not (done & task_bits[i]) and needed <= cache:
                    idle_done |= task_bits[i]
            idle_key = (idle_done, cache)
            idle_node = _Node(
                cost=node.cost,
                blocks_read=node.blocks_read,
                startups=node.startups,
                parent=node,
                tick=tick,
                evicted=(),
                interval=None,
                cache=cache_tuple,
                done=idle_done,
            )
            old = nxt.get(idle_key)
            if old is None or (idle_node.cost, idle_node.blocks_read, idle_node.startups) < (
                old.cost,
                old.blocks_read,
                old.startups,
            ):
                nxt[idle_key] = idle_node

            # 选择二：读取一段连续区间；先枚举读取前的淘汰子集。
            for evicted in _subsets(cache_tuple):
                kept = frozenset(cache) - frozenset(evicted)
                for lo, hi in intervals:
                    read_blocks = frozenset(range(lo, hi + 1))
                    new_cache = kept | read_blocks
                    if len(new_cache) > cap:
                        continue
                    read_len = hi - lo + 1
                    new_cost = node.cost + read_len * block_cost + startup_cost
                    new_done = done
                    for i, needed in enumerate(task_masks):
                        if not (done & task_bits[i]) and needed <= new_cache:
                            new_done |= task_bits[i]
                    key = (new_done, new_cache)
                    cand = _Node(
                        cost=new_cost,
                        blocks_read=node.blocks_read + read_len,
                        startups=node.startups + 1,
                        parent=node,
                        tick=tick,
                        evicted=evicted,
                        interval=(lo, hi),
                        cache=tuple(sorted(new_cache)),
                        done=new_done,
                    )
                    old = nxt.get(key)
                    if old is None or (cand.cost, cand.blocks_read, cand.startups) < (
                        old.cost,
                        old.blocks_read,
                        old.startups,
                    ):
                        nxt[key] = cand

        # 截止拍检查：本拍结束时仍未完成、且截止拍已到的任务判死。
        for key in list(nxt):
            done, _cache = key
            for i, task in enumerate(tasks):
                if task.deadline == tick and not (done & task_bits[i]):
                    del nxt[key]
                    break
        prune(nxt)
        if not nxt:
            raise InfeasibleSchedule(f"到第 {tick} 拍已无可行状态")
        layer = nxt

    finalists = [node for (done, _cache), node in layer.items() if done == full]
    if not finalists:
        raise InfeasibleSchedule("全部拍耗尽仍有任务未完成")
    best = min(finalists, key=lambda nd: (nd.cost, nd.blocks_read, nd.startups))

    # 沿父指针回溯，还原逐拍记录。
    chain: list[_Node] = []
    cur: Optional[_Node] = best
    while cur is not None and cur.tick > 0:
        chain.append(cur)
        cur = cur.parent
    chain.reverse()

    records: list[TickRecord] = []
    for node in chain:
        if node.interval is None:
            blocks_read: tuple[int, ...] = ()
        else:
            lo, hi = node.interval
            blocks_read = tuple(range(lo, hi + 1))
        verified = tuple(
            tasks[i].name for i in range(n) if node.done & task_bits[i]
            and (node.parent is None or not (node.parent.done & task_bits[i]))
        )
        records.append(
            TickRecord(
                tick=node.tick,
                evicted=node.evicted,
                read_interval=node.interval,
                blocks_read=blocks_read,
                startups=0 if node.interval is None else 1,
                verified=verified,
                cache_after=node.cache,
            )
        )

    return Schedule(
        records=tuple(records),
        total_cost=best.cost,
        total_blocks_read=best.blocks_read,
        total_startups=best.startups,
        horizon=horizon,
        cache_capacity=cap,
    )


def tasks_from_objects(
    specs: Sequence[tuple[str, Iterable[int], int]],
    object_blocks: Mapping[str, Iterable[int]],
) -> list[Task]:
    """把“对象 -> 物理区段”的映射展开成物理块任务。

    ``specs`` 给出 ``(任务名, 对象名集合, 截止拍)``；``object_blocks`` 给出每个
    对象占用的物理块号。对象所需块取并集。
    """
    tasks: list[Task] = []
    for name, objects, deadline in specs:
        blocks: set[int] = set()
        for obj in objects:
            if obj not in object_blocks:
                raise KeyError(f"对象 {obj!r} 未在 object_blocks 中定义")
            blocks.update(object_blocks[obj])
        tasks.append(Task(name=name, blocks=frozenset(blocks), deadline=deadline))
    return tasks
