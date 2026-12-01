"""本地合成数据生成器（仅用于测试与演示，不访问任何外部资源）。

生成器直接调用 :func:`attribution.geometry.predict_positions` 产出真实
痕迹位置，因此“生成模型”与“核验模型”严格一致；随后可按题面要求注入：

* 位置测量误差（均匀噪声，``Mark.error`` 取误差半径，匹配按闭区间）；
* 窗内漏记（按预测序号指定或按概率丢弃，次数由调用方计入作业预算）；
* 窗内多记（随机/指定的额外痕迹）；
* 每页不同的可观测纵向区间；
* 缺页（保留真实 ``job_index``，或切叠时只保留部分页）。
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Sequence

from .geometry import predict_positions
from .model import DeviceSpec, Mark, PageObservation, Stack


def preset_catalog() -> list[DeviceSpec]:
    """一套带歧义设计的演练设备目录。

    * DEV-A：C=200，双固定相位，真实作业使用 d=300（仅 A 的候选含 300）。
    * DEV-B：C=240，双相位，方向两种都允许，间隔候选与 A 部分重叠。
    * DEV-C：C=150，单相位，短窗单页可与多台设备混淆。
    * DEV-D：与 A 同周长同相位模板，但间隔候选不含 300，用于检验“有限
      候选间隔 + 跨页位移”的分辨力。
    """
    return [
        DeviceSpec(
            device_id="DEV-A",
            drum_circumference=200.0,
            mark_positions=(35.0, 120.0),
            feed_spacings=(297.0, 300.0, 210.0),
            feed_direction=(1,),
            note="主演练设备：双周期浅痕",
        ),
        DeviceSpec(
            device_id="DEV-B",
            drum_circumference=240.0,
            mark_positions=(60.0, 180.0),
            feed_spacings=(297.0, 300.0, 250.0),
            feed_direction=(1, -1),
            note="方向未定的演练设备",
        ),
        DeviceSpec(
            device_id="DEV-C",
            drum_circumference=150.0,
            mark_positions=(40.0,),
            feed_spacings=(210.0, 297.0),
            feed_direction=(1,),
            note="单浅痕设备，单页易混淆",
        ),
        DeviceSpec(
            device_id="DEV-D",
            drum_circumference=200.0,
            mark_positions=(35.0, 120.0),
            feed_spacings=(297.0, 210.0),
            feed_direction=(1,),
            note="与 DEV-A 同滚筒模板但间隔候选不同",
        ),
    ]


@dataclass
class GeneratedJob:
    """一次合成作业及其全部页观测与真实参数。"""

    device: DeviceSpec
    direction: int
    spacing: float
    phase: float
    pages: list[PageObservation]

    def stack(self, stack_id: str, page_ids: list[str] | None = None) -> Stack:
        """按 page_id（或给定顺序）从作业页中取页组成一叠。"""
        by_id = {p.page_id: p for p in self.pages}
        if page_ids is None:
            pages = list(self.pages)
        else:
            pages = [by_id[pid] for pid in page_ids]
        return Stack(stack_id=stack_id, pages=tuple(pages))


def simulate_page(
    device: DeviceSpec,
    *,
    direction: int,
    spacing: float,
    phase: float,
    page_index: int,
    interval: tuple[float, float],
    noise: float = 0.0,
    error: float | None = None,
    rng: random.Random | None = None,
    missing_pred_indexes: set[int] | frozenset[int] | tuple[int, ...] = (),
    extra_positions: Sequence[float] | None = None,
    extra_error: float = 0.0,
    page_id: str | None = None,
) -> PageObservation:
    """生成单页观测。

    Args:
        noise: 每条真实痕迹叠加的均匀噪声幅度 ``u∈[-noise, noise]``。
        error: 写入 ``Mark.error`` 的误差半径；默认取 ``noise``（无噪声时
            为 0）。调用方也可显式给更大的半径模拟保守记录误差。
        missing_pred_indexes: 按 ``predict_positions`` 返回顺序指定漏记的
            预测痕迹下标。
        extra_positions: 窗内额外多记痕迹的位置列表。
        extra_error: 多记痕迹的误差半径。
    """
    rng = rng or random.Random(0)
    preds = predict_positions(
        circumference=device.drum_circumference,
        mark_phases=device.mark_positions,
        direction=direction,
        spacing=spacing,
        phase=phase,
        page_index=page_index,
        interval=interval,
    )
    missing = set(missing_pred_indexes)
    mark_error = float(noise if error is None else error)
    marks: list[Mark] = []
    for idx, pred in enumerate(preds):
        if idx in missing:
            continue
        y = pred.position
        if noise:
            y = y + rng.uniform(-noise, noise)
        marks.append(Mark(position=y, error=mark_error))
    for pos in extra_positions or ():
        marks.append(Mark(position=float(pos), error=float(extra_error)))
    marks.sort(key=lambda m: m.position)
    return PageObservation(
        page_id=page_id or f"page-k{page_index}",
        interval=(float(interval[0]), float(interval[1])),
        marks=tuple(marks),
        job_index=int(page_index),
    )


def generate_job(
    device: DeviceSpec,
    *,
    direction: int = 1,
    spacing: float | None = None,
    phase: float = 0.0,
    page_count: int = 4,
    intervals: Sequence[tuple[float, float]] | None = None,
    default_interval: tuple[float, float] = (0.0, 297.0),
    noise: float = 0.0,
    error: float | None = None,
    seed: int = 20261202,
    miss_probability: float = 0.0,
    extra_count: int = 0,
    extra_error: float = 0.0,
) -> GeneratedJob:
    """生成一个完整连续作业的全部页（每页带真实 ``job_index``）。

    漏记按页内预测序号随机抽取（固定种子，确定性）；多记位置在各页窗口
    内均匀随机。返回的 :class:`GeneratedJob` 可直接切分为两叠。
    """
    if spacing is None:
        spacing = device.feed_spacings[0]
    rng = random.Random(seed)
    pages: list[PageObservation] = []
    for k in range(page_count):
        interval = intervals[k] if intervals is not None else default_interval
        preds = predict_positions(
            circumference=device.drum_circumference,
            mark_phases=device.mark_positions,
            direction=direction,
            spacing=spacing,
            phase=phase,
            page_index=k,
            interval=interval,
        )
        missing: set[int] = set()
        for idx in range(len(preds)):
            if miss_probability and rng.random() < miss_probability:
                missing.add(idx)
        extras: list[float] = []
        for _ in range(extra_count):
            lo, hi = interval
            extras.append(rng.uniform(lo + 1.0, hi - 1.0))
        page = simulate_page(
            device,
            direction=direction,
            spacing=spacing,
            phase=phase,
            page_index=k,
            interval=interval,
            noise=noise,
            error=error,
            rng=rng,
            missing_pred_indexes=missing,
            extra_positions=extras,
            extra_error=extra_error,
            page_id=f"job-page-{k:02d}",
        )
        pages.append(page)
    return GeneratedJob(
        device=device,
        direction=direction,
        spacing=spacing,
        phase=phase % device.drum_circumference,
        pages=pages,
    )


def strip_job_index(stack: Stack) -> Stack:
    """返回去掉全部 ``job_index`` 的同内容纸叠，模拟只给栈内顺序的证据。"""
    return Stack(
        stack_id=stack.stack_id,
        pages=tuple(PageObservation(
            page_id=p.page_id,
            interval=p.interval,
            marks=p.marks,
            job_index=None,
        ) for p in stack.pages),
    )


def split_two_stacks(
    job: GeneratedJob,
    first_count: int,
    *,
    drop_page_indexes: set[int] | None = None,
    stack_a_id: str = "STACK-A",
    stack_b_id: str = "STACK-B",
) -> tuple[Stack, Stack]:
    """把作业页按前 ``first_count`` 页切为 A 叠、其余为 B 叠。

    ``drop_page_indexes`` 给出要从证据中抽走的真实页序号（缺页）；保留页
    仍带真实 ``job_index``，核验时按连续页步轴处理缺页。
    """
    drop = drop_page_indexes or set()
    kept = [p for p in job.pages if p.job_index is not None and p.job_index not in drop]
    a_pages = [p for p in kept if p.job_index < first_count]
    b_pages = [p for p in kept if p.job_index >= first_count]
    return Stack(stack_a_id, tuple(a_pages)), Stack(stack_b_id, tuple(b_pages))
