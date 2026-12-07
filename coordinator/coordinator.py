"""更新协调器：分片乱序抵达、一步一版本、冻结坐标与联合可行性。

一步更新的语义
--------------
训练服务把同一步的任务梯度分散到若干参数分片（shard），分片可以乱序
抵达。协调器只在收齐同一步号、同一任务版本的全部分片后才求解一次联合
投影：

* 冻结坐标必须保持零，既不出现在优化变量里，也不接受任何基准分量；
* 在未冻结坐标上，求离基准更新最近的向量（欧氏投影）；
* 每个任务给出线性进展下界 ``w . u >= lower``；
* 逐坐标幅度上限写成 ``-cap <= u_i <= cap`` 两条半空间约束；
* 约束联合不可行时冻结整一步（输出零向量），任何分片都不会先被提交。

所有数值都是精确有理数（:class:`fractions.Fraction`）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from .geometry import (
    InfeasibleConstraints,
    dot,
    project_halfspaces,
    squared_projection_distance,
    to_rational,
)

__all__ = [
    "ProgressConstraint",
    "Shard",
    "StepResult",
    "UpdateCoordinator",
    "solve_step",
]


@dataclass(frozen=True)
class ProgressConstraint:
    """单个任务的线性进展下界：``sum(weight[i] * u[i]) >= lower``。

    weight 只给出本分片覆盖坐标上的分量；同一任务在不同分片上的分量会
    在组装阶段按坐标拼成完整法向量。
    """

    task_id: str
    weight: Sequence
    lower: object
    task_version: int


@dataclass(frozen=True)
class Shard:
    """一步更新中的一个参数分片。

    属性：
        step_id: 步号，同一分片集合必须相同。
        task_version: 任务版本，同一分片集合必须相同。
        indices: 本分片覆盖的全局坐标下标（互不重叠地拼成完整坐标集）。
        base_update: 基准更新在这些坐标上的分量。
        frozen: 对应坐标是否冻结；冻结坐标最终必须保持零。
        coord_caps: 未冻结坐标的逐坐标幅度上限（非负），None 表示无上限。
        constraints: 本分片携带的任务进展约束分量。
    """

    step_id: int
    task_version: int
    indices: Sequence[int]
    base_update: Sequence
    frozen: Sequence[bool]
    coord_caps: Sequence[Optional[object]]
    constraints: Sequence[ProgressConstraint] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """构造期做与全局维度无关的自洽校验（下标范围由协调器补充）。"""
        n = len(self.indices)
        if n == 0:
            raise ValueError("分片至少覆盖一个坐标")
        if len(set(self.indices)) != n:
            raise ValueError("分片内部存在重复坐标")
        if len(self.base_update) != n:
            raise ValueError("base_update 长度必须与 indices 一致")
        if len(self.frozen) != n:
            raise ValueError("frozen 长度必须与 indices 一致")
        if len(self.coord_caps) != n:
            raise ValueError("coord_caps 长度必须与 indices 一致")
        for cap in self.coord_caps:
            if cap is not None and to_rational(cap) < 0:
                raise ValueError("逐坐标幅度上限必须非负")
        for constraint in self.constraints:
            if len(constraint.weight) != n:
                raise ValueError(
                    f"任务 {constraint.task_id} 的权重长度必须与 indices 一致"
                )
            if constraint.task_version != self.task_version:
                raise ValueError(
                    f"任务 {constraint.task_id} 的版本与分片版本不一致"
                )


@dataclass(frozen=True)
class StepResult:
    """一步的最终结果。

    feasible 为 False 时这一步被冻结：step_vector 是全零向量，
    projection_distance_squared 表示全零向量相对未冻结基准的距离平方
    （仅作记录，不代表发生了更新），active_constraints 为空。
    """

    step_id: int
    task_version: int
    feasible: bool
    step_vector: List[Fraction]
    projection_distance_squared: Fraction
    active_constraints: List[str]
    shard_count: int

    @property
    def frozen_step(self) -> bool:
        return not self.feasible


class UpdateCoordinator:
    """收集分片并在集齐后原子地完成一步。"""

    def __init__(self, dimension: int):
        if dimension <= 0:
            raise ValueError("dimension 必须为正整数")
        self.dimension = dimension
        self._step_id: Optional[int] = None
        self._task_version: Optional[int] = None
        self._shards: List[Shard] = []
        self._covered: Dict[int, Shard] = {}

    # ------------------------------------------------------------------ 接收
    def receive(self, shard: Shard) -> None:
        """接收一个分片；立即做一致性校验，但不产生任何部分更新。"""
        self._validate_shard(shard)
        if self._step_id is None:
            self._step_id = shard.step_id
            self._task_version = shard.task_version
        elif shard.step_id != self._step_id:
            raise ValueError(
                f"步号冲突：期望 {self._step_id}，收到 {shard.step_id}"
            )
        elif shard.task_version != self._task_version:
            raise ValueError(
                f"任务版本冲突：期望 {self._task_version}，"
                f"收到 {shard.task_version}"
            )

        for idx in shard.indices:
            if idx in self._covered:
                raise ValueError(f"坐标 {idx} 被多个分片重复覆盖")
            self._covered[idx] = shard
        self._shards.append(shard)

    def _validate_shard(self, shard: Shard) -> None:
        # 长度、非负上限、任务版本等自洽性由 Shard.__post_init__ 保证，
        # 这里只校验与全局维度、接收状态相关的部分。
        for idx in shard.indices:
            if not (0 <= idx < self.dimension):
                raise ValueError("分片坐标超出全局维度范围")

    # ------------------------------------------------------------------ 状态
    @property
    def pending_coordinates(self) -> List[int]:
        """尚未到达的坐标下标。"""
        return [i for i in range(self.dimension) if i not in self._covered]

    def is_complete(self) -> bool:
        """全部分片是否到齐（坐标恰好覆盖 0..dimension-1）。"""
        return len(self._covered) == self.dimension

    # ------------------------------------------------------------------ 求解
    def complete_step(self) -> StepResult:
        """集齐分片后原子求解一步；不可行则冻结整一步。"""
        if not self.is_complete():
            missing = self.pending_coordinates
            raise ValueError(f"分片未集齐，缺少坐标 {missing}")
        assert self._step_id is not None and self._task_version is not None

        (
            frozen_mask,
            base_full,
            cap_full,
            task_rows,
        ) = self._assemble()

        free_indices = [i for i in range(self.dimension) if not frozen_mask[i]]
        free_base = [base_full[i] for i in free_indices]

        weights: List[List[Fraction]] = []
        bounds: List[Fraction] = []
        labels: List[str] = []

        # 逐坐标幅度上限：-cap <= u_i <= cap，写成 a.x >= b 两条半空间。
        for local, global_idx in enumerate(free_indices):
            cap = cap_full[global_idx]
            if cap is None:
                continue
            row_pos = [Fraction(0)] * len(free_indices)
            row_neg = [Fraction(0)] * len(free_indices)
            row_pos[local] = Fraction(1)   # u_i >= -cap
            row_neg[local] = Fraction(-1)  # -u_i >= -cap，即 u_i <= cap
            weights.extend([row_pos, row_neg])
            bounds.extend([-cap, -cap])
            labels.extend([f"cap:+{global_idx}", f"cap:-{global_idx}"])

        # 任务线性进展下界：w . u >= lower，按分片拼完整法向量后投影到自由坐标。
        for task_id, (full_weight, lower) in sorted(task_rows.items()):
            row = [full_weight[i] for i in free_indices]
            weights.append(row)
            bounds.append(lower)
            labels.append(f"task:{task_id}")

        try:
            projected_free = project_halfspaces(free_base, weights, bounds)
        except InfeasibleConstraints:
            zero_vector = [Fraction(0)] * self.dimension
            frozen_distance = sum(
                base_full[i] * base_full[i] for i in free_indices
            )
            return StepResult(
                step_id=self._step_id,
                task_version=self._task_version,
                feasible=False,
                step_vector=zero_vector,
                projection_distance_squared=frozen_distance,
                active_constraints=[],
                shard_count=len(self._shards),
            )

        step_vector = [Fraction(0)] * self.dimension
        for local, global_idx in enumerate(free_indices):
            step_vector[global_idx] = projected_free[local]

        distance_sq = squared_projection_distance(
            free_base, weights, bounds
        )
        active = [
            labels[j]
            for j, (row, bound) in enumerate(zip(weights, bounds))
            if dot(row, projected_free) == bound
        ]
        return StepResult(
            step_id=self._step_id,
            task_version=self._task_version,
            feasible=True,
            step_vector=step_vector,
            projection_distance_squared=distance_sq,
            active_constraints=active,
            shard_count=len(self._shards),
        )

    def _assemble(
        self,
    ) -> Tuple[
        List[bool],
        List[Fraction],
        List[Optional[Fraction]],
        Dict[str, Tuple[List[Fraction], Fraction]],
    ]:
        frozen_mask = [False] * self.dimension
        base_full = [Fraction(0)] * self.dimension
        cap_full: List[Optional[Fraction]] = [None] * self.dimension
        task_weights: Dict[str, List[Fraction]] = {}
        task_lower: Dict[str, Fraction] = {}
        task_version_seen: Dict[str, int] = {}

        for shard in self._shards:
            for local, idx in enumerate(shard.indices):
                frozen_mask[idx] = bool(shard.frozen[local])
                if frozen_mask[idx]:
                    # 冻结坐标：基准分量被丢弃，输出恒为零。
                    base_full[idx] = Fraction(0)
                    cap_full[idx] = None
                else:
                    base_full[idx] = to_rational(shard.base_update[local])
                    raw_cap = shard.coord_caps[local]
                    cap_full[idx] = (
                        None if raw_cap is None else to_rational(raw_cap)
                    )

            for constraint in shard.constraints:
                row = task_weights.setdefault(
                    constraint.task_id, [Fraction(0)] * self.dimension
                )
                for local, idx in enumerate(shard.indices):
                    row[idx] = to_rational(constraint.weight[local])
                lower = to_rational(constraint.lower)
                if constraint.task_id in task_lower:
                    if task_lower[constraint.task_id] != lower:
                        raise ValueError(
                            f"任务 {constraint.task_id} 在不同分片中给出了"
                            "不一致的进展下界"
                        )
                    if (
                        task_version_seen[constraint.task_id]
                        != constraint.task_version
                    ):
                        raise ValueError(
                            f"任务 {constraint.task_id} 存在版本不一致"
                        )
                task_lower[constraint.task_id] = lower
                task_version_seen[constraint.task_id] = constraint.task_version

        tasks = {
            task_id: (task_weights[task_id], task_lower[task_id])
            for task_id in task_weights
        }
        return frozen_mask, base_full, cap_full, tasks


def solve_step(shards: Sequence[Shard], dimension: int) -> StepResult:
    """便捷函数：一次性喂入同一步的全部分片并返回结果。

    分片顺序任意（内部乱序同样适用）；步号/版本不一致会抛 ValueError。
    """
    coordinator = UpdateCoordinator(dimension)
    for shard in shards:
        coordinator.receive(shard)
    return coordinator.complete_step()
