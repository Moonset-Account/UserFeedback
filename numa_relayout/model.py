"""领域模型与输入校验。

线程编号采用稳定的合成约定：核 ``c`` 的两个兄弟线程为
``2*c`` 与 ``2*c+1``。整核绑定的容器其 cpuset 必须恰好是这一对。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import FrozenSet, Mapping, Optional, Sequence

#: 单次搬迁中容器处于暂停（不可运行）状态的检查点步数：
#: PAUSE 之后一步、SWITCH 之后一步，RESUME 即恢复运行。
PAUSE_STEPS_PER_MOVE = 2


class StepKind(str, Enum):
    """逐步 CPU 集合变更的种类。"""

    #: 容器在旧核上进入暂停态（仍持有旧核，但已不可运行）。
    PAUSE = "pause"
    #: 原子地把目的核线程加入 cpuset 并释放旧核线程（先取得后释放）。
    SWITCH = "switch"
    #: 容器在新核上恢复运行。
    RESUME = "resume"


class UnplaceableReason(str, Enum):
    """容器无法安置的原因分类。"""

    #: 所在核被隔离，且节点上没有合规的完整目的核。
    NO_COMPLIANT_CORE = "no_compliant_core"
    #: 容量（线程数）看似够，但可用合规线程凑不成完整兄弟核对。
    NO_FULL_SIBLING_PAIR = "no_full_sibling_pair"
    #: 容器声明的暂停预算不足以完成一次搬迁（搬迁固定需要 2 个暂停步）。
    PAUSE_BUDGET_EXCEEDED = "pause_budget_exceeded"
    #: 抢占链成环：唯一可用的目的核被另一个等待搬迁的容器环式占用。
    PREEMPTION_CYCLE = "preemption_cycle"


@dataclass(frozen=True)
class Core:
    """一个物理核：两个兄弟硬件线程 + 可选预留归属。"""

    core_id: int
    thread_a: int
    thread_b: int
    #: 预留归属单元标识；``None`` 表示公共池核。
    reservation: Optional[str] = None

    def __post_init__(self) -> None:
        if self.thread_a == self.thread_b:
            raise ValueError(
                f"核 {self.core_id} 的两个硬件线程不能相同: {self.thread_a}"
            )
        if not self.is_sibling_pair:
            raise ValueError(
                f"核 {self.core_id} 的线程 {self.thread_a},{self.thread_b} "
                "不是完整兄弟线程对 (2c, 2c+1)"
            )

    @property
    def threads(self) -> FrozenSet[int]:
        return frozenset((self.thread_a, self.thread_b))

    @property
    def is_sibling_pair(self) -> bool:
        """合成约定下合法的兄弟线程对：相邻奇偶对 (2c, 2c+1)。"""
        lo, hi = sorted((self.thread_a, self.thread_b))
        return hi == lo + 1 and lo % 2 == 0


@dataclass(frozen=True)
class Container:
    """一个低延迟容器的绑定声明。"""

    container_id: str
    #: 所属单元，决定允许使用哪些预留核。
    unit: str
    #: 当前整核绑定所在的物理核 id。
    bound_core: int
    #: 一次搬迁中允许暂停的最大步数。
    max_pause_steps: int

    def __post_init__(self) -> None:
        if self.max_pause_steps < 0:
            raise ValueError(
                f"container {self.container_id!r}: max_pause_steps 不能为负"
            )


@dataclass(frozen=True)
class Step:
    """单步 CPU 集合变更记录。"""

    step_index: int
    kind: StepKind
    container_id: str
    #: 该步骤生效后容器的完整 cpuset（暂停态也保留具体核）。
    cpuset: FrozenSet[int]
    #: SWITCH 时取得的目的核；其余步骤为 ``None``。
    acquired_core: Optional[int] = None
    #: SWITCH 时释放的旧核；其余步骤为 ``None``。
    released_core: Optional[int] = None


@dataclass(frozen=True)
class Unplaceable:
    """无法安置容器的结构化结论。"""

    container_id: str
    reason: UnplaceableReason
    detail: str


@dataclass(frozen=True)
class NodeConfig:
    """一次重新布局的完整节点输入。"""

    cores: Sequence[Core]
    containers: Sequence[Container]
    #: 要转为隔离核的物理核 id 集合。
    isolated_cores: FrozenSet[int] = field(default_factory=frozenset)

    def core(self, core_id: int) -> Core:
        return self._cores_by_id[core_id]

    def has_core(self, core_id: int) -> bool:
        return core_id in self._cores_by_id

    def container(self, container_id: str) -> Container:
        return self._containers_by_id[container_id]

    def __post_init__(self) -> None:
        if not self.cores:
            raise ValueError("节点至少需要一个物理核")
        ids = [c.core_id for c in self.cores]
        if len(set(ids)) != len(ids):
            raise ValueError("物理核 id 必须唯一")
        seen_threads: set[int] = set()
        for core in self.cores:
            if core.threads & seen_threads:
                raise ValueError(f"线程在核 {core.core_id} 上重复出现")
            seen_threads.update(core.threads)

        by_id: dict[int, Core] = {c.core_id: c for c in self.cores}
        iso = frozenset(self.isolated_cores)
        unknown = iso - frozenset(by_id)
        if unknown:
            raise ValueError(f"隔离核 id 不存在: {sorted(unknown)}")
        object.__setattr__(self, "isolated_cores", iso)

        cids = [c.container_id for c in self.containers]
        if len(set(cids)) != len(cids):
            raise ValueError("容器 id 必须唯一")
        bindings: dict[int, str] = {}
        for cont in self.containers:
            if cont.bound_core not in by_id:
                raise ValueError(
                    f"容器 {cont.container_id!r} 绑定的核 {cont.bound_core} 不存在"
                )
            if cont.bound_core in iso:
                # 隔离核上允许存在待搬迁绑定，这正是重新布局的输入场景。
                pass
            owner = bindings.get(cont.bound_core)
            if owner is not None:
                raise ValueError(
                    f"核 {cont.bound_core} 同时被容器 {owner!r} 与 "
                    f"{cont.container_id!r} 绑定，输入绑定不得共核"
                )
            bindings[cont.bound_core] = cont.container_id
            core = by_id[cont.bound_core]
            if core.reservation is not None and core.reservation != cont.unit:
                raise ValueError(
                    f"容器 {cont.container_id!r}（单元 {cont.unit}）初始绑定在"
                    f"他单元预留核 {cont.bound_core}（归属 {core.reservation}）"
                )
        object.__setattr__(self, "_cores_by_id", by_id)
        object.__setattr__(
            self,
            "_containers_by_id",
            {c.container_id: c for c in self.containers},
        )

    @property
    def cores_by_id(self) -> Mapping[int, Core]:
        return self._cores_by_id

    @property
    def containers_by_id(self) -> Mapping[str, Container]:
        return self._containers_by_id
