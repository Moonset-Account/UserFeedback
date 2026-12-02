"""测试共享辅助：独立参考卷积与随机链构造。

参考实现显式物化零填充画布，用最直白的双重循环做互相关，与被测实现
共享零代码路径，仅共享层参数的数学定义，用于交叉验证。
"""

from __future__ import annotations

import random

from tileconv import ChainSpec, Conv2DSpec


def reference_conv_layer(spec: Conv2DSpec, grid, in_rows, in_cols):
    """显式物化填充画布的参考单层卷积，返回输出 dict。"""
    out_rows, out_cols = spec.output_size(in_rows, in_cols)

    def padded_value(pr, pc):
        ir = pr - spec.pad_top
        ic = pc - spec.pad_left
        if 0 <= ir < in_rows and 0 <= ic < in_cols:
            return grid.get((ir, ic), 0)
        return 0

    result = {}
    for y in range(out_rows):
        for x in range(out_cols):
            total = spec.bias
            for ky, weight_row in enumerate(spec.weights):
                pr0 = y * spec.stride_rows + ky * spec.dilation_rows
                for kx, weight in enumerate(weight_row):
                    pc0 = x * spec.stride_cols + kx * spec.dilation_cols
                    total += weight * padded_value(pr0, pc0)
            result[(y, x)] = spec.clip_value(total)
    return result


def reference_run_full(chain: ChainSpec, image):
    from tileconv import analyze_chain

    grid = dict(image)
    rows, cols = chain.input_rows, chain.input_cols
    for analysis in analyze_chain(chain):
        grid = reference_conv_layer(analysis.spec, grid, rows, cols)
        rows, cols = analysis.output_rows, analysis.output_cols
    return grid


def make_image(rows, cols, seed):
    rng = random.Random(seed)
    return {
        (r, c): rng.randint(-9, 9)
        for r in range(rows)
        for c in range(cols)
    }


def make_spec(rng):
    k = rng.randint(1, 3)
    weights = tuple(
        tuple(rng.randint(-2, 2) for _ in range(k)) for _ in range(k)
    )
    use_clip = rng.choice((True, False))
    return Conv2DSpec(
        weights=weights,
        stride_rows=rng.choice((1, 1, 2)),
        stride_cols=rng.choice((1, 1, 2)),
        dilation_rows=rng.randint(1, 3),
        dilation_cols=rng.randint(1, 3),
        pad_top=rng.randint(0, 2),
        pad_bottom=rng.randint(0, 2),
        pad_left=rng.randint(0, 2),
        pad_right=rng.randint(0, 2),
        bias=rng.randint(-3, 3),
        clip_min=-12 if use_clip else None,
        clip_max=12 if use_clip else None,
    )


def make_chain(seed, max_depth=3, min_side=6, max_side=14):
    """构造一条参数合法、每层输出至少 1×1 的随机卷积链。"""
    rng = random.Random(seed)
    depth = rng.randint(1, max_depth)
    rows = rng.randint(min_side, max_side)
    cols = rng.randint(min_side, max_side)
    layers = []
    cur_r, cur_c = rows, cols
    for _ in range(depth):
        for _attempt in range(30):
            spec = make_spec(rng)
            try:
                next_r, next_c = spec.output_size(cur_r, cur_c)
            except Exception:
                continue
            if next_r >= 1 and next_c >= 1:
                layers.append(spec)
                cur_r, cur_c = next_r, next_c
                break
    return ChainSpec(rows, cols, tuple(layers))
