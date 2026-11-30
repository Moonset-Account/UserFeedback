"""离线 MTU 归因求解器。

把每条探测记录归约为单调的 MTU 约束：

* 送达（某条候选路径）：路径上每条边得到一个下界
  ``MTU(edge) >= 进入该段时的有效尺寸``。
* 尺寸拒绝（某条候选路径）：一个析取式——路径上至少一条边满足
  ``MTU(edge) < 有效尺寸``（即给出上界 ``MTU <= 有效尺寸 - 1``）。
* 超时：不产生任何约束。

候选路径之间是「或」关系，但所有分支共享同一份链路参数（同一个全局 MTU
赋值）。求解采用带回溯的场景枚举：每条送达/拒绝记录依次选择一条候选路径，
拒绝记录还要选择由哪一段承担违约。枚举规模随记录数指数增长，因此本库面向
离线的小批量探测记录，并提供可配置的节点上限。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .models import (
    AttributionInput,
    AttributionResult,
    BoundEvidence,
    Contradiction,
    Edge,
    EdgeBounds,
    FaultAttribution,
    InvalidInput,
    Observation,
    Path,
    ProbeRecord,
)

#: 矛盾代码：送达下界与拒绝上界（或 MTU 候选域）直接冲突。
CODE_BOUND_CONFLICT = "bound_conflict"
#: 矛盾代码：一条拒绝记录的某条候选路径上，没有任何边还能承担尺寸违约。
CODE_NO_REJECTION_LITERAL = "no_rejection_literal"

DEFAULT_NODE_CAP = 200_000


class SearchLimitExceeded(RuntimeError):
    """回溯节点数超过上限时抛出，避免在大规模输入上无限枚举。"""


@dataclass
class _State:
    """一次搜索分支上的区间约束状态。"""

    lower: dict[str, int]
    upper: dict[str, int]
    lower_sources: dict[str, list[BoundEvidence]]
    upper_sources: dict[str, list[BoundEvidence]]
    # 每条记录在本分支的选择：record_id -> (path_id, 承担违约的边或 None)
    choices: dict[str, tuple[str, str | None]]
    # 每条拒绝记录在本分支实际可能的故障边集合。
    fault_edges: dict[str, set[str]]

    def clone(self) -> "_State":
        return _State(
            dict(self.lower),
            dict(self.upper),
            {k: list(v) for k, v in self.lower_sources.items()},
            {k: list(v) for k, v in self.upper_sources.items()},
            dict(self.choices),
            {k: set(v) for k, v in self.fault_edges.items()},
        )


@dataclass
class _Search:
    inp: AttributionInput
    node_cap: int
    nodes: int = 0
    leaves: list[_State] = field(default_factory=list)
    conflicts: dict[tuple[object, ...], Contradiction] = field(default_factory=dict)

    # ---- 约束原语 -------------------------------------------------------

    def _add_lower(
        self,
        state: _State,
        edge_id: str,
        bound: int,
        evidence: BoundEvidence,
    ) -> Contradiction | None:
        """加入下界 MTU(edge) >= bound；冲突时返回矛盾记录。"""
        edge = self.inp.edge_map[edge_id]
        if bound > edge.mtu_max:
            return self._domain_conflict(edge, bound, None, evidence)
        if bound > state.upper[edge_id]:
            return self._bound_conflict(edge, bound, state, evidence)
        state.lower_sources[edge_id].append(evidence)
        if bound > state.lower[edge_id]:
            state.lower[edge_id] = bound
        return None

    def _add_upper(
        self,
        state: _State,
        edge_id: str,
        bound: int,
        evidence: BoundEvidence,
    ) -> Contradiction | None:
        """加入上界 MTU(edge) <= bound；冲突时返回矛盾记录。"""
        edge = self.inp.edge_map[edge_id]
        if bound < edge.mtu_min:
            return self._domain_conflict(edge, None, bound, evidence)
        if bound < state.lower[edge_id]:
            return self._bound_conflict(edge, None, state, evidence, bound)
        state.upper_sources[edge_id].append(evidence)
        if bound < state.upper[edge_id]:
            state.upper[edge_id] = bound
        return None

    def _domain_conflict(
        self,
        edge: Edge,
        new_lower: int | None,
        new_upper: int | None,
        evidence: BoundEvidence,
    ) -> Contradiction:
        record = self.inp_record(evidence.record_id)
        if evidence.kind == "delivery":
            assert new_lower is not None
            lower_bound = new_lower
            upper_bound = edge.mtu_max
            message = (
                f"记录 {record.record_id} 要求边 {edge.edge_id} 的 MTU >= "
                f"{evidence.effective_size}，但该边候选域上界仅为 {edge.mtu_max}"
            )
        else:
            assert new_upper is not None
            lower_bound = edge.mtu_min
            upper_bound = new_upper
            message = (
                f"记录 {record.record_id} 要求边 {edge.edge_id} 的 MTU <= "
                f"{evidence.effective_size - 1}，但该边候选域下界为 "
                f"{edge.mtu_min}"
            )
        contradiction = Contradiction(
            code=CODE_BOUND_CONFLICT,
            message=message,
            record_ids=(record.record_id,),
            path_ids=(evidence.path_id,),
            edge_id=edge.edge_id,
            lower_bound=lower_bound,
            upper_bound=upper_bound,
            evidence=(evidence,),
        )
        self._remember(contradiction)
        return contradiction

    def _bound_conflict(
        self,
        edge: Edge,
        new_lower: int | None,
        state: _State,
        evidence: BoundEvidence,
        new_upper: int | None = None,
    ) -> Contradiction:
        """送达下界与已积累的拒绝上界（或反之）冲突。"""
        if evidence.kind == "delivery":
            assert new_lower is not None
            lower_bound = new_lower
            upper_bound = state.upper[edge.edge_id]
            upper_ev = [
                e
                for e in state.upper_sources[edge.edge_id]
                if e.effective_size - 1 == upper_bound
            ]
            sources = upper_ev + [evidence]
            record_ids = tuple(
                dict.fromkeys([e.record_id for e in sources])
            )
            path_ids = tuple(dict.fromkeys([e.path_id for e in sources]))
            message = (
                f"边 {edge.edge_id} 上送达要求 MTU >= {lower_bound}，"
                f"而尺寸拒绝要求 MTU <= {upper_bound}，二者互斥"
            )
        else:
            assert new_upper is not None
            lower_bound = state.lower[edge.edge_id]
            upper_bound = new_upper
            lower_ev = [
                e
                for e in state.lower_sources[edge.edge_id]
                if e.effective_size == lower_bound
            ]
            sources = [evidence] + lower_ev
            record_ids = tuple(
                dict.fromkeys([e.record_id for e in sources])
            )
            path_ids = tuple(dict.fromkeys([e.path_id for e in sources]))
            message = (
                f"边 {edge.edge_id} 上尺寸拒绝要求 MTU <= {upper_bound}，"
                f"而送达要求 MTU >= {lower_bound}，二者互斥"
            )
        contradiction = Contradiction(
            code=CODE_BOUND_CONFLICT,
            message=message,
            record_ids=record_ids,
            path_ids=path_ids,
            edge_id=edge.edge_id,
            lower_bound=lower_bound,
            upper_bound=upper_bound,
            evidence=tuple(sources),
        )
        self._remember(contradiction)
        return contradiction

    def _rejection_literal_conflict(
        self,
        edge: Edge,
        size: int,
        state: _State,
        evidence: BoundEvidence,
    ) -> Contradiction:
        """拒绝字面量 MTU <= size-1 与该边当前可行下界冲突。

        下界可能来自此前的送达约束，也可能只是边的候选域下界；两种来源都在
        证据中注明，使矛盾记录可以脱离求解过程独立复算。
        """
        new_upper = size - 1
        lower_bound = state.lower[edge.edge_id]
        lower_ev = [
            e
            for e in state.lower_sources[edge.edge_id]
            if e.effective_size == lower_bound
        ]
        if lower_ev:
            sources = [evidence] + lower_ev
            message = (
                f"边 {edge.edge_id} 上尺寸拒绝要求 MTU <= {new_upper}，"
                f"而送达要求 MTU >= {lower_bound}，二者互斥"
            )
        else:
            domain_note = BoundEvidence(
                record_id=evidence.record_id,
                path_id=evidence.path_id,
                edge_id=edge.edge_id,
                effective_size=lower_bound,
                kind="domain",
                note=f"边 {edge.edge_id} 的 MTU 候选域下界",
            )
            sources = [evidence, domain_note]
            message = (
                f"边 {edge.edge_id} 上尺寸拒绝要求 MTU <= {new_upper}，"
                f"但该边候选域下界为 {lower_bound}，二者互斥"
            )
        contradiction = Contradiction(
            code=CODE_BOUND_CONFLICT,
            message=message,
            record_ids=tuple(dict.fromkeys(e.record_id for e in sources)),
            path_ids=tuple(dict.fromkeys(e.path_id for e in sources)),
            edge_id=edge.edge_id,
            lower_bound=lower_bound,
            upper_bound=new_upper,
            evidence=tuple(sources),
        )
        self._remember(contradiction)
        return contradiction

    def _no_literal_conflict(
        self,
        record: ProbeRecord,
        path: Path,
        effective_sizes: tuple[int, ...],
        state: _State,
    ) -> Contradiction:
        """拒绝记录在某条候选路径上没有任何边还能承担违约。"""
        evidence = tuple(
            BoundEvidence(
                record_id=record.record_id,
                path_id=path.path_id,
                edge_id=edge_id,
                effective_size=size,
                kind="rejection",
                note=(
                    f"需要 MTU <= {size - 1}，但当前可行下界为 "
                    f"{state.lower[edge_id]}"
                ),
            )
            for edge_id, size in zip(path.edge_ids, effective_sizes)
        )
        message = (
            f"拒绝记录 {record.record_id} 走候选路径 {path.path_id} 时，"
            f"全部 {len(path.edge_ids)} 段的当前 MTU 下界都不低于各自有效尺寸，"
            "没有任何边能承担尺寸违约"
        )
        contradiction = Contradiction(
            code=CODE_NO_REJECTION_LITERAL,
            message=message,
            record_ids=(record.record_id,),
            path_ids=(path.path_id,),
            edge_id="",
            lower_bound=None,
            upper_bound=None,
            evidence=evidence,
        )
        self._remember(contradiction)
        return contradiction

    def _remember(self, contradiction: Contradiction) -> None:
        key = (
            contradiction.code,
            contradiction.edge_id,
            contradiction.lower_bound,
            contradiction.upper_bound,
            tuple(contradiction.record_ids),
            tuple(contradiction.path_ids),
            tuple(
                (e.record_id, e.path_id, e.edge_id, e.effective_size, e.kind)
                for e in contradiction.evidence
            ),
        )
        self.conflicts[key] = contradiction

    def inp_record(self, record_id: str) -> ProbeRecord:
        for record in self.inp.records:
            if record.record_id == record_id:
                return record
        raise InvalidInput(f"内部错误：找不到记录 {record_id}")

    # ---- 搜索 -----------------------------------------------------------

    def run(self) -> AttributionResult:
        state = _State(
            lower={e.edge_id: e.mtu_min for e in self.inp.edges},
            upper={e.edge_id: e.mtu_max for e in self.inp.edges},
            lower_sources={e.edge_id: [] for e in self.inp.edges},
            upper_sources={e.edge_id: [] for e in self.inp.edges},
            choices={},
            fault_edges={},
        )
        self._dive(0, state)

        if not self.leaves:
            return AttributionResult(
                consistent=False,
                edge_bounds=(),
                faults=(),
                contradictions=tuple(self.conflicts.values()),
                feasible_scenarios=0,
                search_nodes=self.nodes,
            )
        return self._aggregate()

    def _dive(self, index: int, state: _State) -> None:
        self.nodes += 1
        if self.nodes > self.node_cap:
            raise SearchLimitExceeded(
                f"回溯节点数超过上限 {self.node_cap}；请增大 node_cap 或缩减输入"
            )
        if index == len(self.inp.records):
            self.leaves.append(state)
            return

        record = self.inp.records[index]
        if record.observation is Observation.TIMEOUT:
            # 超时保留未知：不约束 MTU，也不选择路径。
            self._dive(index + 1, state)
            return

        for path_id in record.candidate_path_ids:
            path = self.inp.path_map[path_id]
            sizes = path.effective_sizes(record.original_size)
            if any(size <= 0 for size in sizes):
                # 有效尺寸非正在模型层已被构造校验拦截，这里做防御性处理。
                raise InvalidInput(
                    f"记录 {record.record_id} 在路径 {path_id} 上出现非正有效尺寸"
                )
            if record.observation is Observation.DELIVERED:
                self._branch_delivery(index, record, path, sizes, state)
            else:
                self._branch_rejection(index, record, path, sizes, state)

    def _branch_delivery(
        self,
        index: int,
        record: ProbeRecord,
        path: Path,
        sizes: tuple[int, ...],
        state: _State,
    ) -> None:
        branched = state.clone()
        branched.choices[record.record_id] = (path.path_id, None)
        for edge_id, size in zip(path.edge_ids, sizes):
            evidence = BoundEvidence(
                record_id=record.record_id,
                path_id=path.path_id,
                edge_id=edge_id,
                effective_size=size,
                kind="delivery",
            )
            contradiction = self._add_lower(branched, edge_id, size, evidence)
            if contradiction is not None:
                return
        self._dive(index + 1, branched)

    def _branch_rejection(
        self,
        index: int,
        record: ProbeRecord,
        path: Path,
        sizes: tuple[int, ...],
        state: _State,
    ) -> None:
        # 拒绝 = 析取式：路径上至少一条边满足 MTU < 有效尺寸。
        # 字面量存活条件：size - 1 >= 当前可行下界（上界 size-1 与下界相容，
        # 且必然不低于候选域下界）。死亡字面量逐条记录数值矛盾。
        viable: list[tuple[str, int]] = []
        for edge_id, size in zip(path.edge_ids, sizes):
            evidence = BoundEvidence(
                record_id=record.record_id,
                path_id=path.path_id,
                edge_id=edge_id,
                effective_size=size,
                kind="rejection",
            )
            if size - 1 >= state.lower[edge_id]:
                viable.append((edge_id, size))
            else:
                self._rejection_literal_conflict(
                    self.inp.edge_map[edge_id], size, state, evidence
                )

        if not viable:
            # 析取式全部字面量死亡：附一条覆盖整条候选路径的摘要记录。
            self._no_literal_conflict(record, path, sizes, state)
            return

        for edge_id, size in viable:
            branched = state.clone()
            evidence = BoundEvidence(
                record_id=record.record_id,
                path_id=path.path_id,
                edge_id=edge_id,
                effective_size=size,
                kind="rejection",
            )
            contradiction = self._add_upper(
                branched, edge_id, size - 1, evidence
            )
            if contradiction is not None:
                continue
            branched.choices[record.record_id] = (path.path_id, edge_id)
            branched.fault_edges.setdefault(record.record_id, set()).add(edge_id)
            self._dive(index + 1, branched)

    # ---- 结果聚合 -------------------------------------------------------

    def _aggregate(self) -> AttributionResult:
        edge_bounds: list[EdgeBounds] = []
        for edge in self.inp.edges:
            mins = [leaf.lower[edge.edge_id] for leaf in self.leaves]
            maxs = [leaf.upper[edge.edge_id] for leaf in self.leaves]
            lo, hi = min(mins), max(maxs)
            lower_sources = _merge_evidence(
                leaf.lower_sources[edge.edge_id] for leaf in self.leaves
            )
            upper_sources = _merge_evidence(
                leaf.upper_sources[edge.edge_id] for leaf in self.leaves
            )
            edge_bounds.append(
                EdgeBounds(
                    edge_id=edge.edge_id,
                    mtu_min=lo,
                    mtu_max=hi,
                    constrained=(
                        lo != edge.mtu_min or hi != edge.mtu_max
                    ),
                    lower_sources=tuple(lower_sources),
                    upper_sources=tuple(upper_sources),
                )
            )

        faults: list[FaultAttribution] = []
        for record in self.inp.records:
            if record.observation is not Observation.REJECTED:
                continue
            possible: set[str] = set()
            for leaf in self.leaves:
                possible |= leaf.fault_edges.get(record.record_id, set())
            ordered = tuple(
                edge_id
                for edge_id in self._topological_edge_order()
                if edge_id in possible
            )
            faults.append(
                FaultAttribution(
                    record_id=record.record_id,
                    candidate_path_ids=record.candidate_path_ids,
                    possible_fault_edges=ordered,
                    unique_edge_id=ordered[0] if len(ordered) == 1 else None,
                )
            )

        return AttributionResult(
            consistent=True,
            edge_bounds=tuple(edge_bounds),
            faults=tuple(faults),
            contradictions=(),
            feasible_scenarios=len(self.leaves),
            search_nodes=self.nodes,
        )

    def _topological_edge_order(self) -> list[str]:
        seen: dict[str, None] = {}
        for path in self.inp.paths:
            for edge_id in path.edge_ids:
                seen.setdefault(edge_id, None)
        for edge in self.inp.edges:
            seen.setdefault(edge.edge_id, None)
        return list(seen.keys())


def _merge_evidence(
    groups: Iterable[list[BoundEvidence]],
) -> list[BoundEvidence]:
    merged: dict[tuple[object, ...], BoundEvidence] = {}
    for group in groups:
        for evidence in group:
            key = (
                evidence.record_id,
                evidence.path_id,
                evidence.edge_id,
                evidence.effective_size,
                evidence.kind,
            )
            merged.setdefault(key, evidence)
    return list(merged.values())


def analyze(
    inp: AttributionInput,
    node_cap: int = DEFAULT_NODE_CAP,
) -> AttributionResult:
    """对一组探测记录做离线 MTU 归因。

    参数
    ----
    inp:
        边、已登记路径与探测记录组成的输入。
    node_cap:
        回溯搜索的节点上限，超过后抛出 :class:`SearchLimitExceeded`。

    返回
    ----
    AttributionResult
        可行时包含各边仍可能的 MTU 上下界与拒绝记录的故障归因；
        冲突时包含一组可复算的矛盾记录。
    """
    if not isinstance(inp, AttributionInput):
        raise InvalidInput("analyze 需要 AttributionInput 实例")
    if isinstance(node_cap, bool) or not isinstance(node_cap, int):
        raise InvalidInput("node_cap 必须是 int")
    if node_cap <= 0:
        raise InvalidInput("node_cap 必须为正整数")
    search = _Search(inp=inp, node_cap=node_cap)
    return search.run()


def effective_wire_sizes(path: Path, original_size: int) -> tuple[int, ...]:
    """公开辅助：复算一条路径上逐段的线上有效尺寸。"""
    if isinstance(original_size, bool) or not isinstance(original_size, int):
        raise InvalidInput("original_size 必须是 int")
    if original_size <= 0:
        raise InvalidInput("original_size 必须为正整数")
    return path.effective_sizes(original_size)
