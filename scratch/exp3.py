import sys, math
from pathlib import Path as _SnapshotPath; sys.path.insert(0, str(_SnapshotPath(__file__).resolve().parents[1]))
import numpy as np
import mpmath as mp
from S01 import fixture

LOG2PI = math.log(2.0 * math.pi)
SMALL_LIMIT = 20.0

def stirling_terms(kf):
    # S(k): lgamma(k+1) = (k+0.5) ln k - k + 0.5 ln(2 pi) + S(k)
    inv = 1.0 / kf
    inv2 = inv * inv
    S = inv / 12.0
    S -= inv * inv2 / 360.0
    S += inv * inv2**2 / 1260.0
    S -= inv * inv2**3 / 1680.0
    S += inv * inv2**4 / 1188.0
    S -= 691.0 * inv * inv2**5 / 360360.0
    S += inv * inv2**6 / 156.0
    return S

def mine(k, x):
    k_arr = np.asarray(k)
    scalar = k_arr.ndim == 0
    k_arr = np.atleast_1d(k_arr).astype(np.int64)
    x_arr = np.atleast_1d(np.asarray(x, dtype=float))
    kf = k_arr.astype(float)
    out = np.empty(k_arr.shape, dtype=float)
    small = kf < SMALL_LIMIT
    if np.any(small):
        ks = kf[small]
        out[small] = ks * np.log(x_arr[small]) - x_arr[small] \
            - np.array([math.lgamma(v + 1.0) for v in ks.tolist()])
    big = ~small
    if np.any(big):
        kb = kf[big]
        xb = x_arr[big]
        d = xb - kb
        out[big] = kb * np.log1p(d / kb) - d - 0.5 * (LOG2PI + np.log(kb)) - stirling_terms(kb)
    return float(out[0]) if scalar else out

def mpmath_ref(k, x, dps=55):
    with mp.workdps(dps):
        return np.array([float(int(a) * mp.log(float(b)) - float(b) - mp.loggamma(int(a) + 1))
                         for a, b in zip(np.asarray(k).ravel(), np.asarray(x).ravel())],
                        dtype=float)

worst_abs = 0.0
worst_rel = 0.0
for tier in (0, 1, 2):
    for seed in (1, 2, 3, 17, 42, 99, 123456, 7, 2024):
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
print("fixtures worst abs:", worst_abs, "worst rel:", worst_rel)

cases = []
for kk in [0, 1, 2, 5, 10, 19, 20, 21, 29, 30, 50, 100, 1000, 10**6, 10**10, 10**13]:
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

# scalar path
s = mine(np.int64(10**12), np.float64(10**12 + 37.0))
rr = mpmath_ref(np.array([10**12]), np.array([10**12 + 37.0]))[0]
print("scalar:", s, rr, abs(s - rr))
