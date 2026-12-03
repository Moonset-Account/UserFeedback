"""随机合成数据上的交错链路属性测试。

用一个独立实现的「每个像素 -> 源坐标依赖集合」预言机，逐极核对引擎的
布尔影响掩码；并在大量随机交错的裁切/镜像/滤波/取样链上验证：
- 掩码与遮盖矩形的精确覆盖性质；
- 保密像素整体换值后导出阵列与掩码不变；
- dict 规格路径与对象路径结果一致；
- 输入阵列不被修改。
"""

import copy
import pathlib
import random
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grayscale_preview import (  # noqa: E402
    CropOp,
    FilterOp,
    MirrorOp,
    Rect,
    SampleOp,
    preview_image,
)


# ---------------------------------------------------------------------------
# 独立预言机：用源坐标 frozenset 依赖跟踪替代布尔 taint
# ---------------------------------------------------------------------------

def oracle_stage_masks(image, regions, chain):
    height, width = len(image), len(image[0])
    secret_grid = [[False] * width for _ in range(height)]
    for region in regions:
        for y in range(region.y0, region.y1):
            for x in range(region.x0, region.x1):
                secret_grid[y][x] = True

    deps = [[frozenset([(y, x)]) for x in range(width)] for y in range(height)]
    stage_masks = []

    def mask_of(current):
        return [
            [any(secret_grid[sy][sx] for sy, sx in cell) for cell in row]
            for row in current
        ]

    stage_masks.append(mask_of(deps))  # 初始（源坐标）掩码

    for op in chain:
        if isinstance(op, CropOp):
            deps = [row[op.x0:op.x1] for row in deps[op.y0:op.y1]]
        elif isinstance(op, MirrorOp):
            axis = op.canonical_axis()
            if axis == "horizontal":
                deps = [row[::-1] for row in deps]
            elif axis == "vertical":
                deps = deps[::-1]
            else:
                deps = [row[::-1] for row in deps[::-1]]
        elif isinstance(op, FilterOp):
            kh, kw = op.kernel_height, op.kernel_width
            ay, ax = op.anchors()
            h, w = len(deps), len(deps[0])
            new_deps = [[frozenset() for _ in range(w)] for _ in range(h)]
            for y in range(h):
                for x in range(w):
                    merged: set[tuple[int, int]] = set()
                    for ky in range(kh):
                        for kx in range(kw):
                            if op.kernel[ky][kx] == 0:
                                continue  # 与引擎一致：零权重位置忽略
                            sy = y + ky - ay
                            sx = x + kx - ax
                            sy = 0 if sy < 0 else h - 1 if sy >= h else sy
                            sx = 0 if sx < 0 else w - 1 if sx >= w else sx
                            merged |= deps[sy][sx]
                    new_deps[y][x] = frozenset(merged)
            deps = new_deps
        elif isinstance(op, SampleOp):
            ys = list(range(op.offset_y, len(deps), op.step_y))
            xs = list(range(op.offset_x, len(deps[0]), op.step_x))
            deps = [[deps[y][x] for x in xs] for y in ys]
        else:  # pragma: no cover
            raise AssertionError(f"未知操作 {op!r}")
        stage_masks.append(mask_of(deps))

    return stage_masks[1:], mask_of(deps)  # 每级输出掩码 + 最终掩码


# ---------------------------------------------------------------------------
# 随机场景生成
# ---------------------------------------------------------------------------

def random_scene(rng):
    h = rng.randint(3, 8)
    w = rng.randint(3, 8)
    image = [[rng.randint(0, 255) for _ in range(w)] for _ in range(h)]

    regions = []
    for _ in range(rng.randint(1, 3)):
        y0 = rng.randrange(0, h)
        y1 = rng.randrange(y0 + 1, h + 1)
        x0 = rng.randrange(0, w)
        x1 = rng.randrange(x0 + 1, w + 1)
        regions.append(Rect(y0, x0, y1, x1))

    chain = []
    ch, cw = h, w
    for _ in range(rng.randint(1, 5)):
        kind = rng.choice(["crop", "mirror", "filter", "filter", "sample"])
        if kind == "crop":
            y0 = rng.randrange(0, ch)
            y1 = rng.randrange(y0 + 1, ch + 1)
            x0 = rng.randrange(0, cw)
            x1 = rng.randrange(x0 + 1, cw + 1)
            chain.append(CropOp(y0, x0, y1, x1))
            ch, cw = y1 - y0, x1 - x0
        elif kind == "mirror":
            chain.append(MirrorOp(rng.choice(["horizontal", "vertical", "both"])))
        elif kind == "filter":
            kh = rng.choice([1, 2, 3])
            kw = rng.choice([1, 2, 3])
            kernel = [
                [rng.choice([0, 0, 0, 1, 1, 2, 3]) for _ in range(kw)]
                for _ in range(kh)
            ]
            chain.append(
                FilterOp(
                    kernel,
                    normalize=rng.choice([True, True, False]),
                    rounding=rng.choice(["half_up", "floor"]),
                )
            )
        else:
            sy = rng.randint(1, 3)
            sx = rng.randint(1, 3)
            oy = rng.randrange(0, ch)
            ox = rng.randrange(0, cw)
            chain.append(SampleOp(sy, sx, oy, ox))
            ch = len(range(oy, ch, sy))
            cw = len(range(ox, cw, sx))
    return image, regions, chain


def op_to_spec(op):
    if isinstance(op, CropOp):
        return {"op": "crop", **op.params()}
    if isinstance(op, MirrorOp):
        return {"op": "mirror", **op.params()}
    if isinstance(op, FilterOp):
        return {"op": "filter", **op.params()}
    if isinstance(op, SampleOp):
        return {
            "op": "sample",
            "step": [op.step_y, op.step_x],
            "offset": [op.offset_y, op.offset_x],
        }
    raise AssertionError(op)


class RandomInterleavingPropertyTests(unittest.TestCase):
    SEEDS = range(120)

    def test_all_seeds_against_oracle_and_invariance(self):
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                rng = random.Random(20261204 + seed)
                image, regions, chain = random_scene(rng)
                image_before = copy.deepcopy(image)

                result = preview_image(image, regions, chain, mask_gray=128)

                # 1) 输入不被修改
                self.assertEqual(image, image_before)

                # 2) 独立依赖集合预言机逐极核对掩码
                oracle_stages, oracle_final = oracle_stage_masks(image, regions, chain)
                self.assertEqual(
                    [stage.affected_mask for stage in result.stages],
                    oracle_stages,
                    msg=f"seed={seed} 某一级掩码与依赖预言机不一致",
                )
                self.assertEqual(result.mask, oracle_final)

                # 3) 导出语义
                for y in range(result.height):
                    for x in range(result.width):
                        if result.mask[y][x]:
                            self.assertEqual(result.pixels[y][x], 128)
                        else:
                            self.assertEqual(
                                result.pixels[y][x], result.final_values[y][x]
                            )

                # 4) 覆盖矩形精确覆盖且不相交
                occupied = [[False] * result.width for _ in range(result.height)]
                for rect in result.cover_rects:
                    for y in range(rect.y0, rect.y1):
                        for x in range(rect.x0, rect.x1):
                            self.assertFalse(occupied[y][x])
                            self.assertTrue(result.mask[y][x])
                            occupied[y][x] = True
                self.assertEqual(occupied, [row[:] for row in result.mask])

                # 5) 保密像素全部换值 -> 公开像素与遮盖范围一致
                changed = [row[:] for row in image]
                for region in regions:
                    for y in range(region.y0, region.y1):
                        for x in range(region.x0, region.x1):
                            changed[y][x] = image[y][x] + 1000 + 7 * y + 3 * x
                result_b = preview_image(changed, regions, chain, mask_gray=128)
                self.assertEqual(result_b.mask, result.mask)
                self.assertEqual(result_b.pixels, result.pixels)
                self.assertEqual(
                    [s.affected_mask for s in result_b.stages],
                    [s.affected_mask for s in result.stages],
                )

                # 6) dict 规格路径与对象路径结果一致
                spec_chain = [op_to_spec(op) for op in chain]
                result_dict = preview_image(image, [r.to_dict() for r in regions],
                                            spec_chain, mask_gray=128)
                self.assertEqual(result_dict.pixels, result.pixels)
                self.assertEqual(result_dict.mask, result.mask)


if __name__ == "__main__":
    unittest.main(verbosity=2)
