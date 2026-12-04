"""发布计划器的数据模型与输入校验。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping


class InvalidProblemError(ValueError):
    """问题结构本身不合法（缺矩阵条目、未知副本、重复名称等）。"""


class NoSafePlanError(RuntimeError):
    """问题结构合法，但不存在满足全部约束的安全发布计划。"""


@dataclass(frozen=True)
class CompatibilityMatrix:
    """有方向的版本通信矩阵。

    ``can_talk(a, b)`` 表示运行版本 ``a`` 的副本 *能否向* 运行版本
    ``b`` 的副本发起通信。矩阵是有方向的：``can_talk(a, b)`` 为真
    不代表反向也为真。两个副本要互相可通，两个方向都必须为真。
    """

    can_talk: Mapping[tuple[str, str], bool]
    versions: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.can_talk, Mapping):
            raise InvalidProblemError("通信矩阵必须是 (版本a, 版本b) -> bool 的映射")
        versions: set[str] = set()
        for pair, value in self.can_talk.items():
            if (
                not isinstance(pair, tuple)
                or len(pair) != 2
                or not all(isinstance(v, str) and v for v in pair)
            ):
                raise InvalidProblemError(f"矩阵键必须是两个非空版本名组成的元组，得到 {pair!r}")
            if not isinstance(value, bool):
                raise InvalidProblemError(f"矩阵值必须是布尔值，键 {pair!r} 得到 {value!r}")
            versions.update(pair)
        # frozen dataclass 上用 object.__setattr__ 初始化派生字段
        object.__setattr__(self, "versions", tuple(sorted(versions)))
        for a in self.versions:
            for b in self.versions:
                if (a, b) not in self.can_talk:
                    raise InvalidProblemError(f"通信矩阵缺少版本对 ({a!r}, {b!r})")

    def allows(self, source_version: str, target_version: str) -> bool:
        """版本 source_version 的副本能否向 target_version 的副本发起通信。"""
        try:
            return bool(self.can_talk[(source_version, target_version)])
        except KeyError as exc:  # pragma: no cover - 构造期已保证完整
            raise InvalidProblemError(
                f"通信矩阵缺少版本对 ({source_version!r}, {target_version!r})"
            ) from exc


@dataclass(frozen=True)
class ReadWriteRequirement:
    """客户端完成一次读写所需的可互通副本组条件。

    * ``min_group_size``：可互通副本组至少包含多少个在线副本；
    * ``required_replicas``：如果非空，每个合格的组都必须包含这些副本
      （例如承担主数据或仲裁角色的副本），它们离线时读写条件必然不满足。
    """

    min_group_size: int = 1
    required_replicas: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.min_group_size, int) or isinstance(self.min_group_size, bool):
            raise InvalidProblemError("min_group_size 必须是整数")
        if self.min_group_size < 1:
            raise InvalidProblemError("min_group_size 必须 >= 1")
        if not isinstance(self.required_replicas, (frozenset, set, tuple, list)):
            raise InvalidProblemError("required_replicas 必须是副本下标的集合")
        cleaned = frozenset(self.required_replicas)
        if any(not isinstance(r, int) or isinstance(r, bool) or r < 0 for r in cleaned):
            raise InvalidProblemError("required_replicas 只能包含非负整数副本下标")
        object.__setattr__(self, "required_replicas", cleaned)


@dataclass(frozen=True)
class ReplicaSpec:
    """单个副本的声明信息。

    ``upgrade_edges`` 是有方向的版本切换边（(源版本, 目标版本)）。
    升级与回退都必须沿声明过的边走；计划器不会自行假定回退边存在，
    需要回退时由输入显式给出（例如同时给出 ``("new", "old")``）。
    """

    name: str
    initial_version: str
    upgrade_edges: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise InvalidProblemError("副本名必须是非空字符串")
        if not isinstance(self.initial_version, str) or not self.initial_version:
            raise InvalidProblemError(f"副本 {self.name!r} 的初始版本必须是非空字符串")
        edges: list[tuple[str, str]] = []
        for edge in self.upgrade_edges:
            if (
                not isinstance(edge, tuple)
                or len(edge) != 2
                or not all(isinstance(v, str) and v for v in edge)
            ):
                raise InvalidProblemError(
                    f"副本 {self.name!r} 的切换边必须是两个版本名组成的元组，得到 {edge!r}"
                )
            edges.append(edge)
        # 去重同时保留声明顺序，保证输出确定性
        deduped = tuple(dict.fromkeys(edges))
        object.__setattr__(self, "upgrade_edges", deduped)
        known = {self.initial_version, *(v for edge in deduped for v in edge)}
        object.__setattr__(self, "_known_versions", frozenset(known))


@dataclass(frozen=True)
class RollbackStep:
    """回退路径上的一次切换。"""

    replica: int
    replica_name: str
    from_version: str
    to_version: str
    offline_replicas: tuple[int, ...]
    available_groups: tuple[tuple[int, ...], ...]

    def to_dict(self) -> dict:
        return {
            "replica": self.replica,
            "replica_name": self.replica_name,
            "from_version": self.from_version,
            "to_version": self.to_version,
            "offline_replicas": list(self.offline_replicas),
            "available_groups": [list(g) for g in self.available_groups],
        }


@dataclass(frozen=True)
class PlanStep:
    """发布计划上的一个稳定步骤。

    第 0 步是初始状态（``switch`` 为 None）；之后每一步对应一次
    “离线 → 沿有向边换版本 → 上线”的原子切换。
    """

    index: int
    versions: tuple[str, ...]
    switch: tuple[int, str, str] | None
    offline_replicas: tuple[int, ...]
    available_groups: tuple[tuple[int, ...], ...]
    rollback: tuple[RollbackStep, ...]
    rollback_distance: int

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "versions": list(self.versions),
            "switch": None
            if self.switch is None
            else {
                "replica": self.switch[0],
                "from_version": self.switch[1],
                "to_version": self.switch[2],
            },
            "offline_replicas": list(self.offline_replicas),
            "available_groups": [list(g) for g in self.available_groups],
            "rollback_distance": self.rollback_distance,
            "rollback": [step.to_dict() for step in self.rollback],
        }


@dataclass(frozen=True)
class PlanResult:
    """完整的最短安全发布计划。"""

    plan: tuple[PlanStep, ...]
    target_versions: tuple[str, ...]
    emergency_versions: tuple[str, ...]
    max_rollback_steps: int

    @property
    def length(self) -> int:
        """切换次数（初始状态不计）。"""
        return len(self.plan) - 1

    def to_dict(self) -> dict:
        return {
            "length": self.length,
            "max_rollback_steps": self.max_rollback_steps,
            "target_versions": list(self.target_versions),
            "emergency_versions": list(self.emergency_versions),
            "steps": [step.to_dict() for step in self.plan],
        }


@dataclass(frozen=True)
class ReleaseProblem:
    """一次发布规划问题的完整输入。"""

    replicas: tuple[ReplicaSpec, ...]
    matrix: CompatibilityMatrix
    requirement: ReadWriteRequirement
    target_versions: tuple[str, ...]
    emergency_versions: tuple[str, ...]
    max_rollback_steps: int

    def __post_init__(self) -> None:
        if not isinstance(self.replicas, tuple) or len(self.replicas) == 0:
            raise InvalidProblemError("replicas 必须是非空元组")
        names = [r.name for r in self.replicas]
        if len(set(names)) != len(names):
            raise InvalidProblemError("副本名必须唯一")
        n = len(self.replicas)
        if self.requirement.min_group_size > n:
            raise InvalidProblemError(
                f"min_group_size={self.requirement.min_group_size} 超过副本总数 {n}"
            )
        if bad := sorted(r for r in self.requirement.required_replicas if r >= n):
            raise InvalidProblemError(f"required_replicas 引用了不存在的副本下标 {bad}")
        if not isinstance(self.max_rollback_steps, int) or isinstance(
            self.max_rollback_steps, bool
        ):
            raise InvalidProblemError("max_rollback_steps 必须是整数")
        if self.max_rollback_steps < 0:
            raise InvalidProblemError("max_rollback_steps 必须 >= 0")

        matrix_versions = set(self.matrix.versions)
        for i, spec in enumerate(self.replicas):
            unknown = sorted(spec._known_versions - matrix_versions)  # type: ignore[attr-defined]
            if unknown:
                raise InvalidProblemError(
                    f"副本 {spec.name!r} 使用了通信矩阵中不存在的版本 {unknown}"
                )
        for label, combo in (
            ("target_versions", self.target_versions),
            ("emergency_versions", self.emergency_versions),
        ):
            if not isinstance(combo, tuple) or len(combo) != n:
                raise InvalidProblemError(f"{label} 必须是长度为 {n} 的版本元组")
            for i, version in enumerate(combo):
                if version not in matrix_versions:
                    raise InvalidProblemError(
                        f"{label}[{i}]={version!r} 不在通信矩阵的版本集合中"
                    )
        if any(t not in self.replicas[i]._known_versions  # type: ignore[attr-defined]
               for i, t in enumerate(self.target_versions)):
            raise InvalidProblemError("target_versions 包含对应副本从未声明过的版本")
        if any(e not in self.replicas[i]._known_versions  # type: ignore[attr-defined]
               for i, e in enumerate(self.emergency_versions)):
            raise InvalidProblemError("emergency_versions 包含对应副本从未声明过的版本")

    @property
    def replica_count(self) -> int:
        return len(self.replicas)
