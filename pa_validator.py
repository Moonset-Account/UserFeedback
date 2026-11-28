"""开通前授权验证器：厂区广播 + 临时调度席回话。

模型
----
- 语音线路 :class:`VoiceLine`：按话筒（源）与扬声器（宿）建模，可归属某个
  区域，或归属广播中心 / 临时调度席（``zone=None``）。话筒声明其发起的通话
  类型（中心广播 ``BROADCAST`` 或区域回话 ``TALKBACK``）。
- 混音器：带命名的输入 / 输出端口（:class:`Direction`）。混音配置项
  :class:`MixerRoute` 表示“某输入端口在某组半双工状态下馈入某输出端口”。
- 支线（Wire）：:class:`Feed`（话筒 → 输入端口）、:class:`Tap`
  （输出端口 → 扬声器）、:class:`Cascade`（输出端口 → 下一台混音器的输入
  端口，即混音器串接）。每条支线带状态集合，同一条支线在听筒 / 免提状态下
  可以按不同方式参与路由；标记 ``requires_permit=True`` 的支线 / 配置项在
  对讲许可过期后自动失效。

验证
----
:func:`validate` 按每个半双工状态分别求传声链的可达性，检查：
1. 越权收听（leak）：某通话被不允许听到它的区域（或未经许可的回话源）听到，
   并列出处于传声链上的混音配置项（:class:`MixerRoute`）。
2. 覆盖缺失（missing coverage）：中心广播必须到达的区域听不到广播；许可
   有效期间获准回话的区域到不了调度席。

许可过期（``permit_active=False``）时，所有 ``requires_permit`` 的支路与
配置项被移除，回话方向的批准同时作废，但中心广播必须仍然可达。
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping

__all__ = [
    "ALL_STATES",
    "CallType",
    "Cascade",
    "Direction",
    "Feed",
    "Finding",
    "FindingKind",
    "IntercomState",
    "LineKind",
    "MixerRoute",
    "Network",
    "Policy",
    "REASON_UNAPPROVED_TALKBACK_SOURCE",
    "REASON_UNAUTHORIZED_LISTENER",
    "Tap",
    "ValidationReport",
    "VoiceLine",
    "validate",
]


class LineKind(Enum):
    """语音线路端点类型。"""

    MICROPHONE = "microphone"
    SPEAKER = "speaker"


class CallType(Enum):
    """通话类型。"""

    BROADCAST = "broadcast"  # 中心对各区单向喊话
    TALKBACK = "talkback"    # 区域向调度席回话


class IntercomState(Enum):
    """半双工对讲状态。"""

    HANDSET = "handset"        # 听筒
    HANDS_FREE = "hands_free"  # 免提


ALL_STATES: frozenset = frozenset(IntercomState)


class Direction(Enum):
    """混音器端口方向。"""

    INPUT = "input"
    OUTPUT = "output"


REASON_UNAUTHORIZED_LISTENER = "unauthorized-listener"
REASON_UNAPPROVED_TALKBACK_SOURCE = "unapproved-talkback-source"


@dataclass(frozen=True)
class VoiceLine:
    """一条语音线路：话筒（源）或扬声器（宿）。

    ``zone=None`` 表示位于广播中心 / 调度席。话筒必须声明 ``call_type``，
    扬声器不得声明。
    """

    name: str
    kind: LineKind
    zone: str | None = None
    call_type: CallType | None = None

    def __post_init__(self) -> None:
        if self.kind is LineKind.MICROPHONE and self.call_type is None:
            raise ValueError("microphone lines must declare a call_type")
        if self.kind is LineKind.SPEAKER and self.call_type is not None:
            raise ValueError("speaker lines must not declare a call_type")


@dataclass(frozen=True)
class MixerRoute:
    """混音配置项：某输入端口在 ``states`` 状态下馈入某输出端口。"""

    mixer: str
    input_port: str
    output_port: str
    states: frozenset = ALL_STATES
    requires_permit: bool = False


@dataclass(frozen=True)
class Feed:
    """支线：话筒线路 → 混音器输入端口。"""

    line: str
    mixer: str
    port: str
    states: frozenset = ALL_STATES
    requires_permit: bool = False


@dataclass(frozen=True)
class Tap:
    """支线：混音器输出端口 → 扬声器线路。"""

    mixer: str
    port: str
    line: str
    states: frozenset = ALL_STATES
    requires_permit: bool = False


@dataclass(frozen=True)
class Cascade:
    """支线：混音器输出端口 → 下一台混音器的输入端口（串接）。"""

    from_mixer: str
    from_port: str
    to_mixer: str
    to_port: str
    states: frozenset = ALL_STATES
    requires_permit: bool = False


class Network:
    """语音线路、混音器与支线的拓扑。"""

    def __init__(self) -> None:
        self._lines: dict[str, VoiceLine] = {}
        self._mixers: dict[str, dict[Direction, set[str]]] = {}
        self._routes: list[MixerRoute] = []
        self._feeds: list[Feed] = []
        self._taps: list[Tap] = []
        self._cascades: list[Cascade] = []

    # -- 构建 -------------------------------------------------------------

    def add_line(self, line: VoiceLine) -> VoiceLine:
        if line.name in self._lines:
            raise ValueError(f"duplicate line: {line.name!r}")
        self._lines[line.name] = line
        return line

    def add_mixer(self, name, inputs=(), outputs=()) -> None:
        if name in self._mixers:
            raise ValueError(f"duplicate mixer: {name!r}")
        if set(inputs) & set(outputs):
            raise ValueError("input and output port names must be disjoint")
        self._mixers[name] = {
            Direction.INPUT: set(inputs),
            Direction.OUTPUT: set(outputs),
        }

    def add_route(self, mixer, input_port, output_port,
                  states=ALL_STATES, requires_permit=False) -> MixerRoute:
        self._require_port(mixer, input_port, Direction.INPUT)
        self._require_port(mixer, output_port, Direction.OUTPUT)
        route = MixerRoute(mixer, input_port, output_port,
                           self._check_states(states), bool(requires_permit))
        self._routes.append(route)
        return route

    def feed(self, line, mixer, port,
             states=ALL_STATES, requires_permit=False) -> Feed:
        self._require_line_kind(line, LineKind.MICROPHONE)
        self._require_port(mixer, port, Direction.INPUT)
        wire = Feed(line, mixer, port,
                    self._check_states(states), bool(requires_permit))
        self._feeds.append(wire)
        return wire

    def tap(self, mixer, port, line,
            states=ALL_STATES, requires_permit=False) -> Tap:
        self._require_port(mixer, port, Direction.OUTPUT)
        self._require_line_kind(line, LineKind.SPEAKER)
        wire = Tap(mixer, port, line,
                   self._check_states(states), bool(requires_permit))
        self._taps.append(wire)
        return wire

    def cascade(self, from_mixer, from_port, to_mixer, to_port,
                states=ALL_STATES, requires_permit=False) -> Cascade:
        self._require_port(from_mixer, from_port, Direction.OUTPUT)
        self._require_port(to_mixer, to_port, Direction.INPUT)
        wire = Cascade(from_mixer, from_port, to_mixer, to_port,
                       self._check_states(states), bool(requires_permit))
        self._cascades.append(wire)
        return wire

    # -- 只读访问 ---------------------------------------------------------

    @property
    def lines(self) -> dict:
        return dict(self._lines)

    @property
    def routes(self) -> tuple:
        return tuple(self._routes)

    # -- 内部 -------------------------------------------------------------

    def _require_line_kind(self, name, kind) -> None:
        try:
            line = self._lines[name]
        except KeyError:
            raise ValueError(f"unknown line: {name!r}") from None
        if line.kind is not kind:
            raise ValueError(f"line {name!r} is not a {kind.value}")

    def _require_port(self, mixer, port, direction) -> None:
        try:
            ports = self._mixers[mixer]
        except KeyError:
            raise ValueError(f"unknown mixer: {mixer!r}") from None
        if port not in ports[direction]:
            raise ValueError(
                f"mixer {mixer!r} has no {direction.value} port {port!r}")

    @staticmethod
    def _check_states(states) -> frozenset:
        states = frozenset(states)
        if not states:
            raise ValueError("states must be a non-empty set")
        unknown = states - ALL_STATES
        if unknown:
            raise ValueError(f"unknown intercom states: {unknown!r}")
        return states


@dataclass(frozen=True)
class Policy:
    """批准范围。

    - ``listeners``: ``{CallType: {IntercomState: frozenset(区域)}}``，
      各状态下允许听到各类通话的区域。中心 / 调度席（``zone=None``）对广播
      始终允许；对回话仅在许可有效时允许。
    - ``talkback_sources``: ``{IntercomState: frozenset(区域)}``，各状态下
      获准发起回话的区域（许可过期后一律作废）。
    - ``expect_broadcast_to``: 必须在每个状态下都能听到中心广播的区域。
    - ``expect_talkback_from``: ``{IntercomState: frozenset(区域)}``，许可
      有效期间其回话必须能到达调度席的区域。
    """

    listeners: Mapping
    talkback_sources: Mapping = field(default_factory=dict)
    expect_broadcast_to: frozenset = frozenset()
    expect_talkback_from: Mapping = field(default_factory=dict)

    @classmethod
    def allow(cls, *, broadcast=(), talkback=(), talkback_sources=(),
              expect_broadcast_to=(), expect_talkback_from=()) -> "Policy":
        """便捷构造：普通集合表示对所有状态生效，映射表示按状态分别给定。"""

        def per_state(spec):
            if isinstance(spec, Mapping):
                return {s: frozenset(spec.get(s, ())) for s in IntercomState}
            return {s: frozenset(spec) for s in IntercomState}

        return cls(
            listeners={
                CallType.BROADCAST: per_state(broadcast),
                CallType.TALKBACK: per_state(talkback),
            },
            talkback_sources=per_state(talkback_sources),
            expect_broadcast_to=frozenset(expect_broadcast_to),
            expect_talkback_from=per_state(expect_talkback_from),
        )


class FindingKind(Enum):
    LEAK = "leak"                            # 越权收听
    MISSING_COVERAGE = "missing_coverage"    # 应有覆盖缺失


@dataclass(frozen=True)
class Finding:
    """一条验证发现。

    ``routes`` 为处于违规传声链上的混音配置项（仅 LEAK 会有）。
    """

    kind: FindingKind
    state: IntercomState
    call_type: CallType
    source_line: str | None = None
    sink_line: str | None = None
    source_zone: str | None = None
    sink_zone: str | None = None
    reasons: tuple = ()
    routes: tuple = ()


@dataclass(frozen=True)
class ValidationReport:
    permit_active: bool
    findings: tuple

    @property
    def leaks(self) -> tuple:
        return tuple(f for f in self.findings if f.kind is FindingKind.LEAK)

    @property
    def missing_coverage(self) -> tuple:
        return tuple(
            f for f in self.findings if f.kind is FindingKind.MISSING_COVERAGE)

    @property
    def ok(self) -> bool:
        return not self.findings


# ---------------------------------------------------------------------------
# 传声链可达性
# ---------------------------------------------------------------------------

def _active(item, state, permit_active) -> bool:
    return state in item.states and (permit_active or not item.requires_permit)


def _build_graph(network: Network, state, permit_active):
    """构造某状态下的有向传声图，返回 (正向邻接, 反向邻接)。

    节点为 ("line", 线路名) 或 ("port", 混音器, 端口)；混音配置项作为
    边标签保存，用于事后归因。
    """
    adj: dict = defaultdict(list)
    rev: dict = defaultdict(list)

    def link(src, dst, label):
        adj[src].append((dst, label))
        rev[dst].append((src, label))

    for wire in network._feeds:
        if _active(wire, state, permit_active):
            link(("line", wire.line), ("port", wire.mixer, wire.port), None)
    for route in network._routes:
        if _active(route, state, permit_active):
            link(("port", route.mixer, route.input_port),
                 ("port", route.mixer, route.output_port), route)
    for wire in network._cascades:
        if _active(wire, state, permit_active):
            link(("port", wire.from_mixer, wire.from_port),
                 ("port", wire.to_mixer, wire.to_port), None)
    for wire in network._taps:
        if _active(wire, state, permit_active):
            link(("port", wire.mixer, wire.port), ("line", wire.line), None)
    return adj, rev


def _reachable(adj, start) -> set:
    seen = {start}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for nxt, _label in adj.get(node, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def _routes_on_path(adj, rev, source, sink) -> set:
    """位于 source → sink 某条传声链上的全部混音配置项。"""
    forward = _reachable(adj, source)
    backward = _reachable(rev, sink)
    routes = set()
    for node in forward:
        for nxt, label in adj.get(node, ()):
            if label is not None and nxt in backward:
                routes.add(label)
    return routes


def _route_key(route: MixerRoute):
    return (route.mixer, route.input_port, route.output_port)


def _allowed_zones(policy: Policy, call_type, state, permit_active) -> set:
    if call_type is CallType.TALKBACK and not permit_active:
        return set()  # 许可过期：回话方向整体作废
    zones = set(policy.listeners.get(call_type, {}).get(state, ()))
    zones.add(None)  # 中心 / 调度席
    return zones


def validate(network: Network, policy: Policy,
             permit_active: bool = True) -> ValidationReport:
    """对新增调度席配置做开通前授权验证。

    ``permit_active=False`` 模拟对讲许可过期：``requires_permit`` 的支路与
    混音配置项被移除，回话批准作废；中心广播必须仍然可达。
    """
    findings: list[Finding] = []
    lines = network.lines
    mics = [ln for ln in lines.values() if ln.kind is LineKind.MICROPHONE]
    speakers = [ln for ln in lines.values() if ln.kind is LineKind.SPEAKER]

    for state in IntercomState:
        adj, rev = _build_graph(network, state, permit_active)
        reach = {mic.name: _reachable(adj, ("line", mic.name)) for mic in mics}
        approved_sources = (
            policy.talkback_sources.get(state, frozenset())
            if permit_active else frozenset())

        # 1) 越权收听
        for mic in mics:
            allowed = _allowed_zones(policy, mic.call_type, state, permit_active)
            for spk in speakers:
                if ("line", spk.name) not in reach[mic.name]:
                    continue
                reasons = []
                if spk.zone not in allowed:
                    reasons.append(REASON_UNAUTHORIZED_LISTENER)
                if (mic.call_type is CallType.TALKBACK
                        and mic.zone is not None
                        and mic.zone not in approved_sources):
                    reasons.append(REASON_UNAPPROVED_TALKBACK_SOURCE)
                if reasons:
                    routes = _routes_on_path(
                        adj, rev, ("line", mic.name), ("line", spk.name))
                    findings.append(Finding(
                        kind=FindingKind.LEAK,
                        state=state,
                        call_type=mic.call_type,
                        source_line=mic.name,
                        sink_line=spk.name,
                        source_zone=mic.zone,
                        sink_zone=spk.zone,
                        reasons=tuple(reasons),
                        routes=tuple(sorted(routes, key=_route_key)),
                    ))

        # 2) 中心广播覆盖（许可过期后仍须保持）
        for zone in sorted(policy.expect_broadcast_to):
            heard = any(
                mic.call_type is CallType.BROADCAST
                and any(spk.zone == zone and ("line", spk.name) in reach[mic.name]
                        for spk in speakers)
                for mic in mics)
            if not heard:
                findings.append(Finding(
                    kind=FindingKind.MISSING_COVERAGE,
                    state=state,
                    call_type=CallType.BROADCAST,
                    sink_zone=zone,
                ))

        # 3) 获准区域的回话必须能到达调度席（仅许可有效期间要求）
        if permit_active:
            for zone in sorted(policy.expect_talkback_from.get(state, ())):
                heard = any(
                    mic.call_type is CallType.TALKBACK and mic.zone == zone
                    and any(spk.zone is None
                            and ("line", spk.name) in reach[mic.name]
                            for spk in speakers)
                    for mic in mics)
                if not heard:
                    findings.append(Finding(
                        kind=FindingKind.MISSING_COVERAGE,
                        state=state,
                        call_type=CallType.TALKBACK,
                        source_zone=zone,
                    ))

    return ValidationReport(permit_active=permit_active, findings=tuple(findings))
