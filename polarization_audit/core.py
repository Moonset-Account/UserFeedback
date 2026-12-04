"""鉴定库核心实现。

数学模型
========
每个膜层在某波段、某候选朝向下给出一个 2×2 有理矩阵（题面“二阶有理矩阵”）。
标记点 :math:`p` 穿过的膜层集合为 :math:`L_p`，对某个候选全局次序
:math:`\\pi`（所有膜层的一个排列），按 :math:`\\pi` 中的真实先后取
:math:`M = M_{\\pi_k}\\cdots M_{\\pi_1}`（先穿过的层先作用于入射向量）。

读数强度（平方读数）为

.. math::
    I_p = \\bigl(a_p^\\top M v_p\\bigr)^2,

其中 :math:`v_p` 为入射向量、:math:`a_p` 为分析片读出向量，全部为有理量，
故 :math:`I_p` 可由 :class:`fractions.Fraction` 精确表示，无浮点误差。

照片 :math:`j` 的全部点共用一个整数曝光倍率 :math:`e_j\\in[E^\\mathrm{lo}_j,E^\\mathrm{hi}_j]`。
相机截幅区间 :math:`[C^\\mathrm{lo}_j,C^\\mathrm{hi}_j]` 把观测分成三类：

* 区间内部：精确读数，要求 ``e * I == observed``；
* 等于/越过 ``C_hi``：上饱和，仅作单侧约束 ``e * I >= C_hi``，不反推唯一亮度；
* 等于/低于 ``C_lo``：下饱和（欠曝截断），仅作单侧约束 ``e * I <= C_lo``。

枚举策略：膜层规模小，对全局排列与各层朝向做笛卡尔枚举，逐张照片以
:class:`Fraction` 区间求交，曝光倍率取可行整数集合。所有判断均为精确运算。
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from typing import Mapping, Optional, Sequence


# ---------------------------------------------------------------------------
# 基础工具：有理标量 / 二维向量 / 2×2 矩阵
# ---------------------------------------------------------------------------

def _fraction(value, what: str) -> Fraction:
    """把任意可转有理数的输入（int / Fraction / 分数字符串）转成 Fraction。"""
    try:
        return Fraction(value)
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{what} 必须是有理数，收到: {value!r}") from exc


def _as_matrix(entries, what: str):
    """校验并归一化 2×2 矩阵。"""
    if not isinstance(entries, (list, tuple)) or len(entries) != 2:
        raise ValueError(f"{what} 必须是 2×2 嵌套序列")
    rows = []
    for i, row in enumerate(entries):
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise ValueError(f"{what} 必须是 2×2 嵌套序列")
        rows.append((_fraction(row[0], f"{what}[{i}][0]"),
                     _fraction(row[1], f"{what}[{i}][1]")))
    return rows[0], rows[1]


def _as_vector(value, what: str) -> tuple[Fraction, Fraction]:
    """校验并归一化二维列向量。"""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{what} 必须是长度为 2 的向量")
    return (_fraction(value[0], f"{what}[0]"),
            _fraction(value[1], f"{what}[1]"))


_IDENTITY = ((Fraction(1), Fraction(0)), (Fraction(0), Fraction(1)))


def _mat_mul(a, b):
    """2×2 矩阵乘法 a @ b。"""
    return (
        (a[0][0] * b[0][0] + a[0][1] * b[1][0],
         a[0][0] * b[0][1] + a[0][1] * b[1][1]),
        (a[1][0] * b[0][0] + a[1][1] * b[1][0],
         a[1][0] * b[0][1] + a[1][1] * b[1][1]),
    )


def _mat_vec(mat, vec):
    """2×2 矩阵乘二维列向量。"""
    return (
        mat[0][0] * vec[0] + mat[0][1] * vec[1],
        mat[1][0] * vec[0] + mat[1][1] * vec[1],
    )


def _dot(a, b) -> Fraction:
    return a[0] * b[0] + a[1] * b[1]


# ---------------------------------------------------------------------------
# 观测与输入数据类
# ---------------------------------------------------------------------------

class ObservationKind(Enum):
    """观测点读数的截幅分类。"""

    EXACT = "exact"          # 落在截幅区间内部（不含端点）：精确等式约束
    HIGH_SATURATED = "high"  # 等于/越过 C_hi：单侧下界约束
    LOW_SATURATED = "low"    # 等于/低于 C_lo：单侧上界约束


class Observation:
    """相机对某个标记点的读数。

    截幅分类在构造时依据照片的截幅区间确定：

    * ``C_lo < value < C_hi`` —— 精确读数；
    * ``value >= C_hi``      —— 上饱和（只约束下界，不反推亮度）；
    * ``value <= C_lo``      —— 下饱和（只约束上界）。

    ``value`` 以有理数保存；饱和时它仅代表截断端点 / 报告值，不代表真实亮度。
    """

    __slots__ = ("value", "kind")

    def __init__(self, value, clip_low: Fraction, clip_high: Fraction):
        v = _fraction(value, "观测读数")
        lo = _fraction(clip_low, "截幅区间下界")
        hi = _fraction(clip_high, "截幅区间上界")
        if lo > hi:
            raise ValueError("截幅区间下界不得大于上界")
        self.value: Fraction = v
        if v >= hi:
            self.kind = ObservationKind.HIGH_SATURATED
        elif v <= lo:
            self.kind = ObservationKind.LOW_SATURATED
        else:
            self.kind = ObservationKind.EXACT

    def __repr__(self) -> str:
        return f"Observation(value={self.value!s}, kind={self.kind.value})"

    def __eq__(self, other) -> bool:
        return (
            isinstance(other, Observation)
            and self.value == other.value
            and self.kind == other.kind
        )

    def __hash__(self) -> int:
        return hash((self.value, self.kind))


@dataclass(frozen=True)
class Layer:
    """一个膜层。

    matrices 的结构为 ``{波段: [候选朝向 0 的矩阵, 候选朝向 1 的矩阵, ...]}``。
    同一层的朝向在所有照片（所有波段）中必须保持一致，枚举时按“朝向序号”
    统一选择，而不是每张照片各选各的。矩阵以 2×2 嵌套序列给出，元素为有理数。
    """

    layer_id: object
    matrices: Mapping[object, Sequence]

    def normalized(self, bands: Sequence[object]) -> Mapping[object, tuple]:
        out: dict[object, tuple] = {}
        for band in bands:
            if band not in self.matrices:
                raise ValueError(
                    f"膜层 {self.layer_id!r} 缺少波段 {band!r} 的候选矩阵"
                )
            candidates = self.matrices[band]
            if not isinstance(candidates, (list, tuple)) or len(candidates) == 0:
                raise ValueError(
                    f"膜层 {self.layer_id!r} 在波段 {band!r} 下至少需要一个候选朝向矩阵"
                )
            out[band] = tuple(
                _as_matrix(m, f"膜层 {self.layer_id!r} 波段 {band!r} 候选矩阵")
                for m in candidates
            )
        # 同一物理朝向在不同波段可能不可区分，故各波段候选数允许不同；
        # 朝向序号仍跨波段统一，全局枚举取各波段候选数的并集（最大值），
        # 超出某波段候选数的序号在该波段求值时自然判定为不可行。
        return out


@dataclass(frozen=True)
class Point:
    """照片中的一个标记点。

    path_layer_ids 为该点光线穿过的膜层（顺序无关，真实次序由全局排列决定）；
    incident 为入射向量，analyzer 为分析片读出向量；observation 为相机读数。
    向量可以省略，省略时继承所属 :class:`Photo` 的默认向量。
    """

    point_id: object
    path_layer_ids: Sequence[object]
    observation: object
    incident: Optional[Sequence] = None
    analyzer: Optional[Sequence] = None


@dataclass(frozen=True)
class Photo:
    """一张偏振标记照片。"""

    photo_id: object
    band: object
    points: Sequence[Point]
    exposure_low: int
    exposure_high: int
    clip_low: object = 0
    clip_high: object = 255
    default_incident: Optional[Sequence] = None
    default_analyzer: Optional[Sequence] = None


# ---------------------------------------------------------------------------
# 输出数据类
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Solution:
    """一个完整可行解：全局膜层次序 + 每层朝向序号 + 每张照片的曝光倍率。"""

    order: tuple[object, ...]
    orientations: Mapping[object, int]
    exposures: Mapping[object, int]


@dataclass(frozen=True)
class UndeterminedPair:
    """次序确定不了的膜层对，以及两个次序相反的完整解。"""

    layer_a: object
    layer_b: object
    solution_a_before_b: Solution
    solution_b_before_a: Solution


@dataclass(frozen=True)
class AuthenticationResult:
    """鉴定结论。

    feasible_solutions      全部仍被观测容许的完整解（按次序字典序排列）
    feasible_orders         去重后的全部容许膜层次序
    determined_relations    所有可行解中一致成立的 (前, 后) 膜层对
    undetermined_pairs      确定不了先后的膜层对，各附两个反向完整解
    """

    feasible_solutions: tuple[Solution, ...]
    feasible_orders: tuple[tuple[object, ...], ...]
    determined_relations: tuple[tuple[object, object], ...]
    undetermined_pairs: tuple[UndeterminedPair, ...]

    @property
    def feasible(self) -> bool:
        """是否至少存在一个可解释全部观测的膜层次序。"""
        return bool(self.feasible_solutions)


# ---------------------------------------------------------------------------
# 正向模型：单次读数强度（平方读数，精确有理）
# ---------------------------------------------------------------------------

def reading_intensity(
    layers: Sequence[Layer],
    order: Sequence[object],
    path_layer_ids: Sequence[object],
    incident: Sequence,
    analyzer: Sequence,
    band: object,
    orientations: Mapping[object, int],
) -> Fraction:
    """按真实次序计算单个标记点的平方读数 :math:`(a^\\top M v)^2`。

    膜层按 ``order`` 中的先后作用：先穿过的层先乘到入射向量上，即
    ``M = M_last @ ... @ M_first``。点未穿过的层被跳过；``path`` 为空时
    ``M`` 为单位矩阵（裸光基线）。
    """
    by_id = {layer.layer_id: layer for layer in layers}
    v = _as_vector(incident, "入射向量")
    a = _as_vector(analyzer, "分析片读出向量")
    path = set(path_layer_ids)
    unknown = path.difference(by_id)
    if unknown:
        raise ValueError(f"点路径引用了不存在的膜层: {sorted(unknown, key=str)!r}")

    matrix = _IDENTITY
    # 按穿过顺序（order 正向）依次左乘：先穿过的层先作用于入射向量，
    # 累积结果为 M_last @ ... @ M_first。点未穿过的层被跳过。
    for layer_id in order:
        if layer_id not in path:
            continue
        layer = by_id[layer_id]
        orient_idx = orientations[layer_id]
        band_candidates = layer.normalized((band,))[band]
        if orient_idx >= len(band_candidates):
            raise ValueError(
                f"膜层 {layer_id!r} 在波段 {band!r} 下不存在朝向序号 {orient_idx}"
            )
        candidate = band_candidates[orient_idx]
        matrix = _mat_mul(candidate, matrix)

    out = _mat_vec(matrix, v)
    scalar = _dot(a, out)
    return scalar * scalar


# ---------------------------------------------------------------------------
# 单张照片：给定次序/朝向后求可行整数曝光倍率集合
# ---------------------------------------------------------------------------

def _point_intensity(
    by_id: Mapping[object, Layer],
    order: Sequence[object],
    point: Point,
    incident: tuple[Fraction, Fraction],
    analyzer: tuple[Fraction, Fraction],
    band: object,
    orientations: Mapping[object, int],
) -> Fraction:
    path = set(point.path_layer_ids)
    matrix = _IDENTITY
    # 按穿过顺序正向遍历并左乘，先穿过的层先作用。
    for layer_id in order:
        if layer_id not in path:
            continue
        band_candidates = by_id[layer_id].normalized((band,))[band]
        orient_idx = orientations[layer_id]
        if orient_idx >= len(band_candidates):
            # 该朝向在当前波段没有候选矩阵：此候选组合不可行。
            return None
        matrix = _mat_mul(band_candidates[orient_idx], matrix)
    scalar = _dot(analyzer, _mat_vec(matrix, incident))
    return scalar * scalar


def feasible_exposures(
    layers: Sequence[Layer],
    photo: Photo,
    order: Sequence[object],
    orientations: Mapping[object, int],
) -> tuple[int, ...]:
    """返回某候选次序 + 朝向下，该照片所有点共同容许的整数曝光倍率。

    精确点给出等式 ``e = observed / I``（须为整数且在曝光区间内）；
    上饱和点给出下界 ``e >= C_hi / I``；下饱和点给出上界 ``e <= C_lo / I``。
    饱和点不会被还原成某个唯一亮度。无可行整数时返回空元组。
    """
    by_id = {layer.layer_id: layer for layer in layers}
    clip_lo = _fraction(photo.clip_low, "截幅区间下界")
    clip_hi = _fraction(photo.clip_high, "截幅区间上界")
    if clip_lo > clip_hi:
        raise ValueError(f"照片 {photo.photo_id!r} 的截幅区间下界大于上界")
    if not photo.points:
        raise ValueError(f"照片 {photo.photo_id!r} 至少需要一个标记点")

    incident = (
        _as_vector(photo.default_incident, "默认入射向量")
        if photo.default_incident is not None
        else None
    )
    analyzer = (
        _as_vector(photo.default_analyzer, "默认分析片读出向量")
        if photo.default_analyzer is not None
        else None
    )

    # 曝光倍率的可行有理区间 [lb, ub]，初始为照片给定的整数范围。
    lb = Fraction(photo.exposure_low)
    ub = Fraction(photo.exposure_high)
    if lb > ub:
        return ()

    for point in photo.points:
        p_incident = (
            _as_vector(point.incident, f"点 {point.point_id!r} 入射向量")
            if point.incident is not None
            else incident
        )
        p_analyzer = (
            _as_vector(point.analyzer, f"点 {point.point_id!r} 分析片向量")
            if point.analyzer is not None
            else analyzer
        )
        if p_incident is None or p_analyzer is None:
            raise ValueError(
                f"照片 {photo.photo_id!r} 的点 {point.point_id!r} 缺少入射/分析片向量"
            )

        obs = point.observation
        if not isinstance(obs, Observation):
            obs = Observation(obs, clip_lo, clip_hi)

        intensity = _point_intensity(
            by_id, order, point, p_incident, p_analyzer, photo.band, orientations
        )
        if intensity is None:
            # 朝向序号在该波段无候选矩阵。
            return ()
        if intensity == 0:
            # 零强度：除“下饱和/零值精确”外任何正读数都无法解释。
            if obs.kind is ObservationKind.LOW_SATURATED:
                continue
            if obs.kind is ObservationKind.EXACT and obs.value == 0:
                continue
            return ()

        if obs.kind is ObservationKind.EXACT:
            if obs.value < 0:
                return ()
            e_required = obs.value / intensity
            if e_required.denominator != 1:
                return ()  # 精确读数要求曝光倍率恰为整数
            lb = max(lb, e_required)
            ub = min(ub, e_required)
        elif obs.kind is ObservationKind.HIGH_SATURATED:
            # e * I >= C_hi：只保留单侧下界，真实亮度未知、不还原。
            lb = max(lb, clip_hi / intensity)
        else:  # LOW_SATURATED：e * I <= C_lo，单侧上界。
            ub = min(ub, clip_lo / intensity)

        if lb > ub:
            return ()

    first = math.ceil(lb)
    last = math.floor(ub)
    if first > last:
        return ()
    return tuple(range(first, last + 1))


# ---------------------------------------------------------------------------
# 输入校验与归一化
# ---------------------------------------------------------------------------

def _validate_and_normalize(layers: Sequence[Layer], photos: Sequence[Photo]):
    if not isinstance(layers, (list, tuple)) or len(layers) == 0:
        raise ValueError("至少需要一个膜层")
    ids = [layer.layer_id for layer in layers]
    if len(set(ids)) != len(ids):
        raise ValueError("膜层 ID 不得重复")

    if not isinstance(photos, (list, tuple)) or len(photos) == 0:
        raise ValueError("至少需要一张照片")
    photo_ids = [photo.photo_id for photo in photos]
    if len(set(photo_ids)) != len(photo_ids):
        raise ValueError("照片 ID 不得重复")

    bands = tuple(dict.fromkeys(photo.band for photo in photos))
    normalized_layers: dict[object, Layer] = {}
    orientation_counts: dict[object, int] = {}
    for layer in layers:
        per_band = layer.normalized(bands)
        normalized_layers[layer.layer_id] = Layer(layer.layer_id, per_band)
        # 全局候选数取各波段并集（最大值）。
        orientation_counts[layer.layer_id] = max(
            len(per_band[band]) for band in bands
        )

    normalized_photos: list[Photo] = []
    for photo in photos:
        if not isinstance(photo.exposure_low, int) or not isinstance(
            photo.exposure_high, int
        ):
            raise ValueError(f"照片 {photo.photo_id!r} 的曝光倍率边界必须是整数")
        if photo.exposure_low > photo.exposure_high or photo.exposure_low < 0:
            raise ValueError(
                f"照片 {photo.photo_id!r} 的曝光倍率区间非法: "
                f"[{photo.exposure_low}, {photo.exposure_high}]"
            )
        clip_lo = _fraction(photo.clip_low, "截幅区间下界")
        clip_hi = _fraction(photo.clip_high, "截幅区间上界")
        if clip_lo > clip_hi:
            raise ValueError(f"照片 {photo.photo_id!r} 的截幅区间下界大于上界")
        if not photo.points:
            raise ValueError(f"照片 {photo.photo_id!r} 至少需要一个标记点")

        point_ids = [p.point_id for p in photo.points]
        if len(set(point_ids)) != len(point_ids):
            raise ValueError(f"照片 {photo.photo_id!r} 内的点 ID 不得重复")

        norm_points = []
        for point in photo.points:
            unknown = set(point.path_layer_ids).difference(orientation_counts)
            if unknown:
                raise ValueError(
                    f"照片 {photo.photo_id!r} 点 {point.point_id!r} "
                    f"引用了不存在的膜层: {sorted(unknown, key=str)!r}"
                )
            if len(set(point.path_layer_ids)) != len(point.path_layer_ids):
                raise ValueError(
                    f"点 {point.point_id!r} 的穿层路径中膜层重复"
                )
            obs = point.observation
            if not isinstance(obs, Observation):
                obs = Observation(obs, clip_lo, clip_hi)
            norm_points.append(
                Point(
                    point.point_id,
                    tuple(point.path_layer_ids),
                    obs,
                    point.incident,
                    point.analyzer,
                )
            )
        normalized_photos.append(
            Photo(
                photo.photo_id,
                photo.band,
                tuple(norm_points),
                photo.exposure_low,
                photo.exposure_high,
                clip_lo,
                clip_hi,
                photo.default_incident,
                photo.default_analyzer,
            )
        )

    return tuple(normalized_layers.values()), tuple(normalized_photos), orientation_counts


# ---------------------------------------------------------------------------
# 鉴定主入口：枚举全部容许次序，汇总确定 / 不确定膜层对
# ---------------------------------------------------------------------------

def authenticate(layers: Sequence[Layer], photos: Sequence[Photo]) -> AuthenticationResult:
    """枚举全部仍被观测容许的膜层次序并给出鉴定结论。

    枚举空间为膜层全排列 × 各层候选朝向（朝向跨所有波段/照片统一）。
    每个候选对每张照片求共同可行的整数曝光倍率集合：任一照片为空即淘汰；
    通过者取各照片最小可行倍率构成一个完整 :class:`Solution`（同一次序+朝向
    组合只保留一个代表解，全部可行倍率可用 :func:`feasible_exposures` 查询）。

    结论中：

    * ``determined_relations`` —— 在所有可行解里前后关系一致的膜层对；
    * ``undetermined_pairs``   —— 存在正反两种可行次序的膜层对，附两个
      次序相反的完整解。饱和读数只承担单侧约束，不会被强行还原成唯一亮度。
    """
    norm_layers, norm_photos, orientation_counts = _validate_and_normalize(
        layers, photos
    )
    layer_ids = tuple(layer.layer_id for layer in norm_layers)
    n = len(layer_ids)

    orientation_choices = [
        tuple(range(orientation_counts[layer_id])) for layer_id in layer_ids
    ]

    solutions: list[Solution] = []
    for order in itertools.permutations(layer_ids):
        for orient_tuple in itertools.product(*orientation_choices):
            orientations = dict(zip(layer_ids, orient_tuple))
            exposures: dict[object, int] = {}
            for photo in norm_photos:
                choices = feasible_exposures(
                    norm_layers, photo, order, orientations
                )
                if not choices:
                    break
                exposures[photo.photo_id] = choices[0]
            else:
                solutions.append(
                    Solution(
                        order=order,
                        orientations=dict(orientations),
                        exposures=dict(exposures),
                    )
                )

    solutions.sort(key=lambda sol: tuple(str(x) for x in sol.order))

    # 没有任何可行解：直接给出空结论，不构造带空解的膜层对。
    if not solutions:
        return AuthenticationResult(
            feasible_solutions=(),
            feasible_orders=(),
            determined_relations=(),
            undetermined_pairs=(),
        )

    # 去重后的可行次序（保持排列枚举的稳定顺序）。
    seen_orders: set[tuple[object, ...]] = set()
    feasible_orders: list[tuple[object, ...]] = []
    for sol in solutions:
        if sol.order not in seen_orders:
            seen_orders.add(sol.order)
            feasible_orders.append(sol.order)

    # 膜层对的先后关系汇总。
    determined: list[tuple[object, object]] = []
    undetermined: list[UndeterminedPair] = []
    for i in range(n):
        for j in range(i + 1, n):
            a, b = layer_ids[i], layer_ids[j]
            a_before: Optional[Solution] = None
            b_before: Optional[Solution] = None
            for sol in solutions:
                pos = {layer_id: idx for idx, layer_id in enumerate(sol.order)}
                if pos[a] < pos[b]:
                    if a_before is None:
                        a_before = sol
                elif b_before is None:
                    b_before = sol
                if a_before is not None and b_before is not None:
                    break
            if a_before is not None and b_before is None:
                determined.append((a, b))
            elif b_before is not None and a_before is None:
                determined.append((b, a))
            else:
                undetermined.append(
                    UndeterminedPair(
                        layer_a=a,
                        layer_b=b,
                        solution_a_before_b=a_before,
                        solution_b_before_a=b_before,
                    )
                )

    return AuthenticationResult(
        feasible_solutions=tuple(solutions),
        feasible_orders=tuple(feasible_orders),
        determined_relations=tuple(determined),
        undetermined_pairs=tuple(undetermined),
    )
