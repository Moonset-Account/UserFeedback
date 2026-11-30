"""低功耗链路测试台接收窗口分析模块。

模型约定
--------
时间为离散整数时隙 ``t = 0, 1, ..., T-1``（``T = session_slots``）。

* 发送端按 ``tx_bands`` 周期发送，时隙 ``t`` 的发送频段为
  ``tx_bands[t % len(tx_bands)]``。
* 接收端按 ``rx_bands`` 周期监听，表项为频段号或 ``None``（睡眠）。
  接收端在时隙 ``t`` 使用的表项下标为 ``(t + phase) % len(rx_bands)``，
  其中 ``phase`` 为接收端相对发送端的相位。
* 初始相位 ``phase0 ∈ [-max_initial_phase, +max_initial_phase]``。
* 超帧边界为 ``t = F, 2F, ...``（``F = superframe_slots`` 且 ``t < T``）。
  每个边界可选择相位微调 ``δ``，``|δ| <= max_adjust_per_frame``，
  微调自边界时隙（含）起生效；整次会话累计 ``Σ|δ| <= drift_budget``
  （总漂移预算，因此不能每一帧都独立取最坏偏移）。
* 发送端换频静默：若发送频段在时隙 ``u`` 相对上一时隙发生变化（发送表
  按双向周期延拓判定，含环绕点），则时隙 ``u .. u+S-1`` 静默
  （``S = switch_silence``），静默时隙无有效发送。
* 时隙 ``t`` 成功接收当且仅当：接收端清醒、发送端未静默、且两端频段
  一致；该时隙的接收频段即匹配频段。
* 前导符需要 ``K = preamble_slots`` 个连续成功接收时隙。接收跨越任一
  周期末尾仍可连续累计；接收频段发生变化（换频）、监听睡眠、发送静默
  或频段失配都会中断累计（计数清零）。
* 首次完整接收时刻 = 连续计数首次达到 ``K`` 的时隙下标（0 起）。

:func:`analyze_session` 在所有允许轨迹（初始相位 + 逐边界微调，受总漂移
预算约束）上求最晚的首次完整接收时刻；若存在一直错过的轨迹，则报告
``missed`` 并给出该轨迹的逐帧相位见证（:class:`PhaseWitness`）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

__all__ = [
    "LinkConfig",
    "AnalysisResult",
    "PhaseWitness",
    "STATUS_COMPLETED",
    "STATUS_MISSED",
    "boundary_slots",
    "tx_band_at",
    "tx_band_changes_at",
    "is_tx_silent",
    "rx_band_at",
    "reception_band_at",
    "simulate_trajectory",
    "analyze_session",
]

STATUS_COMPLETED = "completed"
STATUS_MISSED = "missed"


def _require_int(name: str, value: object, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数，得到 {value!r}")
    if value < minimum:
        raise ValueError(f"{name} 必须 >= {minimum}，得到 {value}")
    return value


@dataclass(frozen=True)
class LinkConfig:
    """一次会话的链路窗口配置。

    属性
    ----
    tx_bands: 发送端逐时隙频段表（周期重复），元素为 int。
    rx_bands: 接收端逐时隙监听表（周期重复），元素为 int 或 None（睡眠）。
    max_initial_phase: 允许的初始相位差 Δ，初始相位 ∈ [-Δ, Δ]。
    switch_silence: 发送端换频后的静默时隙数 S（含换频时隙本身）。
    preamble_slots: 连续接收前导符所需时隙数 K。
    superframe_slots: 超帧长度 F（时隙），边界处允许相位微调。
    max_adjust_per_frame: 每个超帧边界允许的相位微调幅度上限 m。
    drift_budget: 整次会话相位微调的总漂移预算 B（Σ|δ| 上限）。
    session_slots: 会话长度 T（时隙）。
    """

    tx_bands: Tuple[int, ...]
    rx_bands: Tuple[Optional[int], ...]
    max_initial_phase: int = 0
    switch_silence: int = 0
    preamble_slots: int = 1
    superframe_slots: int = 1
    max_adjust_per_frame: int = 0
    drift_budget: int = 0
    session_slots: int = 1

    def __post_init__(self) -> None:
        tx = tuple(self.tx_bands)
        rx = tuple(self.rx_bands)
        object.__setattr__(self, "tx_bands", tx)
        object.__setattr__(self, "rx_bands", rx)
        if len(tx) == 0:
            raise ValueError("tx_bands 不能为空")
        if len(rx) == 0:
            raise ValueError("rx_bands 不能为空")
        for b in tx:
            if isinstance(b, bool) or not isinstance(b, int):
                raise ValueError(f"tx_bands 元素必须是 int，得到 {b!r}")
        for b in rx:
            if b is not None and (isinstance(b, bool) or not isinstance(b, int)):
                raise ValueError(f"rx_bands 元素必须是 int 或 None，得到 {b!r}")
        _require_int("max_initial_phase", self.max_initial_phase, 0)
        _require_int("switch_silence", self.switch_silence, 0)
        _require_int("preamble_slots", self.preamble_slots, 1)
        _require_int("superframe_slots", self.superframe_slots, 1)
        _require_int("max_adjust_per_frame", self.max_adjust_per_frame, 0)
        _require_int("drift_budget", self.drift_budget, 0)
        _require_int("session_slots", self.session_slots, 1)


@dataclass(frozen=True)
class PhaseWitness:
    """一条一直错过完整接收的轨迹的逐帧相位见证。

    initial_phase: 初始相位 φ0。
    adjustments: 每个超帧边界（见 :func:`boundary_slots`）选用的微调 δ。
    frame_phases: 每个超帧内实际使用的累计相位（长度 = ceil(T/F)）。
    """

    initial_phase: int
    adjustments: Tuple[int, ...]
    frame_phases: Tuple[int, ...]


@dataclass(frozen=True)
class AnalysisResult:
    """分析结果。

    status: ``STATUS_COMPLETED``（所有允许轨迹都完成了首次完整接收）或
        ``STATUS_MISSED``（存在一直错过的轨迹）。
    latest_completion_slot: status 为 completed 时，所有允许轨迹中最晚的
        首次完整接收时隙下标（0 起）；missed 时为 None。
    witness: status 为 missed 时给出一条一直错过轨迹的逐帧相位见证，
        否则为 None。
    """

    status: str
    latest_completion_slot: Optional[int]
    witness: Optional[PhaseWitness]


def boundary_slots(cfg: LinkConfig) -> list[int]:
    """返回会话内的超帧边界时隙列表（t = F, 2F, ..., 且 t < T）。"""
    return list(range(cfg.superframe_slots, cfg.session_slots, cfg.superframe_slots))


def tx_band_at(cfg: LinkConfig, t: int) -> int:
    """时隙 t 的发送频段（发送表周期重复）。"""
    return cfg.tx_bands[t % len(cfg.tx_bands)]


def tx_band_changes_at(cfg: LinkConfig, u: int) -> bool:
    """发送频段是否在时隙 u 相对上一时隙发生变化（双向周期延拓判定）。"""
    p = len(cfg.tx_bands)
    return cfg.tx_bands[u % p] != cfg.tx_bands[(u - 1) % p]


def is_tx_silent(cfg: LinkConfig, t: int) -> bool:
    """时隙 t 发送端是否处于换频静默期（换频时隙起共 S 个时隙）。"""
    s = cfg.switch_silence
    if s <= 0:
        return False
    return any(tx_band_changes_at(cfg, t - d) for d in range(s))


def rx_band_at(cfg: LinkConfig, t: int, phase: int) -> Optional[int]:
    """时隙 t、相位 phase 下接收端监听的频段；None 表示睡眠。"""
    q = len(cfg.rx_bands)
    return cfg.rx_bands[(t + phase) % q]


def reception_band_at(cfg: LinkConfig, t: int, phase: int) -> Optional[int]:
    """时隙 t 若能成功接收则返回接收频段，否则返回 None。

    成功接收条件：接收端清醒、发送端未静默、两端频段一致。
    """
    rb = rx_band_at(cfg, t, phase)
    if rb is None:
        return None
    if is_tx_silent(cfg, t):
        return None
    if rb != tx_band_at(cfg, t):
        return None
    return rb


def simulate_trajectory(
    cfg: LinkConfig,
    initial_phase: int,
    adjustments: Sequence[int] = (),
) -> Optional[int]:
    """模拟一条给定轨迹，返回首次完整接收时隙下标；一直错过则返回 None。

    adjustments 与 :func:`boundary_slots` 一一对应，为每个超帧边界选用的
    相位微调 δ（自边界时隙起生效）。本函数不校验轨迹是否满足微调幅度与
    总漂移预算约束，仅按给定轨迹模拟。
    """
    bounds = boundary_slots(cfg)
    if len(adjustments) != len(bounds):
        raise ValueError(
            f"adjustments 长度 {len(adjustments)} 与超帧边界数 {len(bounds)} 不一致"
        )
    bound_set = set(bounds)
    adj_iter = iter(adjustments)
    phase = initial_phase
    streak = 0
    streak_band: Optional[int] = None
    for t in range(cfg.session_slots):
        if t in bound_set:
            phase += next(adj_iter)
        band = reception_band_at(cfg, t, phase)
        if band is None:
            streak = 0
            streak_band = None
        else:
            streak = streak + 1 if streak_band == band else 1
            streak_band = band
            if streak >= cfg.preamble_slots:
                return t
    return None


def _reconstruct_witness(
    cfg: LinkConfig,
    parent: dict,
    final_key: tuple,
) -> PhaseWitness:
    """由父指针回溯一条存活轨迹，生成逐帧相位见证。"""
    deltas: dict[int, int] = {}
    key = final_key
    while True:
        entry = parent[key]
        if entry is None:
            root_state = key[1]
            break
        prev_key, delta = entry
        if delta is not None:
            deltas[key[0]] = delta
        key = prev_key
    initial_phase = root_state[0]
    bounds = boundary_slots(cfg)
    adjustments = tuple(deltas.get(t, 0) for t in bounds)
    num_frames = (cfg.session_slots + cfg.superframe_slots - 1) // cfg.superframe_slots
    adj_by_bound = dict(zip(bounds, adjustments))
    frame_phases = []
    phase = initial_phase
    for i in range(num_frames):
        if i > 0:
            phase += adj_by_bound.get(i * cfg.superframe_slots, 0)
        frame_phases.append(phase)
    return PhaseWitness(
        initial_phase=initial_phase,
        adjustments=adjustments,
        frame_phases=tuple(frame_phases),
    )


def analyze_session(cfg: LinkConfig) -> AnalysisResult:
    """分析给定会话，求所有允许轨迹中最晚的首次完整接收时刻。

    在所有允许轨迹（初始相位 ∈ [-Δ, Δ]，每个超帧边界微调 |δ| ≤ m 且
    整次会话 Σ|δ| ≤ B）上做状态动态规划：状态为
    ``(当前相位, 已耗漂移预算, 当前连收计数, 当前连收频段)``，
    仅保留尚未收齐前导符的轨迹。若会话结束时仍有未完成的轨迹，
    返回 missed 及其中一条轨迹的逐帧相位见证；否则返回所有轨迹中
    最晚的首次完整接收时隙。
    """
    k_need = cfg.preamble_slots
    total = cfg.session_slots
    per_frame = cfg.max_adjust_per_frame
    budget = cfg.drift_budget
    bounds = set(boundary_slots(cfg))

    # state = (phase, budget_used, streak, streak_band)；streak_band 为 None 当且仅当 streak == 0
    alive: dict[tuple, bool] = {}
    parent: dict[tuple, Optional[tuple]] = {}
    for phi0 in range(-cfg.max_initial_phase, cfg.max_initial_phase + 1):
        state = (phi0, 0, 0, None)
        alive[state] = True
        parent[(0, state)] = None

    latest: Optional[int] = None
    for t in range(total):
        if t in bounds:
            # 超帧边界：在剩余预算内展开所有允许的微调（含 δ=0）
            expanded: dict[tuple, bool] = {}
            for phase, used, streak, band in alive:
                limit = min(per_frame, budget - used)
                for delta in range(-limit, limit + 1):
                    ns = (phase + delta, used + abs(delta), streak, band)
                    if ns not in expanded:
                        expanded[ns] = True
                        key = (t, ns)
                        if key not in parent:
                            parent[key] = ((t, (phase, used, streak, band)), delta)
            alive = expanded

        nxt: dict[tuple, bool] = {}
        for phase, used, streak, band in alive:
            recv = reception_band_at(cfg, t, phase)
            if recv is None:
                ns = (phase, used, 0, None)
            else:
                ns_streak = streak + 1 if band == recv else 1
                if ns_streak >= k_need:
                    if latest is None or t > latest:
                        latest = t
                    continue  # 该轨迹已完成首次完整接收，不再存活
                ns = (phase, used, ns_streak, recv)
            if ns not in nxt:
                nxt[ns] = True
                parent[(t + 1, ns)] = ((t, (phase, used, streak, band)), None)
        alive = nxt
        if not alive:
            break  # 所有轨迹均已完成

    if alive:
        final_state = next(iter(alive))
        witness = _reconstruct_witness(cfg, parent, (total, final_state))
        return AnalysisResult(status=STATUS_MISSED, latest_completion_slot=None, witness=witness)
    return AnalysisResult(status=STATUS_COMPLETED, latest_completion_slot=latest, witness=None)
