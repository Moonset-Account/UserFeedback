"""离散事件总线内核（CAN 风格逐位仲裁 + 位填充）。

模型约定
--------
* 显性 0 覆盖隐性 1：同一比特时间内，总线电平为所有在发节点输出位的最小值。
* 发出 1 却读到 0 的节点立即退出本轮仲裁，保留原帧，待总线空闲后重新参与。
* 填充区 = 仲裁字段 + 数据字段（帧间隔不参与填充）。填充区内连续 5 个
  同值位之后插入一个反值填充位；填充位本身作为新游程的第 1 位参与后续计数。
* 仲裁字段（未填充长度）必须等长。仲裁字段相同而载荷不同的节点会在数据段
  某一位发散，该轮按错误处理：总线被占用到发散位结束，冲突双方按给定
  退避规则重试，失败次数超过 max_retries 后判定该帧发送失败。
* 帧间隔（interframe_gap，单位比特时间的倍数）内总线视为不可仲裁。
* 节点只能在总线空闲且自身就绪时刻已过的情况下发起新一轮仲裁；
  在一帧传输中途就绪的节点等待下一轮。

输出每帧真正占线的区间（含失败尝试）、每次仲裁让出的位置、填充位时刻，
并提供 bus_state_at / queue_reasons 便于由采样轨迹反查排队原因。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence, Union

BitsLike = Union[str, Iterable[int]]

_STUFF_RUN = 5  # 连续同值位达到该数目后插入反值填充位
_EPS = 1e-9


def _coerce_bits(bits: BitsLike, name: str, allow_empty: bool) -> tuple[int, ...]:
    """把 '0101' 或 [0, 1, 0, 1] 形式的输入规整为 0/1 元组。"""
    if isinstance(bits, str):
        raw: list[int] = []
        for ch in bits.strip():
            if ch not in "01":
                raise ValueError(f"{name} 含有非法位字符: {ch!r}")
            raw.append(int(ch))
    else:
        raw = [int(b) for b in bits]
        for b in raw:
            if b not in (0, 1):
                raise ValueError(f"{name} 含有非法位值: {b!r}")
    if not raw and not allow_empty:
        raise ValueError(f"{name} 不能为空")
    return tuple(raw)


def apply_bit_stuffing(bits: Sequence[int]) -> tuple[list[int], list[int]]:
    """对给定比特流做位填充。

    返回 (填充后的比特流, 填充位在流中的下标列表)。
    填充位本身作为新游程的第 1 位参与后续连续计数。
    """
    stream: list[int] = []
    stuff_indices: list[int] = []
    last: int | None = None
    run = 0
    for b in bits:
        if last is not None and b == last:
            run += 1
        else:
            run = 1
            last = b
        stream.append(b)
        if run == _STUFF_RUN:
            stuff = 1 - b
            stream.append(stuff)
            stuff_indices.append(len(stream) - 1)
            last = stuff
            run = 1
    return stream, stuff_indices


@dataclass(frozen=True)
class Frame:
    """一帧待发送数据。

    node_id:     节点标识
    ready_time:  节点就绪时刻（与 bit_time 同一时间单位）
    arbitration: 二进制仲裁字段，'0101' 或 [0,1,0,1]
    data:        数据位，可为空
    frame_id:    帧标识，缺省时由内核生成
    """

    node_id: str
    ready_time: float
    arbitration: BitsLike
    data: BitsLike = ()
    frame_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "arbitration",
            _coerce_bits(self.arbitration, "arbitration", allow_empty=False),
        )
        object.__setattr__(
            self, "data", _coerce_bits(self.data, "data", allow_empty=True)
        )
        object.__setattr__(self, "ready_time", float(self.ready_time))


@dataclass(frozen=True)
class BusyInterval:
    """一次发送尝试真正占用总线的区间。"""

    frame_id: str
    node_id: str
    attempt: int          # 该帧的第几次发送尝试（从 1 开始）
    start: float
    end: float
    kind: str             # 'success' 或 'error'
    stuff_times: tuple[float, ...] = ()  # 本次发送中各填充位的起始时刻


@dataclass(frozen=True)
class YieldEvent:
    """一次仲裁让出：节点在某一位发出隐性 1 却被显性 0 覆盖。"""

    frame_id: str
    node_id: str
    time: float           # 让出所在比特的起始时刻
    bit_index: int        # 在（填充后）总线比特流中的下标
    round_start: float    # 本轮仲裁开始时刻


@dataclass(frozen=True)
class FailureRecord:
    """重试次数超限、最终发送失败的帧。"""

    frame_id: str
    node_id: str
    attempts: int         # 已发生的错误尝试次数
    last_error_time: float


@dataclass
class SimulationResult:
    """仿真结果：占线区间、让出事件、失败记录，以及反查工具。"""

    intervals: list[BusyInterval]
    yields: list[YieldEvent]
    failures: list[FailureRecord]
    ready_times: dict[str, float] = field(default_factory=dict)

    def busy_intervals(self, frame_id: str | None = None) -> list[BusyInterval]:
        """按时间顺序返回占线区间，可选只取某一帧。"""
        if frame_id is None:
            return list(self.intervals)
        return [iv for iv in self.intervals if iv.frame_id == frame_id]

    def successful(self, frame_id: str) -> BusyInterval | None:
        """返回某帧最终成功占线的区间，未成功则返回 None。"""
        for iv in self.intervals:
            if iv.frame_id == frame_id and iv.kind == "success":
                return iv
        return None

    def bus_state_at(self, t: float) -> tuple[str, str | None]:
        """采样时刻 t 的总线状态：('busy', frame_id) 或 ('idle', None)。"""
        for iv in self.intervals:
            if iv.start - _EPS <= t < iv.end - _EPS:
                return "busy", iv.frame_id
        return "idle", None

    def queue_reasons(self, frame_id: str) -> list[str]:
        """按时间顺序列出该帧排队/延迟的全部原因，供采样轨迹反查。"""
        entries: list[tuple[float, str]] = []
        ready = self.ready_times.get(frame_id)
        success = self.successful(frame_id)
        horizon = success.start if success else float("inf")

        for iv in self.intervals:
            if iv.frame_id != frame_id and iv.kind == "success" and ready is not None:
                if iv.end > ready + _EPS and iv.start < horizon - _EPS:
                    entries.append(
                        (iv.start,
                         f"t=[{iv.start:g}, {iv.end:g}): 总线被帧 "
                         f"{iv.frame_id}（节点 {iv.node_id}）占用，等待")
                    )
        for y in self.yields:
            if y.frame_id == frame_id:
                entries.append(
                    (y.time,
                     f"t={y.time:g}: 本轮（起始 {y.round_start:g}）仲裁第 "
                     f"{y.bit_index} 位发出隐性 1 被显性 0 覆盖，让出总线")
                )
        for iv in self.intervals:
            if iv.frame_id == frame_id and iv.kind == "error":
                entries.append(
                    (iv.end,
                     f"t={iv.end:g}: 与仲裁字段相同的节点载荷冲突，"
                     f"第 {iv.attempt} 次尝试出错，按退避规则重试")
                )
        for fr in self.failures:
            if fr.frame_id == frame_id:
                entries.append(
                    (fr.last_error_time,
                     f"t={fr.last_error_time:g}: 错误尝试达 {fr.attempts} 次，"
                     f"超过重试上限，发送失败")
                )
        entries.sort(key=lambda e: e[0])
        return [msg for _, msg in entries]


@dataclass
class _State:
    frame: Frame
    frame_id: str
    stream: list[int]        # 填充后的 仲裁+数据 比特流
    stuff_at: list[int]      # 填充位下标
    arb_end: int             # 仲裁字段在填充后流中的结束下标（不含）
    attempts: int = 0        # 已出错的尝试次数
    ready: float = 0.0


class BusKernel:
    """离散事件总线内核。

    bit_time:        位时长
    interframe_gap:  帧间隔（比特时间倍数），不参与填充
    max_retries:     允许的错误重试次数（首次尝试不计），超限判失败
    backoff_rule:    退避规则 fn(attempt, node_id) -> 延迟时间，
                     attempt 为已出错次数（从 1 开始）；
                     缺省为二进制指数退避 2**(attempt-1) 个比特时间
    """

    def __init__(
        self,
        bit_time: float = 1.0,
        interframe_gap: float = 3.0,
        max_retries: int = 3,
        backoff_rule: Callable[[int, str], float] | None = None,
    ) -> None:
        if bit_time <= 0:
            raise ValueError("bit_time 必须为正")
        if interframe_gap < 0:
            raise ValueError("interframe_gap 不能为负")
        if max_retries < 0:
            raise ValueError("max_retries 不能为负")
        self.bit_time = float(bit_time)
        self.interframe_gap = float(interframe_gap)
        self.max_retries = int(max_retries)
        if backoff_rule is None:
            bt = self.bit_time
            backoff_rule = lambda attempt, node_id: (2 ** (attempt - 1)) * bt
        self._backoff_rule = backoff_rule

    def simulate(self, frames: Sequence[Frame]) -> SimulationResult:
        states: list[_State] = []
        for idx, f in enumerate(frames):
            stream, stuff_at = apply_bit_stuffing(list(f.arbitration) + list(f.data))
            arb_stream, _ = apply_bit_stuffing(list(f.arbitration))
            states.append(
                _State(
                    frame=f,
                    frame_id=f.frame_id or f"{f.node_id}#{idx}",
                    stream=stream,
                    stuff_at=stuff_at,
                    arb_end=len(arb_stream),
                    ready=f.ready_time,
                )
            )
        arb_lens = {len(s.frame.arbitration) for s in states}
        if len(arb_lens) > 1:
            raise ValueError("所有帧的仲裁字段（未填充）长度必须一致")

        pending = list(states)
        intervals: list[BusyInterval] = []
        yields: list[YieldEvent] = []
        failures: list[FailureRecord] = []
        bus_free = 0.0
        bt = self.bit_time

        while pending:
            # 新一轮仲裁开始时刻：总线空闲且最早就绪节点已就绪
            t0 = max(bus_free, min(s.ready for s in pending))
            contenders = [s for s in pending if s.ready <= t0 + _EPS]

            active = list(contenders)
            i = 0
            collided = False
            error_end = 0.0
            while True:
                if i >= len(active[0].stream):
                    break  # 所有存活节点发完整帧
                bus_bit = min(s.stream[i] for s in active)  # 显性 0 覆盖 1
                losers = [s for s in active if s.stream[i] != bus_bit]
                if losers:
                    if i < active[0].arb_end:
                        # 仲裁区：发 1 读到 0 者退出本轮，保留原帧
                        for s in losers:
                            yields.append(
                                YieldEvent(
                                    frame_id=s.frame_id,
                                    node_id=s.frame.node_id,
                                    time=t0 + i * bt,
                                    bit_index=i,
                                    round_start=t0,
                                )
                            )
                        active = [s for s in active if s.stream[i] == bus_bit]
                    else:
                        # 数据区发散：仲裁字段相同而载荷不同，按错误处理
                        collided = True
                        error_end = t0 + (i + 1) * bt
                        break
                i += 1

            if collided:
                for s in active:
                    s.attempts += 1
                    intervals.append(
                        BusyInterval(
                            frame_id=s.frame_id,
                            node_id=s.frame.node_id,
                            attempt=s.attempts,
                            start=t0,
                            end=error_end,
                            kind="error",
                        )
                    )
                for s in active:
                    if s.attempts > self.max_retries:
                        failures.append(
                            FailureRecord(
                                frame_id=s.frame_id,
                                node_id=s.frame.node_id,
                                attempts=s.attempts,
                                last_error_time=error_end,
                            )
                        )
                        pending.remove(s)
                    else:
                        s.ready = error_end + float(
                            self._backoff_rule(s.attempts, s.frame.node_id)
                        )
                bus_free = error_end + self.interframe_gap * bt
            else:
                end = t0 + len(active[0].stream) * bt
                for s in active:
                    intervals.append(
                        BusyInterval(
                            frame_id=s.frame_id,
                            node_id=s.frame.node_id,
                            attempt=s.attempts + 1,
                            start=t0,
                            end=end,
                            kind="success",
                            stuff_times=tuple(t0 + k * bt for k in s.stuff_at),
                        )
                    )
                    pending.remove(s)
                bus_free = end + self.interframe_gap * bt

        return SimulationResult(
            intervals=intervals,
            yields=yields,
            failures=failures,
            ready_times={s.frame_id: s.frame.ready_time for s in states},
        )
