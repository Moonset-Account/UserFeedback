"""稳定的泊松对数概率评分。

计算  log P(X = k; mean = x) = k * ln(x) - x - ln(k!)

朴素的 float64 直接求值在 k 很大（上万亿）时会在相邻输入间出现台阶：
k*ln(x) 与 ln(k!) 的量级达到 1e14，远大于最终结果（约 -15），
相减时把输入间几十个单位的差异完全抹掉。

本模块改用恒等改写（对 k >= 32），令 d = x - k、u = d/k：

    k ln x - x - ln(k!)
      = k * (ln(1+u) - u)
        - 0.5 * ln(2*pi*k) - S(k)

关键在于把相消放在乘法之前：ln(1+u)-u 是两个相近数之差，
float64 下仍保持良好的相对精度，再乘以 k 得到量级仅为 d²/k 的小量；
全程不再出现 1e14 量级的巨数相减。S(k) 是 Stirling 级数余项。
对小计数（k < 32）直接使用预计算的精确 ln(k!) 表，避免渐近级数误差。
"""

import math

import numpy as np

__all__ = ["poisson_logpmf"]

# k 小于该阈值时走精确 ln(k!) 表分支；k=0..31。
# 取 32 时 Stirling 渐近级数下一项 1/k^15 已 < 2e-22，
# 大计数分支的实际精度上限只是 float64 自身的舍入（~1e-13）。
_SMALL_LIMIT = 32
_LOG_2PI = math.log(2.0 * math.pi)

# 精确的 ln(k!)（float64 内），供小计数分支使用。
_LN_FACT = np.array(
    [math.lgamma(float(i) + 1.0) for i in range(_SMALL_LIMIT)],
    dtype=np.float64,
)


def _stirling_remainder(inv):
    """Stirling 级数余项 S(k)，inv = 1/k。

    ln(k!) = (k+1/2) ln k - k + 0.5 ln(2*pi) + S(k)

    S(k) = 1/(12k) - 1/(360 k^3) + 1/(1260 k^5) - 1/(1680 k^7)
           + 1/(1188 k^9) - 691/(360360 k^11) + 1/(156 k^13) - ...

    本函数仅在 k >= 32 时调用；下一个被略去的项
    -3617/(122400 k^15)（Bernoulli B16）在 k=32 时约 8e-25，
    截断误差远低于 float64 舍入，可忽略。
    """
    inv2 = inv * inv
    return (
        inv / 12.0
        - inv * inv2 / 360.0
        + inv * inv2**2 / 1260.0
        - inv * inv2**3 / 1680.0
        + inv * inv2**4 / 1188.0
        - 691.0 * inv * inv2**5 / 360360.0
        + inv * inv2**6 / 156.0
    )


def poisson_logpmf(k, x):
    """泊松对数概率（向量化，对超大计数稳定）。

    参数
    ----
    k : int 或整数数组
        观测计数，要求 k >= 0。
    x : float 或浮点数组
        正的期望计数（泊松均值），要求 x > 0。
        与 k 形状相同或可广播。

    返回
    ----
    float 或 float64 数组
        ln P(X=k; mean=x)。标量输入返回 Python float。
    """
    k_raw = np.asarray(k)
    x_raw = np.asarray(x, dtype=np.float64)
    scalar = k_raw.ndim == 0 and x_raw.ndim == 0
    k_arr = np.atleast_1d(k_raw)
    x_arr = np.atleast_1d(x_raw)

    kf, xf = np.broadcast_arrays(k_arr.astype(np.float64, copy=False), x_arr)
    kf = np.ascontiguousarray(kf)
    xf = np.ascontiguousarray(xf)
    out = np.empty(kf.shape, dtype=np.float64)

    small = kf < _SMALL_LIMIT
    if small.any():
        # 小计数：直接精确求值，ln(k!) 查表，不存在大数相消。
        ks = kf[small]
        xs = xf[small]
        out[small] = ks * np.log(xs) - xs - _LN_FACT[ks.astype(np.int64)]

    big = ~small
    if big.any():
        # 大计数：Stirling 改写，所有运算良态。
        kb = kf[big]
        xb = xf[big]
        d = xb - kb            # 期望与观测之差（题面域内量级仅几十）
        inv = 1.0 / kb
        z = d * inv            # u = (x-k)/k
        good = z > -1.0
        res = np.empty(kb.shape, dtype=np.float64)
        # 常规路径：先做 ln(1+u)-u 的小量相消，再乘 k，避免巨数相减。
        res[good] = (
            kb[good] * (np.log1p(z[good]) - z[good])
            - 0.5 * (_LOG_2PI + np.log(kb[good]))
            - _stirling_remainder(inv[good])
        )
        # 退化回退：x 相对 k 小到 1+u 舍入到 <= 0（题面正常域内不会发生）。
        # 此时结果量级巨大，直接用 Stirling 形式 k ln x - x - ln(k!) 近似即可，
        # 相对误差仍为 float64 舍入量级，且不产生 -inf/NaN。
        if not good.all():
            kb_b, xb_b, inv_b = kb[~good], xb[~good], inv[~good]
            lgamma_approx = (
                (kb_b + 0.5) * np.log(kb_b)
                - kb_b
                + 0.5 * _LOG_2PI
                + _stirling_remainder(inv_b)
            )
            res[~good] = kb_b * np.log(xb_b) - xb_b - lgamma_approx
        out[big] = res

    return float(out[0]) if scalar else out
