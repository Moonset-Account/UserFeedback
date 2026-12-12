import sys, math
from pathlib import Path as _SnapshotPath; sys.path.insert(0, str(_SnapshotPath(__file__).resolve().parents[1]))
import numpy as np
import mpmath as mp
from S01 import fixture

LOG2PI = math.log(2.0 * math.pi)

def stirling_terms(kf):
    # S(k): lgamma(k+1) = (k+0.5) ln k - k + 0.5 ln(2 pi) + S(k)
    inv = 1.0 / kf
    inv2 = inv * inv
    t = inv / 12.0                # 1/(12 k)
    S = t
    t *= -3.5 * inv2              # -1/(360 k^3)
    S += t
    t *= -(1.0 / 7.0) * inv2      # 1/(1260 k^5)
    S += t
    t *= -0.75 * inv2             # -1/(1680 k^7)
    S += t
    t *= -(4.0 / 11.0) * inv2     # 1/(1188 k^9)
    S += t
    return S

def mine(k, x):
    k = np.asarray(k)
    x = np.asarray(x, dtype=float)
    kf = k.astype(float)
    d = x - kf
    u = d / kf
    res = kf * np.log1p(u) - d - 0.5 * (LOG2PI + np.log(kf)) - stirling_terms(kf)
    small = kf < 30.0
    if np.any(small):
        ks = kf[small] if res.ndim else kf
        xs = x[small] if res.ndim else x
        res_small = ks * np.log(xs) - xs - np.array([math.lgamma(v + 1.0) for v in ks.ravel()]).reshape(ks.shape)
        if res.ndim:
            res[small] = res_small
        elif small:
            res = float(res_small)
    return res

def mpmath_ref(k, x, dps=55):
    with mp.workdps(dps):
        return np.array([float(int(a) * mp.log(float(b)) - float(b) - mp.loggamma(int(a) + 1))
                         for a, b in zip(np.asarray(k).ravel(), np.asarray(x).ravel())], dtype=float)

worst_abs = 0.0
worst_rel = 0.0
for tier in (0, 1, 2):
    for seed in (1, 2, 3, 17, 42, 99, 123456):
        f, ref = fixture(np.random.default_rng(seed), tier)
        k, x = f['k'], f['x']
        with mp.workdps(55):
            r = np.array(ref())
        m = np.atleast_1d(mine(k, x))
        abserr = np.abs(m - r)
        relerr = abserr / np.maximum(np.abs(r), 1e-300)
        worst_abs = max(worst_abs, abserr.max())
        worst_rel = max(worst_rel, relerr.max())
        if abserr.max() > 1e-9 or relerr.max() > 1e-9:
            idx = int(np.argmax(abserr))
            print("FAIL tier", tier, "seed", seed, "at", int(k[idx]), float(x[idx]),
                  "got", m[idx], "ref", r[idx], "abs", abserr[idx])
print("worst abs err over fixtures:", worst_abs)
print("worst rel err over fixtures:", worst_rel)

# boundary / hand-made cases
cases = []
for kk in [0, 1, 2, 5, 10, 29, 30, 31, 50, 100, 1000, 10**6, 10**10, 10**13]:
    for dd in (-90, -1, 0, 1, 90):
        xx = max(float(kk) + dd, 1.0)
        cases.append((kk, xx))
ka = np.array([c[0] for c in cases])
xa = np.array([c[1] for c in cases])
r = mpmath_ref(ka, xa)
m = mine(ka, xa)
abserr = np.abs(m - r)
relerr = abserr / np.maximum(np.abs(r), 1e-300)
print("boundary worst abs:", abserr.max(), "worst rel:", relerr.max())
bad = np.where((abserr > 1e-9) | (relerr > 1e-9))[0]
for i in bad[:10]:
    print("  BAD", int(ka[i]), float(xa[i]), "got", m[i], "ref", r[i])
