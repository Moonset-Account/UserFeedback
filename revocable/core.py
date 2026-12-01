"""充分统计量与精确有理数岭回归。

所有数值都用 :class:`fractions.Fraction` 表示，因此系数、预测和重放结果
在任何机器上都是逐位确定的，不依赖浮点求和顺序。

数学约定（单个窗口，窗口内只统计仍获准的观测）：

1. 对每一列 j，用该列非缺失的获准观测求均值 μ_j；该列全缺时 μ_j = 0。
2. 缺失项用对应 μ_j 填补；填补后的设计矩阵记为 X̃。
3. 拟合含截距的岭回归，目标函数为

       ||y - X̃β - β0·1||² + λ ||β||²,        λ > 0，

   即截距不受惩罚、只给斜率加正惩罚。

运行态不保存样本原文，只保存可加可减的充分统计量。对缺失模式
``m ⊆ {0..p-1}``（m 记录“非缺失列”的下标集合）维护：

* n(m)                          该模式下的观测数
* s_j(m) = Σ x_ij               非缺失列的一次和
* r(m)   = Σ y_i                响应和
* q_jk(m) = Σ x_ij x_ik         非缺失列的二次和（含 j=k 的平方和）
* t_j(m)  = Σ x_ij y_i          非缺失列的交叉和
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import AbstractSet, Iterable, Sequence

Number = int | Fraction


def _as_fraction(value: object) -> Fraction:
    """只接受 int / Fraction；拒绝 float，避免悄悄引入浮点不确定性。"""
    if isinstance(value, bool):
        # bool 是 int 的子类，按 0/1 处理是明确且安全的。
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Fraction):
        return value
    raise TypeError(
        f"只支持 int 或 fractions.Fraction，收到 {type(value).__name__}: {value!r}"
    )


def missing_mask(features: Sequence[object]) -> tuple[int, ...]:
    """返回非缺失列的下标元组（缺失模式的规范表示，可哈希）。"""
    return tuple(j for j, x in enumerate(features) if x is not None)


def _solve_linear_system(matrix: list[list[Fraction]],
                         vector: list[Fraction]) -> list[Fraction]:
    """高斯-约当消元解 A x = b，全程 Fraction，精确解。

    岭回归的系数矩阵为 XcᵀXc + λI（λ>0），必然正定可逆；
    若遇到奇异矩阵说明调用方数据有问题。
    """
    n = len(vector)
    aug = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = next((r for r in range(col, n) if aug[r][col] != 0), None)
        if pivot is None:
            raise ValueError("线性系统奇异，无法求解")
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        pivot_value = aug[col][col]
        aug[col] = [v / pivot_value for v in aug[col]]
        for r in range(n):
            if r == col or aug[r][col] == 0:
                continue
            factor = aug[r][col]
            aug[r] = [rv - factor * cv for rv, cv in zip(aug[r], aug[col])]
    return [aug[r][n] for r in range(n)]


@dataclass
class GroupStat:
    """一个（人 × 缺失模式）分组的充分统计量。

    分组内每条观测的缺失模式必须相同，因此 ``mask`` 之外的列恒为缺失，
    只需为 mask 内的列维护一次和、二次和与交叉和。
    """

    mask: tuple[int, ...]
    n: int = 0
    sums: dict[int, Fraction] = field(default_factory=dict)
    response_sum: Fraction = Fraction(0)
    quadratics: dict[tuple[int, int], Fraction] = field(default_factory=dict)
    cross_xy: dict[int, Fraction] = field(default_factory=dict)

    # ---- 单条观测的贡献 -------------------------------------------------

    @classmethod
    def for_observation(cls, mask: Iterable[int],
                        features: Sequence[object],
                        response: Number) -> "GroupStat":
        """构造一条观测对应的充分统计量（n=1 的分组）。"""
        mask_t = tuple(mask)
        response_f = _as_fraction(response)
        stat = cls(mask=mask_t, n=1, response_sum=response_f)
        values: dict[int, Fraction] = {}
        for j in mask_t:
            xj = _as_fraction(features[j])
            values[j] = xj
            stat.sums[j] = xj
            stat.quadratics[(j, j)] = xj * xj
            stat.cross_xy[j] = xj * response_f
        for a, j in enumerate(mask_t):
            for k in mask_t[:a]:
                product = values[j] * values[k]
                stat.quadratics[(k, j)] = product
        return stat

    # ---- 可加可减的合并 -------------------------------------------------

    def add(self, other: "GroupStat") -> None:
        if other.mask != self.mask:
            raise ValueError("缺失模式不同的分组不能相加")
        self.n += other.n
        self.response_sum += other.response_sum
        for j, v in other.sums.items():
            self.sums[j] = self.sums.get(j, Fraction(0)) + v
        for key, v in other.quadratics.items():
            self.quadratics[key] = self.quadratics.get(key, Fraction(0)) + v
        for j, v in other.cross_xy.items():
            self.cross_xy[j] = self.cross_xy.get(j, Fraction(0)) + v

    def subtract(self, other: "GroupStat") -> None:
        if other.mask != self.mask:
            raise ValueError("缺失模式不同的分组不能相减")
        if other.n > self.n:
            raise ValueError("减去的观测数超过分组现有观测数")
        self.n -= other.n
        self.response_sum -= other.response_sum
        for j, v in other.sums.items():
            self.sums[j] = self.sums.get(j, Fraction(0)) - v
        for key, v in other.quadratics.items():
            self.quadratics[key] = self.quadratics.get(key, Fraction(0)) - v
        for j, v in other.cross_xy.items():
            self.cross_xy[j] = self.cross_xy.get(j, Fraction(0)) - v
        if self.n == 0:
            # 空分组归零，避免留下 -0 之类的噪声键。
            self.sums.clear()
            self.quadratics.clear()
            self.cross_xy.clear()
            self.response_sum = Fraction(0)


class EmptyWindowError(Exception):
    """窗口内没有任何仍获准的观测，无法计算均值/拟合模型。"""


@dataclass(frozen=True)
class RidgeModel:
    """拟合结果：截距、斜率、各列填补均值与观测数。"""

    intercept: Fraction
    coef: tuple[Fraction, ...]
    means: tuple[Fraction, ...]
    n_observations: int

    def predict(self, features: Sequence[object]) -> Fraction:
        """对一条可能含缺失的特征向量做有理数预测，缺失按窗口均值填补。"""
        result = self.intercept
        for j, x in enumerate(features):
            xj = self.means[j] if x is None else _as_fraction(x)
            result += self.coef[j] * xj
        return result


def column_means(groups: Iterable[GroupStat], n_features: int,
                 n_observations: int) -> tuple[Fraction, ...]:
    """第一步：用窗口内仍获准的观测计算各列均值，全缺列约定为零。"""
    sums = [Fraction(0)] * n_features
    counts = [0] * n_features
    for stat in groups:
        if stat.n == 0:
            continue
        for j, v in stat.sums.items():
            sums[j] += v
            counts[j] += stat.n
    means: list[Fraction] = []
    for j in range(n_features):
        means.append(sums[j] / counts[j] if counts[j] > 0 else Fraction(0))
    return tuple(means)


def fit_ridge(groups: Iterable[GroupStat], n_features: int,
              penalty: Number) -> RidgeModel:
    """从分组充分统计量拟合岭回归（均值填补 → 中心化 → 精确求解）。"""
    penalty_f = _as_fraction(penalty)
    if penalty_f <= 0:
        raise ValueError("岭回归惩罚必须为正数（只给斜率加正惩罚）")

    active = [g for g in groups if g.n > 0]
    n_observations = sum(g.n for g in active)
    if n_observations == 0:
        raise EmptyWindowError("窗口内没有仍获准的观测，无法拟合模型")

    means = column_means(active, n_features, n_observations)
    response_mean = sum((g.response_sum for g in active), Fraction(0)) \
        / n_observations

    # 第二遍：用充分统计量直接累加填补并中心化后的矩阵 XcᵀXc 与 Xcᵀyc，
    # 不需要任何样本原文。
    gram = [[Fraction(0) for _ in range(n_features)]
            for _ in range(n_features)]
    xty = [Fraction(0)] * n_features

    for g in active:
        mask_set: AbstractSet[int] = set(g.mask)
        weight = Fraction(g.n)
        for j in range(n_features):
            mj = means[j]
            sj = g.sums.get(j, Fraction(0))
            # 中心化一次和：Σ(x̃_ij - μ_j) = s_j - n·μ_j（缺失列两者皆 0）。
            csum_j = sj - weight * mj if j in mask_set else Fraction(0)
            for k in range(n_features):
                mk = means[k]
                if j == k:
                    if j in mask_set:
                        # Σ(x-μ)² = Σx² - 2μ·Σx + nμ²
                        value = (g.quadratics[(j, j)]
                                 - 2 * mj * sj
                                 + weight * mj * mj)
                    else:
                        # 整列缺失 → 填补为常数 μ_j → 中心化后为 0。
                        value = Fraction(0)
                elif j in mask_set and k in mask_set:
                    key = (j, k) if (j, k) in g.quadratics else (k, j)
                    sk = g.sums.get(k, Fraction(0))
                    value = (g.quadratics[key]
                             - mj * sk - mk * sj
                             + weight * mj * mk)
                else:
                    # 至少一列在该模式下整列缺失，中心化填补列恒为 0。
                    value = Fraction(0)
                gram[j][k] += value
            if j in mask_set:
                # Σ(x̃_ij-μ_j)(y_i-ȳ) = Σx y - μ_j·Σy - ȳ·Σx + n·μ_j·ȳ
                xty[j] += (g.cross_xy[j]
                           - mj * g.response_sum
                           - response_mean * sj
                           + weight * mj * response_mean)

    # 只给斜率加惩罚：对角元 + λ，截距另行闭式计算，不参与惩罚。
    for j in range(n_features):
        gram[j][j] += penalty_f

    coef = _solve_linear_system(gram, xty)
    intercept = response_mean - sum(
        (means[j] * coef[j] for j in range(n_features)), Fraction(0)
    )
    return RidgeModel(
        intercept=intercept,
        coef=tuple(coef),
        means=means,
        n_observations=n_observations,
    )
