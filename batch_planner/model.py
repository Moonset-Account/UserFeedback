"""核心数据模型：计算图节点、动作、规划结果与回放记录。

状态语义（每个节点在任一时刻处于以下四种状态之一）：

* ``ABSENT`` (0)：既不在内存，也不在临时盘；
* ``MEMORY`` (1)：结果驻留内存；
* ``DISK`` (2)：结果只在临时盘上有一份；
* ``BOTH`` (3)：内存与临时盘各有一份。

四类动作与代价约定：

* compute：所有父节点必须驻留内存；执行瞬间驻留量 =
  当前驻留量 + 本节点大小（父结果与新结果同时在内存）；代价 = exec_cost。
* spill（落盘）：节点必须驻留内存；驻留量减少 node.size；代价 = write_cost。
* read（读回）：节点必须在盘上且当前不在内存；驻留量增加 node.size；
  代价 = read_cost。同一份落盘结果可被多次读取。
* release（释放内存）：节点必须驻留内存；驻留量减少 node.size；代价为 0。
  若盘上没有副本，节点回到 ABSENT，之后需要重新计算。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from numbers import Real

# 节点状态
ABSENT = 0
MEMORY = 1
DISK = 2
BOTH = 3

# 动作类型
COMPUTE = "compute"
SPILL = "spill"
READ = "read"
RELEASE = "release"

_STATUS_NAME = {ABSENT: "absent", MEMORY: "memory", DISK: "disk", BOTH: "both"}


def status_name(status: int) -> str:
    """返回状态的可读名称。"""
    return _STATUS_NAME[status]


def _check_non_negative_number(value, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{field_name} 必须是实数，收到 {type(value).__name__}")
    value = float(value)
    if value < 0:
        raise ValueError(f"{field_name} 不能为负，收到 {value}")
    return value


def _check_positive_number(value, field_name: str) -> float:
    value = _check_non_negative_number(value, field_name)
    if value <= 0:
        raise ValueError(f"{field_name} 必须为正，收到 {value}")
    return value


@dataclass(frozen=True)
class Node:
    """一个纯计算节点。

    size/exec_cost/write_cost/read_cost 均为非负实数，其中 size 必须为正。
    parents 为该节点直接依赖的父节点名称元组（顺序无关）。
    """

    name: str
    size: float
    exec_cost: float
    write_cost: float
    read_cost: float
    parents: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("节点名称必须是非空字符串")
        object.__setattr__(self, "size", _check_positive_number(self.size, "size"))
        object.__setattr__(
            self, "exec_cost", _check_non_negative_number(self.exec_cost, "exec_cost")
        )
        object.__setattr__(
            self, "write_cost",
            _check_non_negative_number(self.write_cost, "write_cost"),
        )
        object.__setattr__(
            self, "read_cost",
            _check_non_negative_number(self.read_cost, "read_cost"),
        )
        parents = tuple(self.parents)
        for parent in parents:
            if not isinstance(parent, str) or not parent:
                raise ValueError("父节点名称必须是非空字符串")
        if len(set(parents)) != len(parents):
            raise ValueError(f"节点 {self.name} 的父节点存在重复: {parents}")
        object.__setattr__(self, "parents", parents)


class GraphValidationError(ValueError):
    """计算图结构非法（重名、未知父节点、存在环等）。"""


class Graph:
    """公共表达式 DAG。节点按名称索引，边由每个节点的 parents 给出。"""

    def __init__(self, nodes):
        nodes = list(nodes)
        self._nodes: dict[str, Node] = {}
        for node in nodes:
            if not isinstance(node, Node):
                raise TypeError("nodes 中的元素必须是 Node 实例")
            if node.name in self._nodes:
                raise GraphValidationError(f"节点名称重复: {node.name}")
            self._nodes[node.name] = node

        for node in self._nodes.values():
            unknown = [p for p in node.parents if p not in self._nodes]
            if unknown:
                raise GraphValidationError(
                    f"节点 {node.name} 引用了不存在的父节点: {unknown}"
                )
        self._acyclic_check()
        self._order = self._topological_order()

    def _acyclic_check(self) -> None:
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {name: WHITE for name in self._nodes}

        def visit(name: str) -> None:
            color[name] = GRAY
            for parent in self._nodes[name].parents:
                if color[parent] == GRAY:
                    raise GraphValidationError(f"图中存在环，涉及节点: {name} -> {parent}")
                if color[parent] == WHITE:
                    visit(parent)
            color[name] = BLACK

        for name in self._nodes:
            if color[name] == WHITE:
                visit(name)

    def _topological_order(self) -> list[str]:
        # 图已通过无环检查；基于 DFS 后序得到拓扑序。
        order: list[str] = []
        visited: set[str] = set()

        def visit(name: str) -> None:
            if name in visited:
                return
            visited.add(name)
            for parent in self._nodes[name].parents:
                visit(parent)
            order.append(name)

        for name in self._nodes:
            visit(name)
        return order

    @property
    def nodes(self) -> dict[str, Node]:
        return dict(self._nodes)

    @property
    def node_names(self) -> list[str]:
        return list(self._order)

    @property
    def topological_order(self) -> list[str]:
        return list(self._order)

    def __len__(self) -> int:
        return len(self._nodes)

    def __contains__(self, name: object) -> bool:
        return name in self._nodes

    def __getitem__(self, name: str) -> Node:
        return self._nodes[name]

    def ancestors_of(self, outputs) -> frozenset[str]:
        """返回 outputs 及其全部祖先节点构成的闭包。"""
        relevant: set[str] = set()
        stack = list(outputs)
        while stack:
            name = stack.pop()
            if name in relevant:
                continue
            relevant.add(name)
            stack.extend(self._nodes[name].parents)
        return frozenset(relevant)


@dataclass(frozen=True)
class Action:
    """规划产生的一个原子动作。"""

    kind: str
    node: str

    def __str__(self) -> str:  # pragma: no cover - 仅用于调试展示
        return f"{self.kind}({self.node})"


@dataclass(frozen=True)
class StepRecord:
    """回放中的一步核验记录。"""

    index: int
    action: Action
    resident_before: tuple[str, ...]
    resident_after: tuple[str, ...]
    peak_resident: float
    memory_limit: float
    step_cost: float
    cumulative_cost: float

    @property
    def within_limit(self) -> bool:
        return self.peak_resident <= self.memory_limit + 1e-9


@dataclass(frozen=True)
class PlanResult:
    """规划结果。

    feasible 为 False 时 reason 给出结构性不可执行的诊断；
    为 True 时 actions 与 total_cost 给出最优动作序列（等价最优解任取一条），
    replay 为空列表仅当 outputs 为空（空目标无需任何动作）。
    """

    feasible: bool
    actions: tuple[Action, ...] = ()
    total_cost: float = 0.0
    memory_limit: float = 0.0
    goal: str = "resident"
    outputs: tuple[str, ...] = ()
    replay: tuple[StepRecord, ...] = ()
    reason: str | None = None
    blocker: str | None = None

    @property
    def peak_resident(self) -> float:
        """整个序列中的峰值驻留量（无回放记录时为 0）。"""
        return max((record.peak_resident for record in self.replay), default=0.0)
