import os
for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
          "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[v] = "1"
import sys, math, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from scipy import stats
from scipy import __version__ as scipy_ver
import mpmath as mp
try:
    import threadpoolctl
    HAS_TP = True
except ImportError:
    HAS_TP = False
from poisson_score import poisson_logpmf

rng = np.random.default_rng(0)

# 1. 与 scipy.stats.poisson.logpmf 在中小 k 区域独立交叉验证
k = rng.integers(0, 1000, 5000)
x = np.maximum(k.astype(float) + rng.integers(-90, 91, 5000), 1.0)
mine = poisson_logpmf(k, x)
sp = stats.poisson.logpmf(k, x)
diff = np.abs(mine - sp)
with mp.workdps(55):
    ref = np.array([float(int(a) * mp.log(float(b)) - float(b) - mp.loggamma(int(a) + 1))
                    for a, b in zip(k, x)])
err_mine = np.abs(mine - ref)
err_sp = np.abs(sp - ref)
print(f"[scipy {scipy_ver}] k<1000, n=5000 max |mine - scipy| = {diff.max():.3e}")
print(f"  vs 55dps ref: mine max err={err_mine.max():.3e}, scipy max err={err_sp.max():.3e}")
assert diff.max() < 1e-10
assert err_mine.max() < 1e-12

# 2. 列表 / 标量 / 广播
a = poisson_logpmf([0, 1, 2, 3], [1.0, 1.0, 1.0, 1.0])
b = poisson_logpmf(np.array([0, 1, 2, 3]), np.float64(1.0))  # 广播
c = np.array([stats.poisson.logpmf(i, 1.0) for i in range(4)])
print("list input ok:", np.allclose(a, c), " broadcast ok:", np.allclose(b, c))
assert np.allclose(a, c) and np.allclose(b, c)
assert isinstance(poisson_logpmf(3, 2.0), float)

# 3. 极端输入不产生 NaN/inf（有限 x>0）
kk = np.array([20, 100, 10**6, 10**13], dtype=np.int64)
xx = np.array([1e-300, 1e300, 1.0, 1.0])
r = poisson_logpmf(kk, xx)
print("extreme inputs finite:", np.isfinite(r).all(), r)
assert np.isfinite(r).all()

# 4. 超大偏移 d：k=1e10, x=k+1e6 与 x=k- (k-1)
kk = np.array([10**10, 10**13, 10**13], dtype=np.int64)
xx = np.array([10**10 + 1e6, 10**13 - 100.0, 1.0])
r = poisson_logpmf(kk, xx)
print("large offsets finite:", np.isfinite(r).all())
assert np.isfinite(r).all()

# 5. 线程数确认
if HAS_TP:
    import threadpoolctl
    print("thread pools:", threadpoolctl.threadpool_info())
else:
    # numpy 运行时自身的检查
    try:
        from numpy.distutils import cpuinfo  # noqa
    except Exception:
        pass
    print("threadpoolctl unavailable; env vars set to 1, verify.py forces single-thread")

# 6. 计时抖动：10 批独立测量
f_rng = np.random.default_rng(17)
n = 300
big_k = f_rng.integers(10**10, 10**13, n)
big_x = np.maximum(big_k.astype(float) + f_rng.integers(-90, 91, n), 1.0)
_ = poisson_logpmf(big_k, big_x)
ts = []
for _ in range(10):
    t0 = time.perf_counter_ns()
    poisson_logpmf(big_k, big_x)
    ts.append((time.perf_counter_ns() - t0) / 1e6)
print("300-reading batch ms: min=%.4f median=%.4f max=%.4f" % (min(ts), np.median(ts), max(ts)))
print("ALL ROBUSTNESS CHECKS PASSED")
