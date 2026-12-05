"""频率对齐与剪接复核的核心实现。

建模
----

设录音（观测）长度为 ``n`` 秒，基准站记录长度为 ``m`` 秒，秒序号均为整数。

* 偏置约定：``bias = 观测值 - 基准值``，即全段固定的设备频率偏置。
* 第 ``i`` 个观测点与基准秒 ``t`` 配对时，要求存在某个偏置 ``b`` 使

  ``|obs[i] - (ref[t] + b)| <= tolerance``

  等价地，偏置必须落在闭区间
  ``[obs[i] - ref[t] - tolerance, obs[i] - ref[t] + tolerance]`` 内，
  即 :func:`pair_interval` 返回的 ``[lo, hi]``。
* 一个候选可行，当且仅当它覆盖的所有有效配对（双方均非空）的偏置
  区间交集非空。任一配对的任一侧为 ``None`` 时该秒不提供约束。
* 未剪接：观测秒 ``i`` 映射到基准秒 ``start + i``（每秒同进）。
* 一次剪接：剪接位于观测秒 ``k`` 之前（``1 <= k < n``），剪接前
  映射 ``start + i``（``i < k``），剪接后跳过 ``gap`` 个基准秒，
  映射 ``start + i + gap``（``i >= k``），``gap`` 取自
  ``[min_gap, max_gap]`` 的闭区间整数。
* 平坦片段下可行候选不止一个时，模块保留全部候选与其偏置区间，
  不做唯一性裁决。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

# 浮点比较的内部容差，仅用于抵消交集上下界的舍入误差。
_NUM_EPS = 1e-12


@dataclass(frozen=True)
class AlignmentCandidate:
    """一个可以解释全部观测的对齐候选。

    属性
    ----
    start:
        录音第 0 秒对应的基准秒序号。
    end:
        录音最后一秒实际映射到的基准秒序号（含剪接跳过的秒数）。
    splice_index:
        剪接后第一个观测秒的索引（0 <= splice_index < n）；
        ``None`` 表示未剪接。
    skipped_seconds:
        剪接跳过的基准秒数；未剪接时为 0。
    splice_ref_second:
        剪接发生位置（剪接前最后一个基准秒之后、剪接后首个基准秒
        之前的分界），以剪接后首个基准秒序号表示；未剪接时为 ``None``。
    bias_low, bias_high:
        能同时满足全部有效配对的公共偏置闭区间
        ``[bias_low, bias_high]``（约定 bias = 观测 - 基准）。
        没有任何有效配对时为 ``(-inf, inf)``。
    """

    start: int
    end: int
    splice_index: Optional[int]
    skipped_seconds: int
    splice_ref_second: Optional[int]
    bias_low: float
    bias_high: float

    @property
    def is_spliced(self) -> bool:
        """该候选是否包含一次剪接。"""
        return self.splice_index is not None

    @property
    def bias_interval(self) -> Tuple[float, float]:
        """返回 ``(bias_low, bias_high)`` 闭区间。"""
        return (self.bias_low, self.bias_high)


def pair_interval(
    observed: Optional[float],
    reference: Optional[float],
    tolerance: float,
) -> Optional[Tuple[float, float]]:
    """单个配对对偏置（观测 - 基准）施加的可行闭区间。

    任一侧为缺测（``None``）时返回 ``None``，表示该秒不提供约束。
    """
    if observed is None or reference is None:
        return None
    center = observed - reference
    return (center - tolerance, center + tolerance)


def _intersect(
    acc: Tuple[float, float],
    interval: Tuple[float, float],
) -> Tuple[float, float]:
    """求两个闭区间的交集。"""
    lo = max(acc[0], interval[0])
    hi = min(acc[1], interval[1])
    return (lo, hi)


def _feasible(interval: Tuple[float, float]) -> bool:
    return interval[0] <= interval[1] + _NUM_EPS


def find_alignments(
    observed: Sequence[Optional[float]],
    reference: Sequence[Optional[float]],
    tolerance: float,
    min_gap: int = 0,
    max_gap: int = 0,
) -> list[AlignmentCandidate]:
    """枚举所有能解释观测的起点、剪接位置与公共偏置区间。

    参数
    ----
    observed:
        录音逐秒频率，长度为 n；缺测秒用 ``None``。
    reference:
        基准站逐秒频率，长度为 m；缺测秒用 ``None``。
    tolerance:
        逐点读数的非负误差半径（与频率同量纲），配对条件为
        ``|obs - (ref + bias)| <= tolerance``。
    min_gap, max_gap:
        剪接允许跳过的基准秒数闭区间。默认均为 0，即只评估未剪接
        对齐；传入 ``max_gap >= 1``（且 ``min_gap >= 1``）后才会
        枚举剪接候选，避免与未剪接候选重复。

    返回
    ----
    按 ``(start, splice_index, skipped_seconds)`` 排序的候选列表。
    每个候选携带可同时解释其前后两段（若有剪接）的同一偏置区间。
    证据不足（如平坦片段、缺测）导致的多义全部保留。

    异常
    ----
    ValueError: 输入为空、误差为负或剪接区间非法。
    """
    if not isinstance(observed, Sequence) or not isinstance(reference, Sequence):
        raise ValueError("observed 与 reference 必须为序列")
    n = len(observed)
    m = len(reference)
    if n == 0:
        raise ValueError("observed 不能为空")
    if m == 0:
        raise ValueError("reference 不能为空")
    if tolerance < 0:
        raise ValueError("tolerance 必须非负")
    if min_gap < 0 or max_gap < min_gap:
        raise ValueError("剪接秒数区间必须满足 0 <= min_gap <= max_gap")

    candidates: list[AlignmentCandidate] = []

    # ---- 未剪接：obs[i] -> ref[start + i] ----
    for start in range(0, m - n + 1):
        acc: Tuple[float, float] = (float("-inf"), float("inf"))
        ok = True
        for i in range(n):
            interval = pair_interval(observed[i], reference[start + i], tolerance)
            if interval is None:
                continue
            acc = _intersect(acc, interval)
            if not _feasible(acc):
                ok = False
                break
        if ok:
            candidates.append(
                AlignmentCandidate(
                    start=start,
                    end=start + n - 1,
                    splice_index=None,
                    skipped_seconds=0,
                    splice_ref_second=None,
                    bias_low=acc[0],
                    bias_high=acc[1],
                )
            )

    # ---- 一次剪接：obs[i] -> ref[start+i] (i<k), ref[start+i+gap] (i>=k) ----
    if max_gap >= 1:
        # 剪接后段至少需要一个基准秒：start + (n-1) + gap <= m-1
        max_start = m - n - min_gap
        # 前缀/后缀数组在 (start,gap) 组合间复用，避免重复分配。
        prefix: list[Tuple[float, float]] = [
            (float("-inf"), float("inf")) for _ in range(n)
        ]
        suffix: list[Tuple[float, float]] = [
            (float("-inf"), float("inf")) for _ in range(n)
        ]
        unconstrained: Tuple[float, float] = (float("-inf"), float("inf"))
        for start in range(0, max_start + 1):
            gap_upper = min(max_gap, m - n - start)
            if gap_upper < min_gap:
                continue

            # 前缀只依赖 start（与 gap 无关），每个起点计算一次并复用。
            # prefix[k] 覆盖 i = 0..k-1 的约束；
            # prefix[0] 为无约束的 (-inf, inf)。
            prefix[0] = unconstrained
            prefix_feasible = True
            for i in range(n - 1):
                if not prefix_feasible:
                    prefix[i + 1] = prefix[i]
                    continue
                interval = pair_interval(
                    observed[i], reference[start + i], tolerance
                )
                if interval is None:
                    prefix[i + 1] = prefix[i]
                else:
                    new_acc = _intersect(prefix[i], interval)
                    prefix[i + 1] = new_acc
                    if not _feasible(new_acc):
                        prefix_feasible = False

            for gap in range(min_gap, gap_upper + 1):
                # 后缀交集：suffix[k] 覆盖 i = k..n-1 的约束。
                # 先单独放置最后一个观测点，再向前递推，避免漏掉
                # 剪接后第一个观测点 i = k 自身的约束。
                suffix[n - 1] = unconstrained
                suffix_feasible = True
                last_interval = pair_interval(
                    observed[n - 1],
                    reference[start + (n - 1) + gap],
                    tolerance,
                )
                if last_interval is not None:
                    suffix[n - 1] = last_interval
                    if not _feasible(suffix[n - 1]):
                        suffix_feasible = False
                for i in range(n - 2, 0, -1):
                    if not suffix_feasible:
                        suffix[i] = suffix[i + 1]
                        continue
                    interval = pair_interval(
                        observed[i], reference[start + i + gap], tolerance
                    )
                    if interval is None:
                        suffix[i] = suffix[i + 1]
                    else:
                        new_acc = _intersect(suffix[i + 1], interval)
                        suffix[i] = new_acc
                        if not _feasible(new_acc):
                            suffix_feasible = False

                for k in range(1, n):
                    common = _intersect(prefix[k], suffix[k])
                    if _feasible(common):
                        candidates.append(
                            AlignmentCandidate(
                                start=start,
                                end=start + (n - 1) + gap,
                                splice_index=k,
                                skipped_seconds=gap,
                                splice_ref_second=start + k + gap,
                                bias_low=common[0],
                                bias_high=common[1],
                            )
                        )

    candidates.sort(
        key=lambda c: (
            c.start,
            c.splice_index if c.splice_index is not None else -1,
            c.skipped_seconds,
        )
    )
    return candidates
