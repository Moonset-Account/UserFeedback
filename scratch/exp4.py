import sys, math, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import mpmath as mp
from S01 import fixture
from exp3 import mine, mpmath_ref

# exhaustive small k sweep: k = 0..200, x from 1.0 up to k+500 and down to 1
ks = []
xs = []
for kk in range(0, 201):
    for dd in list(range(-min(kk, 200), 201)) + [500, 1000]:
        xx = float(kk) + float(dd)
        if xx >= 1.0:
            ks.append(kk)
            xs.append(xx)
ka = np.array(ks)
xa = np.array(xs)
r = mpmath_ref(ka, xa)
m = mine(ka, xa)
abserr = np.abs(m - r)
relerr = abserr / np.maximum(np.abs(r), 1e-300)
print("small-k sweep n =", len(ka), "worst abs:", abserr.max(), "worst rel:", relerr.max())
i = int(np.argmax(abserr))
print("  at k=", int(ka[i]), "x=", xa[i], "got", m[i], "ref", r[i])

# staircase demo of naive float eval on large inputs (the problem statement symptom)
k = 5_000_000_000_000
vals = []
for d in range(-5, 6):
    x = float(k) + float(d)
    naive = float(k) * math.log(x) - x - math.lgamma(float(k) + 1.0)
    good = mine(np.int64(k), np.float64(x))
    vals.append((d, naive, good))
print("\nstaircase demo (k=5e12):")
prev_n = prev_g = None
for d, n, g in vals:
    dn = "" if prev_n is None else f"  dNaive={n-prev_n:+.2e}"
    dg = "" if prev_g is None else f"  dGood={g-prev_g:+.2e}"
    print(f"  d={d:+3d} naive={n:.10f}{dn}   good={g:.10f}{dg}")
    prev_n, prev_g = n, g
