#!/usr/bin/env python3
"""独立交叉验证：用 Python 集合参考实现复算题面字节预算，
与 src/sampler.js 的区间并集实现完全独立、互不相借。

运行：python3 tools/verify_budget.py
"""
W, H = 64, 48


def clip(rect):
    x, y, w, h = rect
    x0, y0 = max(x, 0), max(y, 0)
    x1, y1 = min(x + w - 1, W - 1), min(y + h - 1, H - 1)
    if x1 < x0 or y1 < y0:
        return None
    return x0, y0, x1 + 1, y1 + 1  # exclusive 坐标


def count_bytes(rects):
    y_bytes, uv_bytes = set(), set()
    for rect in rects:
        c = clip(rect)
        if c is None:
            continue
        x0, y0, x1, y1 = c
        for y in range(y0, y1):
            for x in range(x0, x1):
                y_bytes.add(y * W + x)
        cx0, cx1 = x0 // 2, (x1 + 1) // 2
        cy0, cy1 = y0 // 2, (y1 + 1) // 2
        uv_base = W * H
        for cy in range(cy0, cy1):
            for cx in range(cx0, cx1):
                off = uv_base + cy * W + cx * 2
                uv_bytes.add(off)
                uv_bytes.add(off + 1)
    return len(y_bytes), len(uv_bytes)


# 组 α 原生矩形：视图 (4,4)/(10,8)/(22,14) 8x8 + origin (14,12)
alpha = [(18, 16, 8, 8), (24, 20, 8, 8), (36, 26, 8, 8)]
# 组 β 原生矩形：竖屏视图 (2,2)/(14,2)/(8,20) 8x8 + origin (20,6)
beta = [(22, 8, 8, 8), (22, 20, 8, 8), (28, 26, 8, 8)]
# 边界：奇数起点 (19,19) 7x6；帧边缘 (58,42) 8x8；零面积 (68,52) 8x8
edge_odd = [(19, 19, 7, 6)]
edge_frame = [(58, 42, 8, 8), (88, 60, 8, 8)]
edge_zero = [(68, 52, 8, 8)]

cases = [
    ("组 α (预算252)", alpha, 252),
    ("组 β (预算288)", beta, 288),
    ("奇数起点跨块", edge_odd, 66),
    ("帧边缘裁剪", edge_frame, 54),
    ("零面积", edge_zero, 0),
]

ok = True
for name, rects, expect in cases:
    yb, uvb = count_bytes(rects)
    total = yb + uvb
    status = "OK " if total == expect else "BAD"
    if total != expect:
        ok = False
    print(f"{status} {name:16s} Y={yb:4d} UV={uvb:4d} 合计={total:4d} 期望={expect}")

slab_l = 42 * 28 + 42 * 14
slab_p = 28 * 42 + 28 * 21
print(f"{'OK ' if slab_l == 1764 and slab_p == 1764 else 'BAD'} 旧整片读取 横屏={slab_l} 竖屏={slab_p} 期望=1764")
ok = ok and slab_l == 1764 and slab_p == 1764

# 单框 96B 与去重明细
single_y, single_uv = count_bytes([(10, 10, 8, 8)])
print(f"{'OK ' if single_y == 64 and single_uv == 32 else 'BAD'} 单 8x8 框 Y={single_y} UV={single_uv} 期望 64/32")
ok = ok and single_y == 64 and single_uv == 32

ay, auv = count_bytes(alpha)
print(f"{'OK ' if ay == 168 and auv == 84 else 'BAD'} 组α 去重明细 Y={ay}(期望168) UV={auv}(期望84)")
ok = ok and ay == 168 and auv == 84

raise SystemExit(0 if ok else 1)
