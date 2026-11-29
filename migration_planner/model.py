"""问题输入模型与一致性校验。

时间模型：时隙为 0..horizon-1 的离散整数。
- 日志在 arrival_slot 到达旧端（接替窗口内连续到达）。
- 快照块在某时隙开始下载、该时隙结束即落盘。
- 日志在某时隙应用、该时隙结束即推进发布水位。
- 切换发生在某时隙 s 的边界：计划在 0..s-1 执行，s 起新端承接流量。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class LinkKind(str, Enum):
    """两条带断窗的链路。"""

    SNAPSHOT = "snapshot"  # 快照链路：并行下载多个快照块
    LOG = "log"            # 日志链路：顺序应用相关日志


class BlockKind(str, Enum):
    """快照块种类。"""

    FULL = "full"            # 完整（基线）快照块
    INCREMENTAL = "inc"      # 增量快照块


class ActionKind(str, Enum):
    """规划动作种类。"""

    DOWNLOAD = "download"
    APPLY_LOG = "apply_log"
    CONFIRM = "confirm"


class LogStatus(str, Enum):
    """回放时单条日志的处置结论。"""

    COVERED_BY_SNAPSHOT = "covered_by_snapshot"  # 已被某快照水位覆盖
    APPLIED_IN_PLAN = "applied_in_plan"          # 计划中按序应用
    BACKLOGGED_AT_SWITCH = "backlogged_at_switch"  # 切换时仍积压
    NOT_YET_ARRIVED = "not_yet_arrived"          # 切换时隙之后才到达
    UNRECOVERABLE_GAP = "unrecoverable_gap"      # 前序缺口，无法在落点恢复


@dataclass(frozen=True)
class Link:
    """一条带断窗的链路。

    outages 为闭区间 (start, end) 列表，区间内（含两端）该时隙不可用。
    """

    kind: LinkKind
    outages: tuple[tuple[int, int], ...] = ()

    def unavailable_slots(self, horizon: int) -> frozenset[int]:
        slots: set[int] = set()
        for start, end in self.outages:
            if start > end:
                raise ValueError(f"断窗起点 {start} 大于终点 {end}")
            if start < 0 or end >= horizon:
                raise ValueError(f"断窗 ({start}, {end}) 越界，horizon={horizon}")
            slots.update(range(start, end + 1))
        return frozenset(slots)


@dataclass(frozen=True)
class LogEntry:
    """一条有限日志轨迹中的日志。

    lsn 为该表内单调的日志序号；size 为其落盘工作区占用（仅在已到达未应用期间计入）。
    """

    table: str
    lsn: int
    arrival_slot: int
    size: int = 0


@dataclass(frozen=True)
class SnapshotBlock:
    """一个快照块（完整块或增量块）。

    watermark: 该块落盘后，对应表可直接发布到的日志水位（已包含 <= watermark 的全部日志）。
    size: 落盘后永久占用的工作区大小。
    depends_on: 增量块依赖的基线块标识；完整块为 None。
    """

    block_id: str
    table: str
    kind: BlockKind
    watermark: int
    size: int
    depends_on: str | None = None
    earliest_slot: int = 0  # 该块最早可下载的时隙（默认 0 即可取）

    def __post_init__(self) -> None:
        if self.size < 0:
            raise ValueError(f"块 {self.block_id} 大小不能为负")
        if self.watermark < 0:
            raise ValueError(f"块 {self.block_id} 水位不能为负")
        if self.kind is BlockKind.INCREMENTAL and self.depends_on is None:
            raise ValueError(f"增量块 {self.block_id} 必须声明 depends_on")
        if self.kind is BlockKind.FULL and self.depends_on is not None:
            raise ValueError(f"完整块 {self.block_id} 不能声明 depends_on")


@dataclass(frozen=True)
class Problem:
    """一次离散时间迁移规划的完整输入。"""

    logs: tuple[LogEntry, ...]
    links: tuple[Link, ...]
    blocks: tuple[SnapshotBlock, ...]
    workspace_limit: int
    max_backlog: int
    horizon: int = 20
    max_blocks: int = 8

    # ---- 派生索引（在 __post_init__ 中构建并校验） ----
    link_unavailable: dict[LinkKind, frozenset[int]] = field(
        default_factory=dict, compare=False
    )
    table_full: dict[str, SnapshotBlock] = field(
        default_factory=dict, compare=False
    )
    table_blocks: dict[str, tuple[SnapshotBlock, ...]] = field(
        default_factory=dict, compare=False
    )
    table_logs: dict[str, tuple[LogEntry, ...]] = field(
        default_factory=dict, compare=False
    )
    block_by_id: dict[str, SnapshotBlock] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        self._validate()

    # ------------------------------------------------------------------ #
    def _validate(self) -> None:
        if self.horizon <= 0 or self.horizon > 20:
            raise ValueError("horizon 必须在 1..20 之间（题面上限 20 个时隙）")
        if self.max_blocks != 8:
            # 题面固定最多八个快照块；保留参数仅用于可读性，拒绝非约定值。
            raise ValueError("max_blocks 必须为题面约定值 8")
        if len(self.blocks) > self.max_blocks:
            raise ValueError(
                f"快照块数 {len(self.blocks)} 超过上限 {self.max_blocks}"
            )
        if self.workspace_limit < 0:
            raise ValueError("workspace_limit 不能为负")
        if self.max_backlog < 0:
            raise ValueError("max_backlog 不能为负")

        # 链路：恰好两条，各一种类。
        kinds = [link.kind for link in self.links]
        if sorted(kinds, key=lambda k: k.value) != [
            LinkKind.LOG,
            LinkKind.SNAPSHOT,
        ]:
            raise ValueError("links 必须恰好包含一条 SNAPSHOT 链路和一条 LOG 链路")

        unavailable: dict[LinkKind, frozenset[int]] = {}
        for link in self.links:
            unavailable[link.kind] = link.unavailable_slots(self.horizon)
        object.__setattr__(self, "link_unavailable", unavailable)

        # 块标识唯一、依赖闭合。
        block_by_id: dict[str, SnapshotBlock] = {}
        for block in self.blocks:
            if block.block_id in block_by_id:
                raise ValueError(f"快照块标识重复: {block.block_id}")
            block_by_id[block.block_id] = block
        for block in self.blocks:
            if block.depends_on is not None and block.depends_on not in block_by_id:
                raise ValueError(
                    f"块 {block.block_id} 依赖的 {block.depends_on} 不存在"
                )
            dep = block_by_id.get(block.depends_on) if block.depends_on else None
            if dep is not None:
                if dep.table != block.table:
                    raise ValueError(
                        f"块 {block.block_id} 与依赖 {dep.block_id} 不属于同一张表"
                    )
                if dep.kind is not BlockKind.FULL:
                    raise ValueError(
                        f"增量块 {block.block_id} 的直接依赖 {dep.block_id} 必须是完整块"
                    )
            if not (0 <= block.earliest_slot < self.horizon):
                raise ValueError(
                    f"块 {block.block_id} 的 earliest_slot 越界: {block.earliest_slot}"
                )
        object.__setattr__(self, "block_by_id", block_by_id)

        # 每张表恰好一个完整块；增量块 0..n 个。
        table_full: dict[str, SnapshotBlock] = {}
        table_blocks: dict[str, SnapshotBlock] = {}
        for block in self.blocks:
            table_blocks.setdefault(block.table, []).append(block)
            if block.kind is BlockKind.FULL:
                if block.table in table_full:
                    raise ValueError(f"表 {block.table} 存在多个完整块")
                table_full[block.table] = block
        for table, blks in table_blocks.items():
            watermarks = [b.watermark for b in blks]
            if len(set(watermarks)) != len(watermarks):
                raise ValueError(f"表 {table} 的块水位存在重复")
            full = table_full.get(table)
            for block in blks:
                if block is full:
                    continue
                if block.watermark <= full.watermark:
                    raise ValueError(
                        f"表 {table} 增量块 {block.block_id} 水位必须高于完整块水位"
                    )
        object.__setattr__(
            self,
            "table_blocks",
            {t: tuple(sorted(bs, key=lambda b: b.watermark)) for t, bs in table_blocks.items()},
        )
        object.__setattr__(self, "table_full", table_full)

        # 日志：到达时隙合法、同表 lsn 唯一且轨迹有序。
        table_logs: dict[str, list[LogEntry]] = {}
        for entry in self.logs:
            if not (0 <= entry.arrival_slot < self.horizon):
                raise ValueError(
                    f"日志 {entry.table}#{entry.lsn} 到达时隙越界: {entry.arrival_slot}"
                )
            if entry.size < 0:
                raise ValueError(f"日志 {entry.table}#{entry.lsn} 大小不能为负")
            table_logs.setdefault(entry.table, []).append(entry)
        for table, entries in table_logs.items():
            lsns = [e.lsn for e in entries]
            if len(set(lsns)) != len(lsns):
                raise ValueError(f"表 {table} 的日志 lsn 存在重复")
            entries.sort(key=lambda e: e.lsn)
            # 同一表内轨迹按到达顺序给出：lsn 增大时到达时隙不可倒退。
            for prev, cur in zip(entries, entries[1:]):
                if cur.arrival_slot < prev.arrival_slot:
                    raise ValueError(
                        f"表 {table} 日志 lsn {cur.lsn} 的到达时隙早于前序日志"
                    )
        object.__setattr__(
            self,
            "table_logs",
            {t: tuple(sorted(es, key=lambda e: e.lsn)) for t, es in table_logs.items()},
        )

        # 每张出现日志的表都必须有完整基线，否则相关日志永远无法应用。
        for table in table_logs:
            if table not in table_full:
                raise ValueError(f"表 {table} 有日志轨迹但缺少完整快照块")

    # ------------------------------------------------------------------ #
    # 便捷查询
    # ------------------------------------------------------------------ #
    def snapshot_down(self, kind: LinkKind, slot: int) -> bool:
        """该时隙指定链路是否处于断窗。"""

        return slot in self.link_unavailable[kind]

    def final_watermark(self, table: str) -> int:
        """该表全部快照落盘后的水位（取最高块水位；无块时为 -1 语义不适用）。"""

        return max(b.watermark for b in self.table_blocks[table])

    def pending_logs(self, table: str) -> tuple[LogEntry, ...]:
        """该表高于最终快照水位、必须靠日志应用才能发布的日志。"""

        wm = self.final_watermark(table)
        return tuple(e for e in self.table_logs.get(table, ()) if e.lsn > wm)

    def covered_logs(self, table: str) -> tuple[LogEntry, ...]:
        """已被某快照水位覆盖、无需应用的日志。"""

        wm = self.final_watermark(table)
        return tuple(e for e in self.table_logs.get(table, ()) if e.lsn <= wm)
