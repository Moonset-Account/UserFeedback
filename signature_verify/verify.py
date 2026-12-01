"""整次签认比对的主流程。

流程：

1. 校验输入（模板、采样、先写笔划对、候选变换、登记阈值）。
2. 对每个候选旋转平移变换（整次签名共选一次，逐变换独立评估）：
   变换所有采样点，与每支模板笔做
   :mod:`~signature_verify.alignment` 的瓶颈对齐，得到代价矩阵；
3. 在 :mod:`~signature_verify.matching` 中按先写约束求最优笔划双射；
4. 各变换的结果按 ``(最大瓶颈, 距离和之和, 模板笔序键)`` 字典序比较，
   取最优变换与其对应；
5. 用登记阈值（平方距离口径）在最终选中的变换下逐笔判定是否超限
   （严格小于才算通过），并附带"每支笔单独最适合哪个变换"的诊断，
   以便说明两笔各自可过、却需要相反旋转时究竟在哪一笔超限。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .alignment import align_stroke
from .geometry import Point, Transform
from .matching import find_best_correspondence


@dataclass(frozen=True)
class StrokeMatch:
    """单支模板笔的对应与判定。"""

    template_index: int
    sample_index: int
    bottleneck: float
    sum_sq: float
    point_pairs: tuple[tuple[int, int], ...]
    passed: bool


@dataclass(frozen=True)
class VerificationResult:
    """整次签认结果。

    采样不完整或无法对应时 ``accepted`` 与 ``below_threshold`` 均为
    ``False``，原因写在 ``reason`` 中。
    """

    accepted: bool
    below_threshold: bool
    reason: str = ""
    transform: Transform | None = None
    correspondence: tuple[StrokeMatch, ...] = field(default_factory=tuple)
    overall_bottleneck: float | None = None
    total_sum_sq: float | None = None
    failed_template_indices: tuple[int, ...] = field(default_factory=tuple)
    # 诊断：模板笔 i 在哪个变换下单独能取得最小瓶颈，以及该瓶颈值。
    solo_best: dict[int, tuple[Transform, float]] = field(default_factory=dict)


def _normalize_strokes(strokes, label: str) -> tuple[tuple[Point, ...], ...]:
    normalized: list[tuple[Point, ...]] = []
    for idx, stroke in enumerate(strokes):
        if not stroke:
            raise ValueError(f"{label} 的第 {idx} 笔为空点列")
        normalized.append(tuple(Point.coerce(p) for p in stroke))
    if not normalized:
        raise ValueError(f"{label} 至少需要一笔")
    return tuple(normalized)


def verify_signature(
    template_strokes,
    sample_strokes,
    transforms,
    threshold_sq: float,
    precedence_pairs=(),
) -> VerificationResult:
    """执行整次签认比对。

    参数:
        template_strokes: 授权模板的带序点列，笔划的书写顺序即列表顺序。
        sample_strokes: 实际采样还原出的点列（可先经
            :func:`~signature_verify.reassembly.reassemble` 得到）。
        transforms: 允许的旋转+平移候选集合，整次签名只能共选其中一个。
        threshold_sq: 登记阈值，平方距离口径；单笔瓶颈严格小于它才算通过。
        precedence_pairs: 必须先写的模板笔划下标对 ``(i, j)``。

    返回:
        :class:`VerificationResult`。
    """
    template = _normalize_strokes(template_strokes, "模板")
    sample = _normalize_strokes(sample_strokes, "采样")
    n = len(template)

    if len(sample) != n:
        return VerificationResult(
            accepted=False,
            below_threshold=False,
            reason=(
                f"笔划数不一致：模板 {n} 笔，采样 {len(sample)} 笔，无法双射对应"
            ),
        )

    transforms = list(transforms)
    if not transforms:
        raise ValueError("候选旋转平移集合不能为空")
    for t in transforms:
        if not isinstance(t, Transform):
            raise TypeError("transforms 中的元素必须是 Transform")

    if threshold_sq < 0:
        raise ValueError("登记阈值不能为负")

    # 先写对下标合法性在匹配函数中统一校验，这里让其抛出 ValueError。

    # 逐变换：变换采样点并算全部 (i, j) 的单笔对齐代价。
    per_transform: list[
        tuple[
            Transform,
            list[list[tuple[float, float]]],
            list[list[tuple[tuple[int, int], ...]]],
        ]
    ] = []
    for transform in transforms:
        transformed = [transform.apply_all(stroke) for stroke in sample]
        cost: list[list[tuple[float, float]]] = []
        paths: list[list[tuple[tuple[int, int], ...]]] = []
        for i in range(n):
            row_cost: list[tuple[float, float]] = []
            row_paths: list[tuple[tuple[int, int], ...]] = []
            for j in range(n):
                result = align_stroke(template[i], transformed[j])
                row_cost.append((result.bottleneck, result.sum_sq))
                row_paths.append(result.pairs)
            cost.append(row_cost)
            paths.append(row_paths)
        per_transform.append((transform, cost, paths))

    # 逐笔单独最优（不施加全局共选约束，但沿用最终判定的先写约束以保持
    # 书写身份），用于超限定位：说明每支笔各自最适合哪个候选变换。
    solo_best: dict[int, tuple[Transform, float]] = {}
    for transform, cost, _paths in per_transform:
        constrained = find_best_correspondence(
            n, n, cost, precedence_pairs
        )
        if constrained is None:
            continue
        for i in range(n):
            b = cost[i][constrained[i]][0]
            if i not in solo_best or b < solo_best[i][1]:
                solo_best[i] = (transform, b)

    # 每个变换求受先写约束的最优对应，并在变换之间再择优。
    best = None  # (排序键, transform, permutation, cost, paths)
    for transform, cost, paths in per_transform:
        permutation = find_best_correspondence(
            n, n, cost, precedence_pairs
        )
        if permutation is None:
            continue
        max_bottle = max(cost[i][permutation[i]][0] for i in range(n))
        total_sum = sum(cost[i][permutation[i]][1] for i in range(n))
        order_key = tuple(abs(i - permutation[i]) for i in range(n))
        key = (max_bottle, total_sum, order_key)
        if best is None or key < best[0]:
            best = (key, transform, permutation, cost, paths)

    if best is None:
        return VerificationResult(
            accepted=False,
            below_threshold=False,
            reason="在先写笔划对约束下不存在可行的笔划对应",
            solo_best=dict(solo_best),
        )

    (_, transform, permutation, cost, paths) = best
    matches: list[StrokeMatch] = []
    failed: list[int] = []
    overall_bottleneck = 0.0
    total_sum_sq = 0.0
    for i in range(n):
        j = permutation[i]
        bottleneck, sum_sq = cost[i][j]
        passed = bottleneck < threshold_sq
        if not passed:
            failed.append(i)
        overall_bottleneck = max(overall_bottleneck, bottleneck)
        total_sum_sq += sum_sq
        matches.append(
            StrokeMatch(
                template_index=i,
                sample_index=j,
                bottleneck=bottleneck,
                sum_sq=sum_sq,
                point_pairs=paths[i][j],
                passed=passed,
            )
        )

    below = len(failed) == 0
    return VerificationResult(
        accepted=below,
        below_threshold=below,
        reason="" if below else (
            "模板笔 "
            + ", ".join(str(i) for i in failed)
            + " 的对齐瓶颈不低于登记阈值"
        ),
        transform=transform,
        correspondence=tuple(matches),
        overall_bottleneck=overall_bottleneck,
        total_sum_sq=total_sum_sq,
        failed_template_indices=tuple(failed),
        solo_best=dict(solo_best),
    )
