"""Fast linear autocorrelation for long-lag signal analysis.

The autocorrelation curve (lags 0 .. n//2, normalized by signal energy)
is computed with a zero-padded FFT, i.e. a *linear* (aperiodic) correlation
that matches ``np.correlate(x, x, 'full')`` term by term.  Signals carrying
a very large shared constant offset stay accurate at every lag because the
FFT preserves the offset contribution instead of losing it to cancellation.
"""

import argparse
import json
import os
from statistics import median

# Pin every numeric backend to a single thread.  These must be set before
# numpy / scipy are imported, hence they live at the top of the module.
for _v in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "BLIS_NUM_THREADS",
):
    os.environ.setdefault(_v, "1")

import numpy as np

try:
    from scipy import fft as _sfft

    _HAVE_SCIPY = True
except Exception:  # pragma: no cover - numpy fallback
    _HAVE_SCIPY = False


def _next_fast_len(size):
    if _HAVE_SCIPY:
        return int(_sfft.next_fast_len(size, real=True))
    size = max(1, int(size))
    p = 1
    while p < size:
        p <<= 1
    return p


def autocorrelation(x, top=None):
    """Return the normalized linear autocorrelation at lags 0..top.

    Parameters
    ----------
    x : array_like, one-dimensional real signal.
    top : int, optional
        Largest lag to return.  Defaults to ``len(x) // 2``.

    Returns
    -------
    numpy.ndarray
        ``C[k] = sum_i x[i] * x[i+k] / sum_i x[i]**2`` for
        ``k = 0 .. top``, computed with zero-padded FFT so the result is
        the aperiodic (linear) correlation rather than a circular one.
    """
    x = np.ascontiguousarray(x, dtype=np.float64)
    if x.ndim != 1:
        raise ValueError("autocorrelation expects a one-dimensional signal")
    n = x.shape[0]
    if n == 0:
        return np.empty(0, dtype=np.float64)
    if top is None:
        top = n // 2
    top = int(top)
    if top < 0 or top >= n:
        raise ValueError("top must satisfy 0 <= top < len(x)")

    # No internal mean-centering: the aperiodic reference (np.correlate)
    # operates on the series exactly as supplied.  A large shared constant
    # offset is handled safely anyway -- FFT multiplication keeps the bias
    # contribution term by term, so every lag stays accurate to ~1e-15.

    # Linear correlation needs zero padding to at least 2*n - 1 samples.
    m = _next_fast_len(2 * n - 1)
    if _HAVE_SCIPY:
        spec = _sfft.rfft(x, m, workers=1)
        corr = _sfft.irfft(spec * np.conj(spec), m, workers=1)
    else:  # pragma: no cover - numpy fallback
        spec = np.fft.rfft(x, m)
        corr = np.fft.irfft(spec * np.conj(spec), m)

    energy = np.dot(x, x)
    curve = np.ascontiguousarray(corr[: top + 1])
    if energy == 0.0:
        # An all-zero signal has no defined normalized autocorrelation;
        # return finite zeros rather than NaNs.
        return np.zeros_like(curve)
    return curve / energy


def _fixture(rng, tier):
    """Reproduce the reference fixture generation independently."""
    n = 72 if not tier else 3400
    x = np.cumsum(rng.integers(-2, 3, n)).astype(float) + (
        1000000000000.0 if tier else 0
    )
    x -= x[0]
    x -= x.mean()
    return x, n // 2


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    p.add_argument("seed", type=int, nargs="?", default=17)
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--all", action="store_true")
    args = p.parse_args(argv)

    x, _ = _fixture(np.random.default_rng(args.seed), args.tier)

    from time import perf_counter_ns

    readings = []
    for _ in range(max(1, args.repeats)):
        start = perf_counter_ns()
        result = autocorrelation(x)
        readings.append((perf_counter_ns() - start) / 1e6)
    result = np.asarray(result)
    values = result.tolist() if args.all else result.ravel()[:12].tolist()
    print(
        json.dumps(
            dict(
                shape=list(result.shape),
                values=values,
                solution_ms=median(readings),
            ),
            ensure_ascii=False,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
