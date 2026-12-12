import sys, math
from pathlib import Path as _SnapshotPath; sys.path.insert(0, str(_SnapshotPath(__file__).resolve().parents[1]))
import numpy as np
import mpmath as mp
from S01 import fixture

def naive(a, b):
    return float(a) * math.log(float(b)) - float(b) - math.lgamma(float(a) + 1.0)

def stirling_terms(kf):
    # S(k): lgamma(k+1) = (k+0.5)ln k - k + 0.5 ln 2pi + S(k)
    inv = 1.0 / kf
    inv2 = inv * inv
    t = inv / 12.0            # 1/(12k)
    S = t
    t *= -inv2 / 30.0         # -1/(360 k^3)
    S += t
    t *= -inv2 * (30.0 / 21.0)  # 1/(1260 k^5)
    S += t
    t *= -inv2 * (21.0 / 4.0)   # -1/(1680 k^7)
    S += t
    t *= -inv2 * (4.0 / 11.0)   # 1/(1188 k^9)
    S += t
    return S

def mine(k, x):
    kf = k.astype(float)
    d = x - kf
    u = d / kf
    return kf * np.log1p(u) - d - 0.5 * np.log(2.0 * math.pi * kf) - stirling_terms(kf)

for tier, seed in ((0, 17), (1, 17), (2, 17)):
    f, ref = fixture(np.random.default_rng(seed), tier)
    k = f['k']
    x = f['x']
    with mp.workdps(55):
        r = np.array(ref())
    n = np.array([naive(int(a), float(b)) for a, b in zip(k, x)])
    m = mine(k, x)
    abs_n = np.abs(n - r)
    abs_m = np.abs(m - r)
    rel_m = abs_m / np.maximum(np.abs(r), 1e-300)
    print(f"tier={tier} n={len(k)} k range [{int(k.min())},{int(k.max())}]")
    print("  naive  abs err max=%.3e  mean=%.3e" % (abs_n.max(), abs_n.mean()))
    print("  mine   abs err max=%.3e  mean=%.3e ; rel err max=%.3e"
          % (abs_m.max(), abs_m.mean(), rel_m.max()))
