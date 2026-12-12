import os
for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
          "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[v] = "1"
import sys, math
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
import mpmath as mp
from poisson_score import poisson_logpmf

def within(got, ref, atol=1e-9, rtol=1e-9):
    got = np.asarray(got, dtype=np.float64)
    ref = np.asarray(ref, dtype=np.float64)
    ae = np.abs(got - ref)
    re_ = ae / np.maximum(np.abs(ref), 1e-300)
    # 题面口径：绝对与相对容限组合（np.allclose 语义）
    combined = ae <= atol + rtol * np.abs(ref)
    return ae, re_, combined

def ref55(k, x):
    with mp.workdps(55):
        return np.array([
            float(int(a) * mp.log(float(b)) - float(b) - mp.loggamma(int(a) + 1))
            for a, b in zip(np.asarray(k).ravel(), np.asarray(x).ravel())
        ])

# 1. 穷举 k = 0..500，x 取 1、k 附近、以及远离 k 的点
ks, xs = [], []
for kk in range(0, 501):
    for dd in set(list(range(-min(kk, 300), 301)) + [-kk, 1000, 5000]):
        xx = float(kk) + float(dd)
        if xx >= 1.0:
            ks.append(kk); xs.append(xx)
ks = np.array(ks); xs = np.array(xs)
r = ref55(ks, xs); g = poisson_logpmf(ks, xs)
ae, re_, ok = within(g, r)
print(f"exhaustive k<=500: n={len(ks)} worst_abs={ae.max():.3e} worst_rel={re_.max():.3e}")
assert ok.all()

# 2. 随机大计数，覆盖 1e10..1e13 与各种偏移（含题面域外的远偏移）
rng = np.random.default_rng(2024)
K = rng.integers(10**10, 10**13, 2000)
D = np.concatenate([rng.integers(-90, 91, 1500), rng.integers(-10**9, 10**9, 500)])
X = np.maximum(K.astype(float) + D.astype(float), 1.0)
r = ref55(K, X); g = poisson_logpmf(K, X)
ae, re_, ok = within(g, r)
in_domain = np.abs(D) <= 90
print(f"random big k:    n=2000 worst_abs={ae.max():.3e} worst_rel={re_.max():.3e}")
print(f"  域内 (|d|<=90) n={int(in_domain.sum())} worst_abs={ae[in_domain].max():.3e} "
      f"worst_rel={re_[in_domain].max():.3e}（双严格 1e-9）")
assert ok.all()
assert (ae[in_domain] <= 1e-9).all() and (re_[in_domain] <= 1e-9).all()

# 3. 阈值 k=32 附近逐点
base = np.arange(28, 37)
offs = np.array([-27, -5, -1, 0, 1, 5, 90, 500])
ks = np.repeat(base, len(offs))
xs = np.repeat(base.astype(float), len(offs)) + np.tile(offs.astype(float), len(base))
xs = np.maximum(xs, 1.0)
r = ref55(ks, xs); g = poisson_logpmf(ks, xs)
ae = np.abs(g - r)
print(f"threshold k~32:  n={len(ks)} worst_abs={ae.max():.3e}")
assert ae.max() <= 1e-9

# 4. 与 S01 输出格式直接对标：tier 1 seed 17 的前 12 值
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from S01 import fixture
f, ref_fn = fixture(np.random.default_rng(17), 1)
with mp.workdps(55):
    s01 = np.asarray(ref_fn())
mine = poisson_logpmf(f["k"], f["x"])
print("first-12 exact float equality vs S01 reference:",
      bool(np.array_equal(mine[:12], s01[:12])),
      "| bit-identical count =", int(np.sum(mine == s01)), "/ 300")
print("ALL EXHAUSTIVE CHECKS PASSED")
