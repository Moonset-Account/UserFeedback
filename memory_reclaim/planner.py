"""回收方案规划器：枚举可选节点子集并按题面规则选优。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Hashable, Iterable, Mapping, Sequence

from .errors import (
    ConfirmedGenerationError,
    InfeasibleTargetError,
    InvalidTreeError,
    ReclaimError,
)
from .model import Node, PageMapping, build_tree


class ConfirmOutcome(Enum):
    """执行确认的结果类别。"""

    CONFIRMED = "confirmed"                      # 快照未变，原方案直接确认
    RECALCULATED = "recalculated"                # 状态已变，重算得到新方案
    INFEASIBLE_AFTER_RECALCULATION = "infeasible_after_recalculation"


@dataclass(frozen=True)
class PlanResult:
    """一次规划（或重算）得到的回收方案。"""

    selected_node_ids: tuple[Hashable, ...]
    business_loss: float
    target_pages: int
    freed_page_ids: tuple[Hashable, ...]
    freed_count: int
    active_leaf_count: int
    total_leaves: int
    remaining_leaves_by_node: dict[Hashable, int]
    remaining_leaves_by_level: dict[int, int]
    snapshot_generation: int

    @property
    def meets_target(self) -> bool:
        return self.freed_count >= self.target_pages


@dataclass(frozen=True)
class ConfirmResult:
    """并发确认的结果。"""

    outcome: ConfirmOutcome
    plan: PlanResult | None
    target_pages: int
    snapshot_generation: int
    observed_generation: int
    originally_selected: tuple[Hashable, ...]
    changed_page_ids: tuple[Hashable, ...] = field(default_factory=tuple)
    max_freeable_after_recalc: int | None = None


class ReclaimPlanner:
    """根据容器树快照选择业务损失最小的回收组合。

    :param root: 容器树的根节点（:class:`~memory_reclaim.model.Node`）。
    :param external_holders: 已转给别的组、由树外实体持有的页；这些页在
        本次回收中不可能释放。映射为 ``page_id -> 持有者描述``，描述仅作展示。
    :raises InvalidTreeError: 树结构非法，或可中止节点超过 18 个。
    """

    MAX_SELECTABLE = 18

    def __init__(
        self,
        root: Node,
        *,
        external_holders: Mapping[Hashable, Any] | None = None,
    ) -> None:
        root.validate_tree()
        self.root = root
        self.nodes: tuple[Node, ...] = root.iter_nodes()
        self.leaves: tuple[Node, ...] = tuple(n for n in self.nodes if n.is_leaf)
        self.total_leaves = len(self.leaves)

        self._leaf_index: dict[Hashable, int] = {
            leaf.node_id: i for i, leaf in enumerate(self.leaves)
        }
        self.all_leaf_mask = (1 << self.total_leaves) - 1

        # 可中止节点按节点号排序，保证枚举下标与并列定序规则一致。
        self.selectables: tuple[Node, ...] = tuple(
            sorted(
                (n for n in self.nodes if n.abort_cost is not None),
                key=lambda n: n.node_id,
            )
        )
        if len(self.selectables) > self.MAX_SELECTABLE:
            raise InvalidTreeError(
                f"可中止节点至多 {self.MAX_SELECTABLE} 个，实际 {len(self.selectables)} 个"
            )
        self._selectable_index: dict[Hashable, int] = {
            n.node_id: i for i, n in enumerate(self.selectables)
        }
        self._selectable_leaf_masks = tuple(
            self._subtree_leaf_mask(n) for n in self.selectables
        )
        self._selectable_costs = tuple(
            float(n.abort_cost) for n in self.selectables  # type: ignore[arg-type]
        )

        # 活跃叶保留约束：(子树叶掩码, 允许被杀叶数上限)
        self._constraints: tuple[tuple[int, int], ...] = tuple(
            (self._subtree_leaf_mask(n), n.subtree_leaf_count - n.min_active_leaves)
            for n in self.nodes
            if n.min_active_leaves > 0
        )

        external = external_holders or {}
        self.external_pages: frozenset[Hashable] = frozenset(external)
        self.external_holders = dict(external)
        self._last_plan_ids: tuple[Hashable, ...] = ()

        self._rebuild_page_state()

    # ------------------------------------------------------------------ #
    # 构造辅助
    # ------------------------------------------------------------------ #
    @classmethod
    def from_spec(
        cls,
        tree_spec: Mapping[str, Any],
        *,
        external_holders: Mapping[Hashable, Any] | None = None,
    ) -> "ReclaimPlanner":
        """:meth:`build_tree` 与构造函数的便捷组合。"""
        return cls(build_tree(tree_spec), external_holders=external_holders)

    def _subtree_leaf_mask(self, node: Node) -> int:
        mask = 0
        for leaf in self.leaves:
            ancestor: Node | None = leaf
            while ancestor is not None:
                if ancestor is node:
                    mask |= 1 << self._leaf_index[leaf.node_id]
                    break
                ancestor = ancestor.parent
        return mask

    def _rebuild_page_state(self) -> None:
        """根据当前进程映射重建页持有者/锁页/世代等状态。

        确认阶段用最新快照重建 planner 时复用本方法，保持页判定口径一致。
        """
        holder_masks: dict[Hashable, int] = {}
        locked_pages: set[Hashable] = set()
        generation = 0
        for leaf in self.leaves:
            bit = 1 << self._leaf_index[leaf.node_id]
            for proc in leaf.processes:
                for mapping in proc.mappings:
                    holder_masks[mapping.page_id] = (
                        holder_masks.get(mapping.page_id, 0) | bit
                    )
                    if mapping.locked:
                        locked_pages.add(mapping.page_id)
                    if mapping.generation > generation:
                        generation = mapping.generation

        self.holder_masks: dict[Hashable, int] = holder_masks
        self.locked_pages: frozenset[Hashable] = frozenset(locked_pages)
        self.snapshot_generation = generation

        # 可释放页：有树内持有者、未锁定、没有树外持有者。
        # 按“持有者叶掩码”分组，同组页在任一选择下释放状态完全一致。
        groups: dict[int, list[Hashable]] = {}
        for page_id, mask in holder_masks.items():
            if page_id in locked_pages or page_id in self.external_pages:
                continue
            groups.setdefault(mask, []).append(page_id)
        self._page_groups: tuple[tuple[int, tuple[Hashable, ...]], ...] = tuple(
            sorted(
                ((mask, tuple(sorted(pages, key=_sort_key))) for mask, pages in groups.items()),
                key=lambda item: item[0],
            )
        )

    # ------------------------------------------------------------------ #
    # 公共 API
    # ------------------------------------------------------------------ #
    def plan(self, target_pages: int) -> PlanResult:
        """枚举全部可选组合，返回满足 ``target_pages`` 的最优方案。

        优选顺序：业务损失最小 → 活跃叶最多（多留活跃叶）→
        选中节点号字典序最小。
        """
        if not isinstance(target_pages, int) or isinstance(target_pages, bool):
            raise InvalidTreeError("target_pages 必须是非负整数")
        if target_pages < 0:
            raise InvalidTreeError(f"target_pages 不能为负：{target_pages}")

        n = len(self.selectables)
        size = 1 << n
        killed_masks = [0] * size
        loss_sums = [0.0] * size

        best_mask: int | None = None
        best_loss = 0.0
        best_active = -1
        best_freed = -1
        max_freeable = 0

        leaf_masks = self._selectable_leaf_masks
        costs = self._selectable_costs
        constraints = self._constraints
        page_groups = self._page_groups
        all_leaf_mask = self.all_leaf_mask

        for subset in range(size):
            low_bit = subset & -subset
            if low_bit:
                idx = low_bit.bit_length() - 1
                prev = subset ^ low_bit
                killed = killed_masks[prev] | leaf_masks[idx]
                loss = loss_sums[prev] + costs[idx]
            else:
                killed = 0
                loss = 0.0
            killed_masks[subset] = killed
            loss_sums[subset] = loss

            # 活跃叶保留约束。
            feasible = True
            for subtree_mask, max_kill in constraints:
                if (killed & subtree_mask).bit_count() > max_kill:
                    feasible = False
                    break
            if not feasible:
                continue

            freed_pages = self._freed_pages_for_killed(killed, page_groups)
            freed_count = len(freed_pages)
            if freed_count > max_freeable:
                max_freeable = freed_count
            if freed_count < target_pages:
                continue

            active = self.total_leaves - killed.bit_count()
            if best_mask is None or self._prefer(
                subset, loss, active, best_mask, best_loss, best_active
            ):
                best_mask = subset
                best_loss = loss
                best_active = active
                best_freed = freed_count

        if best_mask is None:
            raise InfeasibleTargetError(target_pages, max_freeable)

        return self._build_result(best_mask, target_pages, best_freed, best_loss)

    def evaluate(
        self, selected_node_ids: Iterable[Hashable], target_pages: int = 0
    ) -> PlanResult:
        """评估给定的一组可中止节点（不做枚举优化，用于外部指定方案）。

        会校验节点存在、约束未被违反，并如实计算释放页与剩余叶数。
        """
        subset = self._ids_to_subset(selected_node_ids)
        killed = self._killed_mask(subset)
        self._check_constraints(killed)
        freed = self._freed_pages_for_killed(killed, self._page_groups)
        active = self.total_leaves - killed.bit_count()
        return self._build_result(
            subset,
            target_pages,
            len(freed),
            loss=sum(
                self._selectable_costs[i]
                for i in self._iter_set_bits(subset)
            ),
            freed_pages=freed,
            active_override=active,
        )

    def confirm(
        self,
        latest_tree_spec: Mapping[str, Any],
        *,
        target_pages: int,
        observed_generation: int,
        latest_external_holders: Mapping[Hashable, Any] | None = None,
    ) -> ConfirmResult:
        """执行前确认：若共享页已转给别的组或世代推进，则重算后确认。

        :param latest_tree_spec: 执行时刻观察到的最新树规格（映射世代可能已推进）。
        :param target_pages: 原规划使用的释放目标，重算时沿用。
        :param observed_generation: 调用方在执行时刻观察到的最新世代号；
            早于规划快照世代时抛 :class:`ConfirmedGenerationError`。
        :param latest_external_holders: 执行时刻树外持有者（别的组）持有的页。
        """
        if not isinstance(observed_generation, int) or isinstance(
            observed_generation, bool
        ):
            raise InvalidTreeError("observed_generation 必须是整数")
        if observed_generation < self.snapshot_generation:
            raise ConfirmedGenerationError(
                self.snapshot_generation, observed_generation
            )
        if not self._last_plan_ids:
            raise ReclaimError("确认前必须先调用 plan() 产生一个方案")

        original_ids = self._last_plan_ids
        latest = ReclaimPlanner.from_spec(
            latest_tree_spec, external_holders=latest_external_holders
        )
        self._assert_same_structure(latest)

        original_subset = latest._ids_to_subset(original_ids)
        original_killed = latest._killed_mask(original_subset)
        constraint_ok = latest._constraints_hold(original_killed)
        current_freed = (
            latest._freed_pages_for_killed(
                original_killed, latest._page_groups
            )
            if constraint_ok
            else ()
        )
        current_freed_set = set(current_freed)

        prior_subset = self._ids_to_subset(original_ids)
        prior_freed = set(
            self._freed_pages_for_killed(
                self._killed_mask(prior_subset), self._page_groups
            )
        )
        changed_pages = tuple(
            sorted(prior_freed.symmetric_difference(current_freed_set), key=_sort_key)
        )
        stale = (
            observed_generation > self.snapshot_generation
            or bool(changed_pages)
            or not constraint_ok
            or latest.external_pages != self.external_pages
        )

        if not stale:
            confirmed_plan = latest.evaluate(original_ids, target_pages)
            return ConfirmResult(
                outcome=ConfirmOutcome.CONFIRMED,
                plan=confirmed_plan,
                target_pages=target_pages,
                snapshot_generation=self.snapshot_generation,
                observed_generation=observed_generation,
                originally_selected=tuple(original_ids),
            )

        try:
            new_plan = latest.plan(target_pages)
            outcome = ConfirmOutcome.RECALCULATED
            max_freeable = None
        except InfeasibleTargetError as exc:
            new_plan = None
            outcome = ConfirmOutcome.INFEASIBLE_AFTER_RECALCULATION
            max_freeable = exc.max_freeable

        return ConfirmResult(
            outcome=outcome,
            plan=new_plan,
            target_pages=target_pages,
            snapshot_generation=self.snapshot_generation,
            observed_generation=observed_generation,
            originally_selected=tuple(original_ids),
            changed_page_ids=changed_pages,
            max_freeable_after_recalc=max_freeable,
        )

    # ------------------------------------------------------------------ #
    # 枚举与选择内部逻辑
    # ------------------------------------------------------------------ #
    def _prefer(
        self,
        candidate: int,
        loss: float,
        active: int,
        best: int,
        best_loss: float,
        best_active: int,
    ) -> bool:
        if loss < best_loss:
            return True
        if loss > best_loss:
            return False
        # 同损失优先多留活跃叶。
        if active > best_active:
            return True
        if active < best_active:
            return False
        # 仍并列时按节点号字典序：选中节点号序列字典序更小者优先。
        return self._lex_mask_less(candidate, best)

    @staticmethod
    def _lex_mask_less(a: int, b: int) -> bool:
        """两个位掩码对应的“置位下标升序序列”的字典序比较。

        第一个 membership 不同的下标 k 上，包含 k 的一方序列在该位置更小，
        因此置位方字典序更小。
        """
        diff = a ^ b
        if diff == 0:
            return False
        first = diff & -diff
        return bool(a & first)

    def _ids_to_subset(self, ids: Iterable[Hashable]) -> int:
        subset = 0
        for node_id in ids:
            idx = self._selectable_index.get(node_id)
            if idx is None:
                raise InvalidTreeError(
                    f"节点 {node_id!r} 不是可中止节点或不存在"
                )
            subset |= 1 << idx
        return subset

    def _killed_mask(self, subset: int) -> int:
        killed = 0
        for idx in self._iter_set_bits(subset):
            killed |= self._selectable_leaf_masks[idx]
        return killed

    @staticmethod
    def _iter_set_bits(mask: int) -> Iterable[int]:
        while mask:
            low = mask & -mask
            yield low.bit_length() - 1
            mask ^= low

    def _constraints_hold(self, killed: int) -> bool:
        for subtree_mask, max_kill in self._constraints:
            if (killed & subtree_mask).bit_count() > max_kill:
                return False
        return True

    def _check_constraints(self, killed: int) -> None:
        if not self._constraints_hold(killed):
            raise ReclaimError("给定组合违反了至少一个 min_active_leaves 保留约束")

    @staticmethod
    def _freed_pages_for_killed(
        killed: int,
        page_groups: Sequence[tuple[int, tuple[Hashable, ...]]],
    ) -> tuple[Hashable, ...]:
        survivors = ~killed
        freed: list[Hashable] = []
        for holder_mask, pages in page_groups:
            if holder_mask & survivors == 0:  # 全部持有者叶都被终止
                freed.extend(pages)
        return tuple(freed)

    def _build_result(
        self,
        subset: int,
        target_pages: int,
        freed_count: int,
        loss: float,
        *,
        freed_pages: tuple[Hashable, ...] | None = None,
        active_override: int | None = None,
    ) -> PlanResult:
        killed = self._killed_mask(subset)
        if freed_pages is None:
            freed_pages = self._freed_pages_for_killed(killed, self._page_groups)
        selected = tuple(
            self.selectables[idx].node_id for idx in self._iter_set_bits(subset)
        )
        active = (
            self.total_leaves - killed.bit_count()
            if active_override is None
            else active_override
        )
        remaining_by_node = self._remaining_by_node(killed)
        remaining_by_level = self._remaining_by_level(remaining_by_node)
        result = PlanResult(
            selected_node_ids=selected,
            business_loss=loss,
            target_pages=target_pages,
            freed_page_ids=tuple(sorted(freed_pages, key=_sort_key)),
            freed_count=freed_count,
            active_leaf_count=active,
            total_leaves=self.total_leaves,
            remaining_leaves_by_node=remaining_by_node,
            remaining_leaves_by_level=remaining_by_level,
            snapshot_generation=self.snapshot_generation,
        )
        self._last_plan_ids = selected
        return result

    def _remaining_by_node(self, killed: int) -> dict[Hashable, int]:
        result: dict[Hashable, int] = {}
        for node in self.nodes:
            mask = self._subtree_leaf_mask(node)
            result[node.node_id] = node.subtree_leaf_count - (
                killed & mask
            ).bit_count()
        return result

    def _remaining_by_level(
        self, remaining_by_node: Mapping[Hashable, int]
    ) -> dict[int, int]:
        levels: dict[int, int] = {}
        for node in self.nodes:
            levels[node.depth] = levels.get(node.depth, 0) + remaining_by_node[
                node.node_id
            ]
        return dict(sorted(levels.items()))

    def _assert_same_structure(self, other: "ReclaimPlanner") -> None:
        if set(self._leaf_index) != set(other._leaf_index):
            raise InvalidTreeError("确认时的树结构与规划快照不一致（叶子集合变化）")
        if [n.node_id for n in self.nodes] != [n.node_id for n in other.nodes]:
            raise InvalidTreeError("确认时的树结构与规划快照不一致（节点变化）")
        if [n.node_id for n in self.selectables] != [
            n.node_id for n in other.selectables
        ]:
            raise InvalidTreeError("确认时的可中止节点集合与规划快照不一致")
        if self._selectable_costs != other._selectable_costs:
            raise InvalidTreeError("确认时的业务损失与规划快照不一致")


def _sort_key(value: Hashable) -> Any:
    """混合类型页号/节点号也能稳定排序的辅助键。"""
    return (type(value).__name__, value)
