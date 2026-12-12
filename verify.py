"""本地核验入口：/usr/local/bin/python3 verify.py

核验内容
--------
1. 用随题 S01.py 的 mpmath(55 位) 高精度基准，对 tier 0/1/2 多 seed 的全部
   读数逐项比较，绝对误差与相对误差容限均为 1e-9；
2. 边界与手工用例（k=0..大计数、x 取极端偏移）逐项比较；
3. 复现题面“台阶”症状：朴素 float 在相邻输入间输出恒定，本实现平滑；
4. 同机单线程整批 300 读数计时，中位用时不超过基准的 1/10。

任一核验失败则以非零状态码退出。
"""

# 必须在 import numpy 前生效，保证单线程。
import os
for _v in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ[_v] = "1"

import json
import math
import sys
import time
from pathlib import Path
from statistics import median

import numpy as np
import mpmath as mp

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from S01 import fixture  # noqa: E402
from poisson_score import poisson_logpmf  # noqa: E402

ABS_TOL = 1e-9
REL_TOL = 1e-9
FAILURES = []
OBSERVATIONS = {}


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def compare_array(name, got, ref):
    got = np.atleast_1d(np.asarray(got, dtype=np.float64))
    ref = np.atleast_1d(np.asarray(ref, dtype=np.float64))
    same_shape = got.shape == ref.shape
    abs_err = np.abs(got - ref)
    rel_err = abs_err / np.maximum(np.abs(ref), 1e-300)
    ok_abs = bool((abs_err <= ABS_TOL).all())
    ok_rel = bool((rel_err <= REL_TOL).all())
    worst_abs = float(abs_err.max()) if abs_err.size else 0.0
    worst_rel = float(rel_err.max()) if rel_err.size else 0.0
    n_bad_abs = int((abs_err > ABS_TOL).sum())
    n_bad_rel = int((rel_err > REL_TOL).sum())
    detail = (
        f"n={ref.size} worst_abs={worst_abs:.3e} worst_rel={worst_rel:.3e} "
        f"over_abs={n_bad_abs} over_rel={n_bad_rel}"
    )
    check(name, same_shape and ok_abs and ok_rel, detail)
    return worst_abs, worst_rel


def mpmath_direct(k_arr, x_arr):
    with mp.workdps(55):
        return np.array(
            [
                float(int(a) * mp.log(float(b)) - float(b) - mp.loggamma(int(a) + 1))
                for a, b in zip(np.asarray(k_arr).ravel(), np.asarray(x_arr).ravel())
            ],
            dtype=np.float64,
        )


print("=" * 72)
print("1. 随题 fixture：mpmath(55dps) 基准逐项比对（300 组大计数读数）")
print("=" * 72)
for tier in (0, 1, 2):
    for seed in (1, 2, 17, 42, 99, 123456):
        f, ref_fn = fixture(np.random.default_rng(seed), tier)
        k, x = f["k"], f["x"]
        with mp.workdps(55):
            ref = np.asarray(ref_fn(), dtype=np.float64)
        got = poisson_logpmf(k, x)
        wa, wr = compare_array(f"tier={tier} seed={seed:>6d}", got, ref)
        if tier == 1 and seed == 17:
            OBSERVATIONS["batch_300"] = {
                "shape": list(np.shape(got)),
                "values": [float(v) for v in np.asarray(got).ravel()],
                "worst_abs": wa,
                "worst_rel": wr,
            }

print()
print("=" * 72)
print("2. 边界 / 手工用例（含 k=0、阈值附近、极端偏移）")
print("=" * 72)
ks, xs = [], []
for kk in [0, 1, 2, 5, 10, 18, 19, 20, 21, 29, 30, 50, 100, 1000, 10**6, 10**10, 10**13]:
    for dd in (-90, -1, 0, 1, 90, 10**6):
        xx = max(float(kk) + float(dd), 1.0)
        ks.append(kk)
        xs.append(xx)
ks = np.array(ks)
xs = np.array(xs)
ref = mpmath_direct(ks, xs)
got = poisson_logpmf(ks, xs)
compare_array("boundary grid", got, ref)

# 标量与数组路径一致性
s0 = poisson_logpmf(0, 5.0)
s1 = poisson_logpmf(np.int64(10**12), np.float64(10**12 + 37.0))
s2 = poisson_logpmf(np.array([10**12]), np.array([10**12 + 37.0]))[0]
check("scalar k=0 -> -x", s0 == -5.0, f"got={s0}")
check("scalar/array path identical", s1 == s2, f"{s1} vs {s2}")
r_scalar = mpmath_direct(np.array([10**12]), np.array([10**12 + 37.0]))[0]
check("scalar matches 55dps reference",
      abs(s1 - r_scalar) <= ABS_TOL and
      abs(s1 - r_scalar) / abs(r_scalar) <= REL_TOL,
      f"got={s1!r} ref={r_scalar!r} abs_err={abs(s1-r_scalar):.3e}")

print()
print("=" * 72)
print("3. 台阶症状：k=5e12，x=k+d, d=-5..5")
print("=" * 72)
k_big = 5_000_000_000_000
ds = np.arange(-5, 6, dtype=np.float64)
x_big = np.float64(float(k_big)) + ds
naive = np.array([
    float(k_big) * math.log(float(v)) - float(v) - math.lgamma(float(k_big) + 1.0)
    for v in x_big
])
good = poisson_logpmf(np.full_like(x_big, k_big, dtype=np.int64), x_big)
ref_big = mpmath_direct(np.full_like(x_big, k_big, dtype=np.int64), x_big)
naive_steps = np.diff(naive)
good_steps = np.diff(good)
print(f"  朴素 float 相邻差: {np.unique(naive_steps).tolist()}")
print(f"  本实现  相邻差: {np.round(good_steps, 15).tolist()}")
check("naive 出现台阶（确认症状根因）", bool(np.all(naive_steps == 0.0)))
check("本实现相邻输入可区分", bool(np.all(good_steps != 0.0)))
compare_array("台阶点对高精度基准", good, ref_big)

print()
print("=" * 72)
print("4. 同机单线程整批 300 读数计时（中位值，含预热）")
print("=" * 72)
f17, ref_fn17 = fixture(np.random.default_rng(17), 1)
k17, x17 = f17["k"], f17["x"]

REPEATS = 31
# 预热（排除首次导入/分配开销）
with mp.workdps(55):
    _ = ref_fn17()
_ = poisson_logpmf(k17, x17)

ref_times, mine_times = [], []
for _ in range(REPEATS):
    t0 = time.perf_counter_ns()
    with mp.workdps(55):
        ref_batch = np.asarray(ref_fn17(), dtype=np.float64)
    ref_times.append((time.perf_counter_ns() - t0) / 1e6)

    t0 = time.perf_counter_ns()
    got_batch = poisson_logpmf(k17, x17)
    mine_times.append((time.perf_counter_ns() - t0) / 1e6)

ref_ms, mine_ms = median(ref_times), median(mine_times)
ratio = mine_ms / ref_ms
# 计时结果本身也必须与基准一致，防止“跑得快但算错”。
timing_abs = float(np.abs(np.asarray(got_batch) - ref_batch).max())
print(f"  基准 mpmath(55) 中位用时 : {ref_ms:.4f} ms")
print(f"  本实现        中位用时 : {mine_ms:.4f} ms")
print(f"  比值 : {ratio:.4f}  (要求 <= 0.1，加速 {ref_ms/mine_ms:.1f}x)")
print(f"  计时批次最大绝对误差 : {timing_abs:.3e}")
OBSERVATIONS["timing_ms"] = {
    "reference_median_ms": ref_ms,
    "implementation_median_ms": mine_ms,
    "ratio": ratio,
    "repeats": REPEATS,
}
check("用时不超过基准十分之一", ratio <= 0.1, f"ratio={ratio:.4f}")
check("计时批次结果仍在容限内", timing_abs <= ABS_TOL)

print()
print("=" * 72)
print("观测值（tier=1 seed=17，全部 300 读数，前 12 个）")
print("=" * 72)
print(json.dumps(OBSERVATIONS["batch_300"]["values"][:12], ensure_ascii=False))
print(f"全部 300 值已采集：worst_abs={OBSERVATIONS['batch_300']['worst_abs']:.3e}, "
      f"worst_rel={OBSERVATIONS['batch_300']['worst_rel']:.3e}")

print()
if FAILURES:
    print(f"核验失败：{len(FAILURES)} 项 -> {FAILURES}")
    sys.exit(1)
print("全部核验通过。")
sys.exit(0)
