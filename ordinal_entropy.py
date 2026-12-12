"""五点序型熵（ordinal-pattern entropy）的快速向量化实现。

序型定义与随题参考 ``S17.py`` 完全一致：对每个长度为 5 的滑动窗口，取窗口内
按观测值升序排列的**原始位置**序列（即 Python ``sorted(range(5), key=...)``
产生的排列）。窗口内出现并列值时，保留原始位置的先后次序（稳定排序口径），
因此同值观测仍可被原始位置区分。

熵为这些序型在全部 ``n - 4`` 个窗口上的香农熵，使用自然对数::

    H = -sum_k p_k * ln(p_k),   p_k = count_k / (n - 4)

输入中的高位整数（如 ``2**55``）是有效测量，全程按 int64 精确比较，不做浮点
量化。
"""

from __future__ import annotations

import argparse
import json
from time import perf_counter_ns

import numpy as np

__all__ = ["ordinal_pattern_entropy", "ORDINAL_ORDER"]

ORDINAL_ORDER = 5
# 基-5 位权；排列 (a,b,c,d,e) 唯一编码为 625a+125b+25c+5d+e
_WEIGHTS = (625, 125, 25, 5, 1)


def ordinal_pattern_entropy(x) -> float:
    """计算长度为 5 的序型在序列 ``x`` 上的自然对数香农熵。

    参数
    ----
    x: 一维整数序列（array_like，dtype 为任一 numpy 整数类型）。
       高位整数按精确值比较；并列值以原始位置破平。

    返回
    ----
    float
        序型直方图的香农熵（自然对数）。当窗口数少于 2（``n < 6``）时为 0.0；
        ``n < 5``（没有完整窗口）时同样返回 0.0。
    """
    arr = np.ascontiguousarray(x)
    if arr.ndim != 1:
        raise ValueError(f"输入必须是一维序列，收到 ndim={arr.ndim}")
    n = arr.shape[0]
    m = n - (ORDINAL_ORDER - 1)
    if m <= 0:
        return 0.0

    # 形状 (m, 5) 的滑动窗口视图，不复制数据。
    windows = np.lib.stride_tricks.sliding_window_view(arr, ORDINAL_ORDER)

    # 稳定排序：值相同时保留窗口内的原始位置，与参考的 Python sorted 口径一致。
    order = np.argsort(windows, kind="stable", axis=1)

    # 每个排列用基-5 整数唯一编码（5 个数字恰为 0..4 的排列，无进位冲突）。
    code = np.zeros(m, dtype=np.int64)
    for digit, weight in zip(range(ORDINAL_ORDER), _WEIGHTS):
        code += order[:, digit].astype(np.int64) * weight

    _, counts = np.unique(code, return_counts=True)
    p = counts.astype(np.float64) / np.float64(m)
    entropy = float(-np.sum(p * np.log(p)))
    # 单一序型时浮点求和可能产生 -0.0，归一为 0.0。
    return 0.0 if entropy == 0.0 else entropy


def _main() -> None:
    parser = argparse.ArgumentParser(description="五点序型熵（自然对数）")
    parser.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    parser.add_argument("seed", type=int, nargs="?", default=17)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()

    n = 55 if not args.tier else 95000
    rng = np.random.default_rng(args.seed)
    data = rng.integers(-5, 6, n, dtype=np.int64)
    if args.tier:
        data[::7] = 2 ** 55

    readings = []
    value = 0.0
    for _ in range(max(1, args.repeats)):
        start = perf_counter_ns()
        value = ordinal_pattern_entropy(data)
        readings.append((perf_counter_ns() - start) / 1e6)
    print(
        json.dumps(
            dict(
                shape=[1],
                values=[value],
                elapsed_ms=readings,
                n=n,
                seed=args.seed,
                tier=args.tier,
            ),
            ensure_ascii=False,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    _main()
