import sys, math
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
import mpmath as mp

def ref55(k, x):
    with mp.workdps(55):
        return np.array([
            float(int(a) * mp.log(float(b)) - float(b) - mp.loggamma(int(a) + 1))
            for a, b in zip(np.asarray(k).ravel(), np.asarray(x).ravel())
        ])

LOG2PI = math.log(2.0 * math.pi)

def stirling(inv):
    i2 = inv * inv
    return (inv/12 - inv*i2/360 + inv*i2**2/1260 - inv*i2**3/1680
            + inv*i2**4/1188 - 691*inv*i2**5/360360 + inv*i2**6/156)

def form_A(k, x):
    # 当前形式：k*log1p(u) - d
    d = x - k
    u = d / k
    return k*np.log1p(u) - d - 0.5*(LOG2PI + np.log(k)) - stirling(1/k)

def form_B(k, x):
    # 改写：k*(log1p(u) - u)，让相消在乘法前完成
    d = x - k
    u = d / k
    return k*(np.log1p(u) - u) - 0.5*(LOG2PI + np.log(k)) - stirling(1/k)

def form_C(k, x):
    # 混合：|u| 大用 B，|u| 小用 A
    d = x - k
    u = d / k
    a = k*np.log1p(u) - d
    b = k*(np.log1p(u) - u)
    return np.where(np.abs(u) > 1e-4, b, a) - 0.5*(LOG2PI + np.log(k)) - stirling(1/k)

rng = np.random.default_rng(7)
# (k 量级, d 量级) 网格
grids = [
    (10**13, 90), (10**13, 10**6), (10**13, 10**9), (10**13, 10**12),
    (10**10, 90), (10**10, 10**6), (10**10, 10**9),
    (10**4, 90), (10**4, 10**3),
    (100, 90),
]
for kscale, dscale in grids:
    n = 400
    K = rng.integers(max(kscale, 2), kscale + max(kscale, 2), n).astype(float)
    D = rng.integers(-dscale, dscale + 1, n).astype(float)
    X = np.maximum(K + D, 1.0)
    r = ref55(K.astype(np.int64), X)
    out = []
    for f in (form_A, form_B, form_C):
        e = np.abs(f(K, X) - r)
        out.append(f"{e.max():.2e}")
    umax = np.max(np.abs((X - K) / K))
    print(f"k~{kscale:>13} d~{dscale:>10} |u|max={umax:.0e}  A={out[0]:>9} B={out[1]:>9} C={out[2]:>9}")
