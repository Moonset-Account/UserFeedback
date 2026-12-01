"""事件驱动的四值数字总线仿真内核。

时间模型
========
- 物理时间为非负整数；同一物理时刻的全部驱动先一起更新，
  之后进入微步（delta）循环求组合传播，微步内时间不前进。
- 物理事件用最小堆按 ``(时刻, 序号)`` 排序，序号保证稳定的
  FIFO 次序，仿真结果与构件插入顺序无关、可复现。

零时延振荡
==========
每个微步开始保存全局节点状态快照；若同一物理时间内出现完全
重复的快照，说明零时延组合网络进入真正的振荡。此时沿零时延
反向依赖找出参与分量，把相关节点强制为 :data:`Value.X`，记录
:class:`OscillationReport`，然后继续其余独立网络的仿真。

保存 / 恢复
===========
:meth:`Simulator.to_json` / :meth:`Simulator.save` 导出完整内核
状态（含待撤销传播事件、微步序号、振荡历史与强制未知集合），
:meth:`Simulator.restore` / :meth:`Simulator.load` 原样恢复。
"""

from __future__ import annotations

import heapq
import json
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .components import Gate, OscillationReport, Source, Wire
from .values import DelayMode, Value, resolve

# 安全护栏：正常振荡会在远小于该值时被快照重复检测捕获。
MAX_MICROSTEPS = 10000


class SimulatorError(RuntimeError):
    """仿真内核错误（非法操作、微步溢出等）。"""


@dataclass
class _Event:
    """物理事件（激励边或连线延迟输出边）。"""

    time: int
    seq: int
    kind: str  # "source" | "wire"
    ref: str  # 构件名
    node: str  # 被驱动节点
    value: Value
    rejection: int = 0  # 惯性连线的抑制极限 r，其余为 0
    cancelled: bool = False

    def key(self) -> tuple:
        return (self.time, self.seq)


class Simulator:
    """四值事件驱动仿真器。"""

    def __init__(self) -> None:
        self._nodes: Set[str] = set()
        self._node_initial: Dict[str, Value] = {}
        self._sources: Dict[str, Source] = {}
        self._gates: Dict[str, Gate] = {}
        self._wires: Dict[str, Wire] = {}

        self._initialized = False
        self._time = 0
        self._microstep = 0
        self._phase = "microstep"  # 初始需要 settle 组合网络
        self._seq = 0

        self._values: Dict[str, Value] = {}
        self._source_values: Dict[str, Value] = {}
        self._gate_values: Dict[str, Value] = {}
        self._wire_values: Dict[str, Value] = {}
        self._node_drivers: Dict[str, List[Tuple[str, str]]] = {}
        self._readers: Dict[str, List[Tuple[str, str]]] = {}

        self._heap: List[_Event] = []
        self._wire_pending: Dict[str, List[_Event]] = {}
        self._changed: Set[str] = set()

        self._forced_x: Set[str] = set()
        self._permanent_forced: Set[str] = set()
        self._history_index: Dict[tuple, int] = {}
        self._history: List[Tuple[int, tuple]] = []
        self._reports: List[OscillationReport] = []

        self._waveform: List[dict] = []

    # ------------------------------------------------------------------ #
    # 建模
    # ------------------------------------------------------------------ #
    def add_node(self, name: str, initial: Value | str = Value.Z) -> str:
        """声明一个节点（总线）。未声明而被构件引用的节点会自动创建。"""
        self._require_mutable()
        if not isinstance(name, str) or not name:
            raise ValueError("节点名必须是非空字符串")
        initial = Value.coerce(initial)
        if name in self._nodes:
            raise ValueError(f"节点 {name!r} 已存在")
        self._nodes.add(name)
        self._node_initial[name] = initial
        return name

    def add_source(
        self,
        name: str,
        node: str,
        waveform: Sequence[Tuple[int, Value | str]],
        initial: Value | str = Value.Z,
    ) -> Source:
        """添加外部激励驱动。"""
        self._require_mutable()
        if name in self._sources or name in self._gates or name in self._wires:
            raise ValueError(f"构件名 {name!r} 已被占用")
        source = Source(name=name, node=node, waveform=tuple(waveform), initial=initial)
        self._sources[name] = source
        self._nodes.add(node)
        self._node_initial.setdefault(node, Value.Z)
        return source

    def add_gate(
        self,
        name: str,
        kind: str,
        inputs: Sequence[str],
        output: str,
        initial: Value | str = Value.Z,
    ) -> Gate:
        """添加组合逻辑门（零时延，微步内传播）。"""
        self._require_mutable()
        if name in self._sources or name in self._gates or name in self._wires:
            raise ValueError(f"构件名 {name!r} 已被占用")
        gate = Gate(
            name=name,
            kind=kind,
            inputs=tuple(inputs),
            output=output,
            initial=initial,
        )
        self._gates[name] = gate
        for node in gate.inputs:
            self._nodes.add(node)
            self._node_initial.setdefault(node, Value.Z)
        self._nodes.add(output)
        self._node_initial.setdefault(output, Value.Z)
        return gate

    def add_wire(
        self,
        name: str,
        source: str,
        target: str,
        delay: int,
        mode: DelayMode | str = DelayMode.INERTIAL,
        rejection: Optional[int] = None,
        initial: Value | str = Value.Z,
    ) -> Wire:
        """添加带延迟模式的连线。

        ``delay == 0`` 的连线是零时延连接，在微步内传播并参与
        振荡检测；``delay > 0`` 时按传输 / 惯性模式安排物理事件。
        """
        self._require_mutable()
        if name in self._sources or name in self._gates or name in self._wires:
            raise ValueError(f"构件名 {name!r} 已被占用")
        wire = Wire(
            name=name,
            source=source,
            target=target,
            delay=delay,
            mode=mode,
            rejection=rejection,
            initial=initial,
        )
        self._wires[name] = wire
        self._nodes.add(source)
        self._node_initial.setdefault(source, Value.Z)
        self._nodes.add(target)
        self._node_initial.setdefault(target, Value.Z)
        return wire

    def _require_mutable(self) -> None:
        if self._initialized:
            raise SimulatorError("仿真初始化后不能再修改电路结构")

    # ------------------------------------------------------------------ #
    # 初始化
    # ------------------------------------------------------------------ #
    def _initialize(self) -> None:
        if self._initialized:
            return
        # 引用完整性
        for source in self._sources.values():
            if source.node not in self._nodes:
                raise SimulatorError(f"激励 {source.name!r} 引用未知节点")
        for gate in self._gates.values():
            for node in gate.inputs + (gate.output,):
                if node not in self._nodes:
                    raise SimulatorError(f"门 {gate.name!r} 引用未知节点 {node!r}")
        for wire in self._wires.values():
            for node in (wire.source, wire.target):
                if node not in self._nodes:
                    raise SimulatorError(f"连线 {wire.name!r} 引用未知节点 {node!r}")

        # 初始外部激励与门 / 连线驱动值。门的声明初值代表上电时的
        # 组合输出（用户负责给出与节点初值自洽的初值）；零时延连线
        # 是纯连接，初值跟随源节点，避免默认高阻产生伪争用。
        for source in self._sources.values():
            self._source_values[source.name] = source.initial
        for gate in self._gates.values():
            self._gate_values[gate.name] = gate.initial
        for wire in self._wires.values():
            if wire.delay == 0:
                self._wire_values[wire.name] = self._node_initial[wire.source]
            else:
                self._wire_values[wire.name] = wire.initial

        # 节点 -> 真实驱动列表（激励 / 门 / 物理延迟连线）。
        # 零时延连线是透明连接，不作为独立驱动，其源节点的有效驱动
        # 经 _effective_sources 内联到目标节点，避免新旧值伪争用。
        for source in self._sources.values():
            self._node_drivers.setdefault(source.node, []).append(("source", source.name))
        for gate in self._gates.values():
            self._node_drivers.setdefault(gate.output, []).append(("gate", gate.name))
        for wire in self._wires.values():
            if wire.delay > 0:
                self._node_drivers.setdefault(wire.target, []).append(("wire", wire.name))

        # 节点 -> 零时延读者（门 / 零时延连线），按名字排序保证确定性。
        # 零时延连线把读者关系从自身目标继续传播给下游。
        readers: Dict[str, List[Tuple[str, str]]] = {node: [] for node in self._nodes}
        for gate in self._gates.values():
            for node in gate.inputs:
                readers[node].append((gate.name, "gate"))
        for wire in self._wires.values():
            if wire.delay == 0:
                readers[wire.source].append((wire.name, "wire"))
        self._readers = {
            node: sorted(entries) for node, entries in readers.items()
        }

        # 节点先取自身声明初值，再由有效驱动（含门的声明初值）裁决。
        initial_changed: Set[str] = set()
        for node in sorted(self._nodes):
            self._values[node] = self._node_initial[node]
            driven = self._resolve_node(node)
            if driven is not self._values[node]:
                self._values[node] = driven
                initial_changed.add(node)
            self._record(node, 0, 0)

        # 上电组合建立：按零时延依赖的拓扑序逐门求值并立即更新节点，
        # 无环的组合部分由此在 t=0 一次性建立到不动点（不产生微步）。
        # 含零时延环时拓扑排序无法覆盖环上的门，这些门保持声明初值，
        # 环的振荡 / 收敛交给运行期微步的快照重复检测处理。
        graph = self._zero_latency_graph()
        indegree = {node: 0 for node in graph}
        for downstream in graph.values():
            for node in downstream:
                indegree[node] += 1
        # 只关心门输出节点的拓扑推进；用 Kahn 算法。
        queue = [node for node in sorted(graph) if indegree[node] == 0]
        topo_order: List[str] = []
        indegree_work = dict(indegree)
        while queue:
            node = queue.pop(0)
            topo_order.append(node)
            for downstream in sorted(graph[node]):
                indegree_work[downstream] -= 1
                if indegree_work[downstream] == 0:
                    queue.append(downstream)

        gate_by_output: Dict[str, List[str]] = {}
        for gate in self._gates.values():
            gate_by_output.setdefault(gate.output, []).append(gate.name)

        settled_outputs: Set[str] = set()
        for node in topo_order:
            for gate_name in gate_by_output.get(node, []):
                gate = self._gates[gate_name]
                input_values = [self._values[input_node] for input_node in gate.inputs]
                computed = gate.evaluate(input_values)
                self._gate_values[gate_name] = computed
                resolved = self._resolve_node(gate.output)
                if resolved is not self._values[gate.output]:
                    self._values[gate.output] = resolved
                    self._record(gate.output, 0, 0)
                settled_outputs.add(gate.output)

        # 未被拓扑序覆盖的门位于零时延环上。环没有唯一的组合不动点，
        # 因此尊重用户给出的门声明初值作为环的上电工作状态：直接以该
        # 初值重新裁决环上节点（不做计算比对、不制造初始变化），环在
        # 首个输入事件到来前保持稳定；事件后若进入真正的周期振荡，
        # 由运行期微步的快照重复检测识别并隔离。
        cyclic_gate_outputs: Set[str] = set()
        for gate in sorted(self._gates.values(), key=lambda g: g.name):
            if gate.output in settled_outputs:
                continue
            cyclic_gate_outputs.add(gate.output)
            resolved = self._resolve_node(gate.output)
            if resolved is not self._values[gate.output]:
                self._values[gate.output] = resolved
                self._record(gate.output, 0, 0)

        # 预排激励波形
        for source in sorted(self._sources.values(), key=lambda s: s.name):
            for time, value in source.waveform:
                self._schedule(
                    _Event(
                        time=time,
                        seq=self._next_seq(),
                        kind="source",
                        ref=source.name,
                        node=source.node,
                        value=value,
                    )
                )
        for wire in sorted(self._wires.values(), key=lambda w: w.name):
            self._wire_pending[wire.name] = []
            if wire.delay > 0:
                # 上电初始驱动经完整延迟后到达目标节点，作为首条
                # 待发边参与后续的惯性撤销（窄脉冲可被它吞掉）。
                self._schedule(
                    _Event(
                        time=wire.delay,
                        seq=self._next_seq(),
                        kind="wire",
                        ref=wire.name,
                        node=wire.target,
                        value=wire.initial,
                        rejection=wire.rejection,
                    )
                )

        # 仅当存在初始变化（驱动接管节点初值）时才进入微步传播，
        # 自洽网络在上电时刻即稳定。
        self._changed = initial_changed
        self._phase = "microstep" if initial_changed else "physical"
        self._microstep = 0
        self._initialized = True

    # ------------------------------------------------------------------ #
    # 调度原语
    # ------------------------------------------------------------------ #
    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _schedule(self, event: _Event) -> None:
        heapq.heappush(self._heap, event.key() + (event,))
        if event.kind == "wire":
            self._wire_pending[event.ref].append(event)

    def _pop_event(self) -> Optional[_Event]:
        while self._heap:
            _, _, event = heapq.heappop(self._heap)
            if event.cancelled:
                continue
            return event
        return None

    def _apply_wire_edge(self, wire: Wire, value: Value, now: int) -> None:
        """惯性 / 传输延迟的边到达处理（含待发边撤销与同值合并）。

        惯性延迟（VHDL 风格，抑制极限 r）：先丢弃已到期的待发边，
        再撤销抑制窗口 (now, now+r] 内与新值不同的待发边；窗口内
        与新值相同的边保留（同值合并），窄于门槛的脉冲因此被吞掉。
        传输延迟保留全部尚未到期的边。
        """
        pending = self._wire_pending[wire.name]
        kept: List[_Event] = []
        for event in pending:
            if event.cancelled or event.time <= now:
                # 已过时：惰性删除。
                event.cancelled = True
            else:
                kept.append(event)

        if wire.mode is DelayMode.INERTIAL and wire.rejection > 0:
            window_end = now + wire.rejection
            for event in kept:
                if event.time <= window_end and event.value != value:
                    event.cancelled = True
        # TRANSPORT：保留全部尚未到期的边。

        alive = [event for event in kept if not event.cancelled]
        if wire.mode is DelayMode.INERTIAL and any(
            event.value == value for event in alive
        ):
            # 已存在同值待发边：合并，不产生重复事件。
            self._wire_pending[wire.name] = alive
            return
        self._wire_pending[wire.name] = alive
        self._schedule(
            _Event(
                time=now + wire.delay,
                seq=self._next_seq(),
                kind="wire",
                ref=wire.name,
                node=wire.target,
                value=value,
                rejection=wire.rejection,
            )
        )

    # ------------------------------------------------------------------ #
    # 节点裁决与波形
    # ------------------------------------------------------------------ #
    def _effective_sources(self, node: str) -> List[Tuple[str, str]]:
        """返回节点的真实驱动（内联所有零时延连线后的源侧驱动）。

        零时延连线透明：目标节点的有效驱动等于源节点的有效驱动，
        递归展开。物理延迟连线以自身输出作为普通驱动，到此停止回溯。
        """
        result: List[Tuple[str, str]] = []
        for kind, ref in self._node_drivers.get(node, []):
            if kind == "wire" and self._wires[ref].delay == 0:
                # 理论上不会出现：零时延连线不进 node_drivers。
                result.extend(self._effective_sources(self._wires[ref].source))
            else:
                result.append((kind, ref))
        for wire in self._wires.values():
            if wire.delay == 0 and wire.target == node:
                result.extend(self._effective_sources(wire.source))
        return result

    def _resolve_node(self, node: str) -> Value:
        if node in self._forced_x or node in self._permanent_forced:
            return Value.X
        drivers: List[Value] = []
        for kind, ref in self._effective_sources(node):
            if kind == "source":
                drivers.append(self._source_values[ref])
            elif kind == "gate":
                drivers.append(self._gate_values[ref])
            else:
                drivers.append(self._wire_values[ref])
        if not drivers:
            return self._node_initial[node]
        return resolve(drivers)

    def _record(self, node: str, time: int, microstep: int) -> None:
        self._waveform.append(
            {
                "time": time,
                "microstep": microstep,
                "node": node,
                "value": self._values[node].value,
            }
        )

    def _set_node(self, node: str, time: int, microstep: int) -> bool:
        new_value = self._resolve_node(node)
        if new_value is not self._values.get(node):
            self._values[node] = new_value
            self._record(node, time, microstep)
            return True
        return False

    # ------------------------------------------------------------------ #
    # 仿真推进
    # ------------------------------------------------------------------ #
    @property
    def time(self) -> int:
        return self._time

    @property
    def microstep(self) -> int:
        return self._microstep

    @property
    def phase(self) -> str:
        """``"microstep"`` 表示尚有零时延传播要做，``"physical"`` 表示空闲。"""
        return self._phase

    def has_work(self) -> bool:
        """是否还有未处理的物理事件或微步。"""
        if not self._initialized:
            self._initialize()
        return self._phase == "microstep" or bool(self._heap)

    def step(self) -> dict:
        """推进一个最小步骤（一个微步或一个物理时刻的全部事件）。

        返回描述符 ``{"phase", "time", "microstep"}``。
        """
        if not self._initialized:
            self._initialize()
        if self._phase == "microstep":
            self._run_microstep()
        else:
            self._advance_physical()
        return {
            "phase": self._phase,
            "time": self._time,
            "microstep": self._microstep,
        }

    def run(self, limit: Optional[int] = None) -> None:
        """推进到没有剩余工作，或物理时间达到 ``limit``（不含该时刻）。

        微步与物理事件共用同一时间判据：到达 limit 后，该时刻的
        物理事件及其后续微步都不再处理，因此可在微步中途停下做快照。
        """
        if not self._initialized:
            self._initialize()
        while self.has_work():
            if limit is not None and self._time >= limit:
                break
            self.step()

    def run_until(self, target_time: int) -> None:
        """处理所有严格早于 ``target_time`` 的事件与微步。"""
        self.run(limit=target_time)

    def _advance_physical(self) -> None:
        event = self._pop_event()
        if event is None:
            return  # 没有工作
        now = event.time
        same_time: List[_Event] = [event]
        while self._heap:
            peek = self._heap[0][2]
            if peek.cancelled:
                heapq.heappop(self._heap)
                continue
            if peek.time != now:
                break
            same_time.append(self._pop_event())

        # 同一物理时刻：驱动先一起更新。
        changed_nodes: Set[str] = set()
        for ev in same_time:
            if ev.kind == "source":
                self._source_values[ev.ref] = ev.value
            else:
                wire = self._wires[ev.ref]
                self._wire_values[ev.ref] = ev.value
                # 已触发事件离开本线的待撤销传播列表。
                self._wire_pending[wire.name] = [
                    item
                    for item in self._wire_pending[wire.name]
                    if item.seq != ev.seq
                ]
            changed_nodes.add(ev.node)

        self._time = now
        for node in changed_nodes:
            self._set_node(node, now, 0)

        # 延迟连线监听源节点变化，在物理阶段一起入队。
        for wire in sorted(self._wires.values(), key=lambda w: w.name):
            if wire.delay > 0 and wire.source in changed_nodes:
                self._apply_wire_edge(wire, self._values[wire.source], now)

        self._changed = changed_nodes
        self._history_index = {}
        self._history = []
        self._forced_x = set()
        self._microstep = 0
        self._phase = "microstep"
        # 立即进入后续微步求组合传播。
        self._run_microstep()

    def _run_microstep(self) -> None:
        if not self._changed:
            self._phase = "physical"
            return
        self._microstep += 1
        if self._microstep > MAX_MICROSTEPS:
            raise SimulatorError(
                f"微步数超过上限 {MAX_MICROSTEPS}，可能存在未被捕获的零时延环"
            )
        u = self._microstep

        snapshot = self._snapshot()
        previous = self._history_index.get(snapshot)
        if previous is None:
            self._history_index[snapshot] = u
        self._history.append((u, snapshot))
        if previous is not None:
            self._handle_oscillation(previous, u, snapshot)
            if not self._changed:
                self._finish_microstep()
                return

        # 本微步所有受影响的读者（按名字确定次序）。
        reader_keys: Set[Tuple[str, str]] = set()
        for node in self._changed:
            reader_keys.update(self._readers.get(node, []))

        # 第一阶段：基于上一微步的稳定节点快照并行求所有门的新输出，
        # 避免门按名字串行求值时读到同微步内尚未提交的中间值。
        gate_updates: Dict[str, Value] = {}
        wire_targets: Set[str] = set()
        for name, kind in sorted(reader_keys):
            if kind == "gate":
                gate = self._gates[name]
                input_values = [self._values[node] for node in gate.inputs]
                gate_updates[name] = gate.evaluate(input_values)
            else:
                wire = self._wires[name]
                # 零时延连线透明：仅同步缓存用于检查点，节点变化
                # 由源节点经有效驱动裁决体现。
                self._wire_values[name] = self._values[wire.source]
                wire_targets.add(wire.target)

        # 第二阶段：统一提交门输出，再裁决受影响节点。
        outputs_changed: Set[str] = set()
        for name, new_value in gate_updates.items():
            if new_value is not self._gate_values[name]:
                self._gate_values[name] = new_value
                outputs_changed.add(self._gates[name].output)

        candidates = outputs_changed | wire_targets | set(self._forced_x)
        actually_changed: Set[str] = set()
        for node in candidates:
            if self._set_node(node, self._time, u):
                actually_changed.add(node)
        self._changed = actually_changed
        self._finish_microstep()

    def _finish_microstep(self) -> None:
        if self._forced_x:
            self._permanent_forced.update(self._forced_x)
            self._forced_x = set()
        if not self._changed:
            self._phase = "physical"

    def _snapshot(self) -> tuple:
        return tuple(
            (node, self._values[node].value) for node in sorted(self._values)
        )

    def _handle_oscillation(self, previous: int, now_step: int, snapshot: tuple) -> None:
        # 选一个在两个快照间发生翻转的节点作为锚点。
        anchor = None
        current = dict(snapshot)
        for _, old_snapshot in reversed(self._history[:-1]):
            old = dict(old_snapshot)
            for node in sorted(current):
                if old.get(node) != current[node]:
                    anchor = node
                    break
            if anchor is not None:
                break
        if anchor is None:
            anchor = sorted(current)[0]

        cycle_nodes, participants = self._oscillation_cycle(anchor)
        new_forced = cycle_nodes - self._permanent_forced - self._forced_x
        if not new_forced:
            # 该区域已被标记为未知，视为收敛。
            self._changed = set()
            return

        self._forced_x.update(new_forced)
        changed: Set[str] = set()
        for node in sorted(new_forced):
            if self._set_node(node, self._time, now_step):
                changed.add(node)
        self._changed.update(changed)
        self._reports.append(
            OscillationReport(
                time=self._time,
                microstep=now_step,
                repeating_microstep=previous,
                node=anchor,
                participants=tuple(sorted(participants)),
                forced=tuple(sorted(new_forced)),
            )
        )

    def _zero_latency_graph(self) -> Dict[str, Set[str]]:
        """构造零时延节点依赖图：node -> 本节点直接驱动的下游节点集合。

        门：输出节点依赖各输入节点（输入 -> 输出）；
        零时延连线：源 -> 目标。
        """
        graph: Dict[str, Set[str]] = {node: set() for node in self._nodes}
        for gate in self._gates.values():
            for node in gate.inputs:
                graph[node].add(gate.output)
        for wire in self._wires.values():
            if wire.delay == 0:
                graph[wire.source].add(wire.target)
        return graph

    def _oscillation_cycle(self, anchor: str) -> Tuple[Set[str], Set[str]]:
        """返回锚点所在零时延环上的节点与参与分量（Tarjan SCC）。

        只有真正处于强连通环上的节点才应被强制为未知；环外的纯
        输入节点（如使能端）保持原值。
        """
        graph = self._zero_latency_graph()
        index_counter = [0]
        stack: List[str] = []
        lowlink: Dict[str, int] = {}
        index: Dict[str, int] = {}
        on_stack: Dict[str, bool] = {node: False for node in graph}
        cycle: Set[str] = set()

        def strongconnect(v: str) -> None:
            index[v] = index_counter[0]
            lowlink[v] = index_counter[0]
            index_counter[0] += 1
            stack.append(v)
            on_stack[v] = True
            for w in graph[v]:
                if w not in index:
                    strongconnect(w)
                    lowlink[v] = min(lowlink[v], lowlink[w])
                elif on_stack[w]:
                    lowlink[v] = min(lowlink[v], index[w])
            if lowlink[v] == index[v]:
                component: List[str] = []
                while True:
                    w = stack.pop()
                    on_stack[w] = False
                    component.append(w)
                    if w == v:
                        break
                # 单节点 SCC 只有存在自环才算环。
                if len(component) > 1 or v in graph[v]:
                    cycle.update(component)

        old_limit = sys.getrecursionlimit()
        sys.setrecursionlimit(max(old_limit, len(graph) * 4 + 100))
        try:
            for node in sorted(graph):
                if node not in index:
                    strongconnect(node)
        finally:
            sys.setrecursionlimit(old_limit)

        # 收集环上节点之间连边对应的分量名。
        participants: Set[str] = set()
        for gate in self._gates.values():
            if gate.output in cycle and any(node in cycle for node in gate.inputs):
                participants.add(gate.name)
        for wire in self._wires.values():
            if wire.delay == 0 and wire.source in cycle and wire.target in cycle:
                participants.add(wire.name)
        return cycle, participants

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def value(self, node: str) -> Value:
        """节点当前电平（未初始化会先触发初始化）。"""
        if not self._initialized:
            self._initialize()
        return self._values[node]

    def waveform(self, node: Optional[str] = None) -> List[dict]:
        """返回波形记录（仅含电平变化），可按节点过滤。"""
        if not self._initialized:
            self._initialize()
        entries = [dict(item) for item in self._waveform if node is None or item["node"] == node]
        return entries

    def pending_events(self) -> List[dict]:
        """返回全部尚未撤销 / 尚未到期的物理事件（按触发次序）。"""
        events = [ev for _, _, ev in self._heap if not ev.cancelled]
        events.sort(key=lambda ev: ev.key())
        return [
            {
                "time": ev.time,
                "kind": ev.kind,
                "component": ev.ref,
                "node": ev.node,
                "value": ev.value.value,
                "rejection": ev.rejection,
            }
            for ev in events
        ]

    def oscillations(self) -> List[OscillationReport]:
        return list(self._reports)

    def forced_nodes(self) -> List[str]:
        return sorted(self._permanent_forced)

    # ------------------------------------------------------------------ #
    # 保存 / 恢复
    # ------------------------------------------------------------------ #
    def to_json(self) -> dict:
        """导出完整内核状态（可 JSON 序列化的纯数据）。"""
        if not self._initialized:
            self._initialize()
        events = [ev for _, _, ev in self._heap]
        events.sort(key=lambda ev: ev.key())
        return {
            "version": 1,
            "time": self._time,
            "microstep": self._microstep,
            "phase": self._phase,
            "seq": self._seq,
            "nodes": {
                node: {
                    "initial": self._node_initial[node].value,
                    "value": self._values[node].value,
                }
                for node in sorted(self._nodes)
            },
            "sources": {
                name: {
                    "node": source.node,
                    "waveform": [[t, v.value] for t, v in source.waveform],
                    "initial": source.initial.value,
                    "value": self._source_values[name].value,
                }
                for name, source in sorted(self._sources.items())
            },
            "gates": {
                name: {
                    "kind": gate.kind,
                    "inputs": list(gate.inputs),
                    "output": gate.output,
                    "initial": gate.initial.value,
                    "value": self._gate_values[name].value,
                }
                for name, gate in sorted(self._gates.items())
            },
            "wires": {
                name: {
                    "source": wire.source,
                    "target": wire.target,
                    "delay": wire.delay,
                    "mode": wire.mode.value,
                    "rejection": wire.rejection,
                    "initial": wire.initial.value,
                    "value": self._wire_values[name].value,
                }
                for name, wire in sorted(self._wires.items())
            },
            "events": [
                {
                    "time": ev.time,
                    "seq": ev.seq,
                    "kind": ev.kind,
                    "ref": ev.ref,
                    "node": ev.node,
                    "value": ev.value.value,
                    "rejection": ev.rejection,
                    "cancelled": ev.cancelled,
                }
                for ev in events
            ],
            "wire_pending": {
                name: [ev.seq for ev in pending]
                for name, pending in sorted(self._wire_pending.items())
            },
            "changed": sorted(self._changed),
            "forced_x": sorted(self._forced_x),
            "permanent_forced": sorted(self._permanent_forced),
            "history_index": [[list(snap), step] for snap, step in self._history_index.items()],
            "history": [[step, list(snap)] for step, snap in self._history],
            "reports": [report.to_dict() for report in self._reports],
            "waveform": [dict(item) for item in self._waveform],
        }

    def save(self, path: str) -> None:
        """把内核状态写入 JSON 文件。"""
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_json(), handle, ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, data: dict) -> "Simulator":
        """从 :meth:`to_json` 的数据恢复仿真器。"""
        if data.get("version") != 1:
            raise SimulatorError("不支持的快照版本")
        sim = cls()
        for node, info in data["nodes"].items():
            sim.add_node(node, initial=info["initial"])
        for name, info in data["sources"].items():
            sim.add_source(
                name,
                info["node"],
                [(t, v) for t, v in info["waveform"]],
                initial=info["initial"],
            )
        for name, info in data["gates"].items():
            sim.add_gate(
                name,
                info["kind"],
                info["inputs"],
                info["output"],
                initial=info["initial"],
            )
        for name, info in data["wires"].items():
            sim.add_wire(
                name,
                info["source"],
                info["target"],
                delay=info["delay"],
                mode=info["mode"],
                rejection=info["rejection"],
                initial=info["initial"],
            )

        sim._initialize()
        sim._time = data["time"]
        sim._microstep = data["microstep"]
        sim._phase = data["phase"]
        sim._seq = data["seq"]

        for name, info in data["sources"].items():
            sim._source_values[name] = Value.coerce(info["value"])
        for name, info in data["gates"].items():
            sim._gate_values[name] = Value.coerce(info["value"])
        for name, info in data["wires"].items():
            sim._wire_values[name] = Value.coerce(info["value"])
        for node, info in data["nodes"].items():
            sim._values[node] = Value.coerce(info["value"])

        # 重建事件堆与待撤销传播列表。
        sim._heap = []
        sim._wire_pending = {name: [] for name in sim._wires}
        by_seq: Dict[int, _Event] = {}
        for item in data["events"]:
            event = _Event(
                time=item["time"],
                seq=item["seq"],
                kind=item["kind"],
                ref=item["ref"],
                node=item["node"],
                value=Value.coerce(item["value"]),
                rejection=item["rejection"],
                cancelled=item["cancelled"],
            )
            by_seq[event.seq] = event
            heapq.heappush(sim._heap, event.key() + (event,))
            if event.kind == "wire" and not event.cancelled:
                sim._wire_pending[event.ref].append(event)
        for name, seqs in data["wire_pending"].items():
            sim._wire_pending[name] = [by_seq[s] for s in seqs if not by_seq[s].cancelled]

        sim._changed = set(data["changed"])
        sim._forced_x = set(data["forced_x"])
        sim._permanent_forced = set(data["permanent_forced"])
        sim._history_index = {
            tuple((node, value) for node, value in snap): step
            for snap, step in data["history_index"]
        }
        sim._history = [
            (step, tuple((node, value) for node, value in snap))
            for step, snap in data["history"]
        ]
        sim._reports = [OscillationReport.from_dict(item) for item in data["reports"]]
        sim._waveform = [dict(item) for item in data["waveform"]]
        return sim

    @classmethod
    def load(cls, path: str) -> "Simulator":
        """从 JSON 快照文件恢复仿真器。"""
        with open(path, encoding="utf-8") as handle:
            return cls.from_json(json.load(handle))
