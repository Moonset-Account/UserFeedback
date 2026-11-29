"""离散时间迁移规划器：求最早安全切换方案。

搜索方式：
- 候选切换时隙 s 从 1 到 horizon 依次尝试，第一个可行的 s 即最早安全切换点。
- 对固定 s，在时隙 0..s-1 上做逐拍 DFS，每拍决定：
  * 快照链路可用时下载哪些块（不同表可并行、同表每拍至多一个、增量须等基线落盘）；
  * 日志链路可用时至多应用一条“下一条可应用”的日志（按表内 lsn 顺序）；
  * 两链路均空闲且可用的一拍可做增量水位确认（全程一次）。
- 记忆化 + 同拍支配剪枝：状态为 (落盘块位掩码, 已应用日志位掩码, 确认标记)。
  确认是不可逆的独占动作，confirmed=0/1 两组前沿独立维护；同组内仅当另一状态
  的落盘块与已应用日志均为超集（至少一维严格）才判定支配。同一状态可由多条
  互不支配的父路径到达，全部保留供路径重建。
- 下界剪枝：剩余时隙数必须不少于“各表未落地块数的最大值 + 确认拍”与
  “窗口内必须应用的日志数 + 确认拍”两者的较大者。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import (
    ActionKind,
    BlockKind,
    LinkKind,
    LogEntry,
    Problem,
    SnapshotBlock,
)


@dataclass(frozen=True)
class ScheduledAction:
    """计划中的一个动作（一个时隙可含多个并行下载动作）。"""

    slot: int
    kind: ActionKind
    table: str
    ref: str  # 块标识，或 "表名:lsn"，确认动作为 "watermark-confirm"

    @staticmethod
    def download(slot: int, block: SnapshotBlock) -> "ScheduledAction":
        return ScheduledAction(slot, ActionKind.DOWNLOAD, block.table, block.block_id)

    @staticmethod
    def apply_log(slot: int, entry: LogEntry) -> "ScheduledAction":
        return ScheduledAction(
            slot, ActionKind.APPLY_LOG, entry.table, f"{entry.table}:{entry.lsn}"
        )

    @staticmethod
    def confirm(slot: int) -> "ScheduledAction":
        return ScheduledAction(slot, ActionKind.CONFIRM, "-", "watermark-confirm")


@dataclass(frozen=True)
class Plan:
    """最早安全切换方案。"""

    feasible: bool
    switch_slot: int | None
    actions: tuple[ScheduledAction, ...]
    backlog_at_switch: int
    landed_blocks: tuple[str, ...]  # 按落盘时隙排列
    reason: str = ""  # 不可行时的原因


def solve(problem: Problem) -> Plan:
    """求最早安全切换方案；不可行时返回 feasible=False 的 Plan。"""

    scheduler = _Scheduler(problem)
    for switch_slot in range(1, problem.horizon + 1):
        plan = scheduler.try_switch_at(switch_slot)
        if plan is not None:
            return plan
    return Plan(
        feasible=False,
        switch_slot=None,
        actions=(),
        backlog_at_switch=0,
        landed_blocks=(),
        reason=(
            f"在 horizon={problem.horizon} 内不存在满足全部约束的安全切换方案"
        ),
    )


def earliest_safe_switch(problem: Problem):
    """便捷封装：求解并立即逐拍回放复核，返回 (plan, report)。"""

    from .verify import replay_and_verify

    plan = solve(problem)
    report = replay_and_verify(problem, plan)
    return plan, report


class _Scheduler:
    def __init__(self, problem: Problem) -> None:
        self.p = problem
        self.blocks: tuple[SnapshotBlock, ...] = problem.blocks
        self.n_blocks = len(self.blocks)
        self.all_landed = (1 << self.n_blocks) - 1

        self.idx_of_block = {b.block_id: i for i, b in enumerate(self.blocks)}
        self.block_size = [b.size for b in self.blocks]
        self.block_table = [b.table for b in self.blocks]
        # 同表块索引（按水位升序，model 层已保证）。
        self.blocks_of_table: dict[str, list[int]] = {}
        for i, b in enumerate(self.blocks):
            self.blocks_of_table.setdefault(b.table, []).append(i)
        self.dep_mask = [0] * self.n_blocks
        for i, b in enumerate(self.blocks):
            if b.depends_on is not None:
                self.dep_mask[i] = 1 << self.idx_of_block[b.depends_on]

        # 全局待应用日志（高于各表最终快照水位），编号为位掩码位。
        self.pending: list[LogEntry] = []
        for table in sorted(problem.table_logs):
            self.pending.extend(problem.pending_logs(table))
        self.n_pending = len(self.pending)
        self.log_index: dict[tuple[str, int], int] = {
            (e.table, e.lsn): i for i, e in enumerate(self.pending)
        }
        self.pending_of_table: dict[str, list[int]] = {}
        for i, e in enumerate(self.pending):
            self.pending_of_table.setdefault(e.table, []).append(i)
        # lsn 缺口之后的日志永远无法顺序应用，不参与“必须应用”的下界估算，
        # 但仍会在切换时按积压/缺口核对。
        self.applyable_pending: set[int] = set()
        for table, indices in self.pending_of_table.items():
            expected = problem.final_watermark(table) + 1
            for i in indices:
                if self.pending[i].lsn != expected:
                    break
                self.applyable_pending.add(i)
                expected = self.pending[i].lsn + 1
        # 每拍到达的待应用日志位掩码。
        self.arrivals = [0] * problem.horizon
        for i, e in enumerate(self.pending):
            self.arrivals[e.arrival_slot] |= 1 << i
        # 累计到达掩码（含当前拍）。
        self.arrived_by = [0] * problem.horizon
        acc = 0
        for t in range(problem.horizon):
            acc |= self.arrivals[t]
            self.arrived_by[t] = acc

    # ------------------------------------------------------------------ #
    # 派生状态计算
    # ------------------------------------------------------------------ #
    def _landed_bytes(self, landed: int) -> int:
        total = 0
        mask = landed
        while mask:
            low = mask & -mask
            total += self.block_size[low.bit_length() - 1]
            mask ^= low
        return total

    def _table_watermark(self, table: str, landed: int) -> int:
        wm = -1
        for i in self.blocks_of_table.get(table, ()):
            if landed & (1 << i):
                wm = max(wm, self.blocks[i].watermark)
        return wm

    def _current_watermark(self, table: str, landed: int, applied: int) -> int:
        """当前可发布水位：已落盘快照水位与已应用日志 lsn 的较大者。"""

        wm = self._table_watermark(table, landed)
        for i in self.pending_of_table.get(table, ()):
            if applied & (1 << i):
                wm = max(wm, self.pending[i].lsn)
        return wm

    def _spool_bytes(self, applied: int, arrived: int) -> int:
        queued = arrived & ~applied
        total = 0
        mask = queued
        while mask:
            low = mask & -mask
            total += self.pending[low.bit_length() - 1].size
            mask ^= low
        return total

    # ------------------------------------------------------------------ #
    def try_switch_at(self, switch_slot: int) -> Plan | None:
        """尝试在 switch_slot 边界切换，返回 Plan 或 None。"""

        p = self.p
        # parent[key] 收集该状态所有非支配父链，每条为 (prev_key, 本拍动作)。
        # 同一状态可能由“先确认后下载”与“先下载后确认”等不同路径到达，
        # 父状态资源互不包含，必须都保留，重建时任选一条可回溯到起点的。
        parent: dict[tuple, list[tuple[tuple, tuple[ScheduledAction, ...]]]] = {}
        # 按确认标记分组的非支配前沿：confirmed=0/1 各自独立维护，
        # 因为确认是不可逆的独占动作，已确认状态不具备“再安排一个空闲拍”
        # 的自由度，不能在资源维度上支配未确认状态。
        frontier: dict[int, dict[int, list[tuple[int, int]]]] = {
            0: {0: [(0, 0)], 1: []}
        }
        start_key = (0, 0, 0, 0)
        parent[start_key] = [(start_key, ())]

        def dominated(
            slot: int, landed: int, applied: int, confirmed: int
        ) -> bool:
            for l2, a2 in frontier.get(slot, {}).get(confirmed, ()):
                if (
                    (l2 & landed) == landed
                    and (a2 & applied) == applied
                    and (l2, a2) != (landed, applied)
                ):
                    return True
            return False

        def remember(
            slot: int,
            landed: int,
            applied: int,
            confirmed: int,
            prev_key: tuple,
            actions: tuple[ScheduledAction, ...],
        ) -> None:
            key = (slot, landed, applied, confirmed)
            if dominated(slot, landed, applied, confirmed):
                return
            groups = frontier.setdefault(slot, {0: [], 1: []})
            if key in parent:
                # 状态已存在：登记另一条非支配父链，供重建时选择。
                parent[key].append((prev_key, actions))
                return
            kept = []
            for l2, a2 in groups[confirmed]:
                resource_dominated = (
                    (landed & l2) == l2
                    and (applied & a2) == a2
                    and (landed, applied) != (l2, a2)
                )
                if not resource_dominated:
                    kept.append((l2, a2))
            kept.append((landed, applied))
            groups[confirmed] = kept
            parent[key] = [(prev_key, actions)]

        for t in range(switch_slot):
            if t not in frontier:
                return None
            snap_down = p.snapshot_down(LinkKind.SNAPSHOT, t)
            log_down = p.snapshot_down(LinkKind.LOG, t)
            arrived = self.arrived_by[t]

            current: list[tuple[int, int, int]] = [
                (landed, applied, confirmed)
                for confirmed, pairs in frontier[t].items()
                for landed, applied in pairs
            ]
            for landed, applied, confirmed in list(current):
                key = (t, landed, applied, confirmed)
                if key not in parent:
                    continue  # 被同组支配状态淘汰的状态不再扩展
                if not self._remaining_feasible(
                    t, switch_slot, landed, applied, confirmed
                ):
                    continue
                download_choices = (
                    self._download_choices(t, landed) if not snap_down else [()]
                )
                apply_choices = (
                    self._apply_choices(landed, applied, arrived)
                    if not log_down
                    else [None]
                )

                for dl in download_choices:
                    new_landed = landed
                    for i in dl:
                        new_landed |= 1 << i
                    for log_idx in apply_choices:
                        new_applied = (
                            applied if log_idx is None else applied | (1 << log_idx)
                        )
                        # 确认动作需要两链路均可用且本拍完全空闲。
                        can_confirm = (
                            not snap_down
                            and not log_down
                            and not dl
                            and log_idx is None
                            and not confirmed
                        )
                        confirm_variants = [(confirmed, False)]
                        if can_confirm:
                            confirm_variants.append((1, True))

                        for new_conf, do_confirm in confirm_variants:
                            # 落盘工作区约束：已落盘块 + 本拍末仍积压的待应用日志。
                            spool = self._spool_bytes(new_applied, arrived)
                            if (
                                self._landed_bytes(new_landed) + spool
                                > p.workspace_limit
                            ):
                                continue
                            actions = list(
                                ScheduledAction.download(t, self.blocks[i])
                                for i in dl
                            )
                            if log_idx is not None:
                                actions.append(
                                    ScheduledAction.apply_log(t, self.pending[log_idx])
                                )
                            if do_confirm:
                                actions.append(ScheduledAction.confirm(t))
                            remember(
                                t + 1,
                                new_landed,
                                new_applied,
                                new_conf,
                                key,
                                tuple(actions),
                            )

        # 终点判定。
        goal_states = [
            (landed, applied, 1)
            for landed, applied in frontier.get(switch_slot, {}).get(1, ())
            if landed == self.all_landed
        ]
        arrived_before_switch = (
            self.arrived_by[switch_slot - 1] if switch_slot > 0 else 0
        )
        for landed, applied, confirmed in goal_states:
            backlog_mask = arrived_before_switch & ~applied
            if backlog_mask.bit_count() <= p.max_backlog:
                actions = self._reconstruct(
                    parent, (switch_slot, landed, applied, confirmed)
                )
                landed_order = tuple(
                    a.ref
                    for a in actions
                    if a.kind is ActionKind.DOWNLOAD
                )
                return Plan(
                    feasible=True,
                    switch_slot=switch_slot,
                    actions=tuple(actions),
                    backlog_at_switch=backlog_mask.bit_count(),
                    landed_blocks=landed_order,
                )
        return None

    # ------------------------------------------------------------------ #
    def _download_choices(self, slot: int, landed: int) -> list[tuple[int, ...]]:
        """枚举本拍合法的下载块组合：同表至多一个、依赖已落盘、到点可取。"""

        p = self.p
        eligible: list[int] = []
        for i, block in enumerate(self.blocks):
            if landed & (1 << i):
                continue
            if slot < block.earliest_slot:
                continue
            if self.dep_mask[i] and not (landed & self.dep_mask[i]):
                continue
            if p.snapshot_down(LinkKind.SNAPSHOT, slot):
                continue
            eligible.append(i)

        # 按表分组，同表最多选一个；先按表生成候选再做笛卡尔积。
        by_table: dict[str, list[int]] = {}
        for i in eligible:
            by_table.setdefault(self.block_table[i], []).append(i)
        groups = list(by_table.values())
        choices: list[tuple[int, ...]] = [()]

        def total_size(indices: tuple[int, ...]) -> int:
            return sum(self.block_size[i] for i in indices)

        for group in groups:
            choices = [
                cur + (i,) for cur in choices for i in group
            ] + choices
        # 大块优先、块多优先，帮助尽快得到可行路径。
        choices.sort(key=lambda c: (total_size(c), len(c)), reverse=True)
        return choices

    def _apply_choices(
        self, landed: int, applied: int, arrived: int
    ) -> list[int | None]:
        """枚举本拍可应用的日志（每拍至多一条），含空操作 None。"""

        candidates: list[int] = []
        for table, indices in self.pending_of_table.items():
            full = self.p.table_full[table]
            if not (landed & (1 << self.idx_of_block[full.block_id])):
                continue  # 依赖该表增量的日志必须等对应基线落盘
            expected_lsn = self._current_watermark(table, landed, applied) + 1
            idx = self.log_index.get((table, expected_lsn))
            if idx is None:
                continue  # 存在 lsn 缺口：该表后续日志本计划内不可应用
            if applied & (1 << idx):
                continue
            if arrived & (1 << idx):
                candidates.append(idx)
        # 早到达的优先；None 表示本拍不应用（留给确认或避让）。
        candidates.sort(key=lambda i: self.pending[i].arrival_slot)
        return [None] + candidates

    def _remaining_feasible(
        self,
        slot: int,
        switch_slot: int,
        landed: int,
        applied: int,
        confirmed: int,
    ) -> bool:
        """下界剪枝：剩余时隙至少要够落块、应用“必须应用”的日志与确认。

        - 不同表的块可同拍并行，同表块（基线->增量）必须串行，
          故落块下界为各表未落地块数的最大值；
        - 允许积压 max_backlog 条，窗口内只须应用
          max(0, 切换前已到达的可应用未应用日志 - max_backlog) 条；
        - 确认需要两链路均空闲的独占拍，与“有下载的拍”不可重叠，
          但可与纯日志应用拍并行（日志链路同时只能做一件事，故取下界时
          保守地不与应用拍重叠，仅保证剪枝不会误杀可行解）。
        """

        remain_slots = switch_slot - slot
        download_slots_needed = 0
        for table, indices in self.blocks_of_table.items():
            unlanded = sum(1 for i in indices if not (landed & (1 << i)))
            download_slots_needed = max(download_slots_needed, unlanded)

        arrived_before_switch = (
            self.arrived_by[switch_slot - 1] if switch_slot > 0 else 0
        )
        must_apply = 0
        for i in self.applyable_pending:
            bit = 1 << i
            if (arrived_before_switch & bit) and not (applied & bit):
                must_apply += 1
        must_apply = max(0, must_apply - self.p.max_backlog)

        need_confirm = 1 - confirmed
        # 确认拍与下载拍互斥；日志应用可与下载并行，但应用本身每拍一条。
        needed = max(
            download_slots_needed + need_confirm,
            must_apply + need_confirm,
        )
        return needed <= remain_slots

    def _reconstruct(
        self,
        parent: dict[tuple, list[tuple[tuple, tuple[ScheduledAction, ...]]]],
        goal_key: tuple,
    ) -> list[ScheduledAction]:
        """从终点沿多父链回溯到起点；某条父链断裂时尝试其他父链。"""

        ordered: list[ScheduledAction] = []
        key = goal_key
        # 每个 key 已尝试过的父链下标，回溯后换另一条。
        tried: dict[tuple, int] = {}
        stack: list[tuple] = []
        while key != (0, 0, 0, 0):
            chains = parent.get(key)
            if not chains:
                # 当前路径断裂，回退到上一个分叉点。
                if not stack:
                    raise RuntimeError("路径重建失败：终点无法回溯到起点")
                key, popped_actions = stack.pop()
                for action in popped_actions:
                    ordered.remove(action)
                continue
            idx = tried.get(key, 0)
            if idx >= len(chains):
                if not stack:
                    raise RuntimeError("路径重建失败：所有父链均断裂")
                key, popped_actions = stack.pop()
                for action in popped_actions:
                    ordered.remove(action)
                continue
            tried[key] = idx + 1
            prev_key, actions = chains[idx]
            stack.append((key, actions))
            ordered.extend(actions)
            key = prev_key
        ordered.sort(key=lambda a: (a.slot, a.kind.value))
        return ordered
