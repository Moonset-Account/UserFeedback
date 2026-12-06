"""本地合成数据生成器：仅用于离线功能验证与演示。

所有数据都由本模块按题面模型（整数 µs 周期 + 循环连续亮拍块 +
每段独立相位 + 可选遮挡）确定性生成，不接触任何真实设备或网络。
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .model import BeatBounds, Case, PeriodRange, Segment
from .engine import predict_label

__all__ = [
    "GeneratedClip",
    "generate_clip",
    "generate_case",
    "narrative_same_device_case",
    "narrative_alias_case",
    "narrative_mismatch_case",
]


@dataclass
class GeneratedClip:
    segment: Segment
    true_period: int
    true_beats: int
    true_phase: int


def generate_clip(
    name: str,
    *,
    period: int,
    beats: int,
    phase: int | None = None,
    n_rows: int = 120,
    span_periods: float = 6.0,
    time_start: int = 0,
    jitter_us: int = 0,
    occlusion_rate: float = 0.0,
    occlusion_flip_label: bool = False,
    seed: int = 0,
    role: str = "segment",
    time_mode: str = "stratified",
) -> GeneratedClip:
    """按真实 (P,k,phase) 生成一段合成逐行观测。

    time_mode:
        * ``stratified``：在 ``span_periods`` 个周期内分层取点 + 抖动，
          余数覆盖较均匀（适合验证唯一恢复）；
        * ``grid``：近似等间隔行时刻（模拟逐行扫描）；
        * ``window``：所有时刻集中在一个很短的时间窗内（制造周期别名）。
    """
    rng = random.Random(seed)
    if phase is None:
        phase = rng.randrange(period)
    phase %= period
    span_us = int(period * span_periods)

    times: list[int] = []
    if time_mode == "stratified":
        for i in range(n_rows):
            base = time_start + int(span_us * (i + rng.random()) / n_rows)
            times.append(base + rng.randint(-jitter_us, jitter_us))
    elif time_mode == "grid":
        step = max(1, span_us // max(1, n_rows - 1))
        for i in range(n_rows):
            times.append(time_start + i * step + rng.randint(-jitter_us, jitter_us))
    elif time_mode == "window":
        # 集中在长度约 1.5 个周期的窗口；偏移由 time_start 控制
        width = max(1, int(period * 1.5))
        for i in range(n_rows):
            times.append(time_start + rng.randrange(width))
    else:
        raise ValueError(f"未知 time_mode={time_mode!r}")

    labels: list[bool] = []
    occluded: list[bool] = []
    for t in times:
        true_label = predict_label(t, period, beats, phase)
        is_occ = rng.random() < occlusion_rate
        if is_occ and occlusion_flip_label:
            # 遮挡行上的“观测”可以是任意值，因为它不参与判定
            labels.append(not true_label)
        else:
            labels.append(true_label)
        occluded.append(is_occ)

    segment = Segment.from_arrays(
        name=name,
        times=times,
        labels=labels,
        occluded=occluded,
        role=role,
    )
    return GeneratedClip(
        segment=segment,
        true_period=period,
        true_beats=beats,
        true_phase=phase,
    )


def generate_case(
    *,
    period_range: tuple[int, int],
    period: int,
    beats: int,
    n_rows: int = 120,
    span_periods: float = 6.0,
    occlusion_rate: float = 0.0,
    seed: int = 1,
    beat_range: tuple[int, int | None] | None = None,
    wrap_phases: bool = True,
) -> tuple[Case, list[GeneratedClip]]:
    """生成“两段屏摄 + 标定片”同源合成案件，三段相位互相独立。"""
    rng = random.Random(seed)
    clips: list[GeneratedClip] = []
    specs = [
        ("segment_a", "segment", 101),
        ("segment_b", "segment", 202),
        ("calibration", "calibration", 303),
    ]
    segments: list[Segment] = []
    calibration: Segment | None = None
    for name, role, clip_seed in specs:
        if wrap_phases:
            # 特意让起相靠近周期末端，使亮区跨过周期零点
            phase = (period - rng.randint(1, max(1, beats // 2))) % period
        else:
            phase = rng.randrange(period)
        clip = generate_clip(
            name,
            period=period,
            beats=beats,
            phase=phase,
            n_rows=n_rows,
            span_periods=span_periods,
            occlusion_rate=occlusion_rate,
            seed=clip_seed + seed,
            role=role,
        )
        clips.append(clip)
        if role == "calibration":
            calibration = clip.segment
        else:
            segments.append(clip.segment)

    bounds = BeatBounds()
    if beat_range is not None:
        bounds = BeatBounds(beat_range[0], beat_range[1])
    case = Case(
        name="synthetic_same_device",
        period_range=PeriodRange(period_range[0], period_range[1]),
        segments=segments,
        calibration=calibration,
        beat_bounds=bounds,
    )
    return case, clips


def narrative_same_device_case() -> tuple[Case, list[GeneratedClip]]:
    """演示用正常场景：P=16667µs（约 60Hz 量级），k=4200 拍，亮区跨零。

    候选窗取真实周期附近的聚焦区间（实验室给出的候选周期范围通常围绕
    标称频率）；数据较稀疏，因此仍会报出一批观测等价的邻近候选——
    这正是题面要求“全量报告 + 别名分组、不凭最小残差单选”的场景。
    """
    return generate_case(
        period_range=(16640, 16690),
        period=16667,
        beats=4200,
        n_rows=260,
        span_periods=8.0,
        occlusion_rate=0.06,
        seed=20261207,
        wrap_phases=True,
    )


def narrative_alias_case() -> Case:
    """边界/交错场景：局部时间窗内的明暗序列使 P=10 与 P=20 等周期等价。

    手工构造的关键行（未遮挡）：
        t = [8, 9, 10, 11, 12] -> 亮 亮 亮 暗 暗
    * P=10, k=3, 起点 s=8：亮窗口 {8,9,0}（跨过 10 的周期零点）；
    * P=20, k=3, 起点 s=8：亮窗口 {8,9,10}。
    两段屏摄与标定片使用同一局部模式（时间原点各自平移不影响结论，
    这里直接复用同一组时刻以保证可手算核对）。
    """
    times = [8, 9, 10, 11, 12]
    labels = [True, True, True, False, False]
    segments = [
        Segment.from_arrays("clip_a", times, labels, role="segment"),
        Segment.from_arrays("clip_b", times, labels, role="segment"),
    ]
    calibration = Segment.from_arrays(
        "calibration", times, labels, role="calibration"
    )
    return Case(
        name="synthetic_period_alias",
        period_range=PeriodRange(8, 24),
        segments=segments,
        calibration=calibration,
    )


def narrative_mismatch_case() -> Case:
    """反例场景：A 与标定片来自 P=12，B 来自 P=13，数据足够密以排除公共解。"""
    clip_a = generate_clip(
        "clip_a", period=12, beats=4, phase=10, n_rows=90,
        span_periods=9.0, seed=11, time_mode="stratified",
    )
    clip_cal = generate_clip(
        "calibration", period=12, beats=4, phase=3, n_rows=90,
        span_periods=9.0, seed=22, time_mode="stratified", role="calibration",
    )
    clip_b = generate_clip(
        "clip_b", period=13, beats=5, phase=7, n_rows=90,
        span_periods=9.0, seed=33, time_mode="stratified",
    )
    return Case(
        name="synthetic_mismatch",
        period_range=PeriodRange(10, 15),
        segments=[clip_a.segment, clip_b.segment],
        calibration=clip_cal.segment,
    )
