"""Local verification entry point: ``/usr/local/bin/python3 verify.py``.

Compares the project implementation (``fastspec.power_spectrum``) against the
published reference ``B13.py`` on real runs, exercises boundary behaviour
(zero-length records, full-length records, windows straddling the true
boundaries, trailing non-zero padding) and checks the runtime target
(<= 1/10 of the same-machine per-record baseline).  Prints observed values and
exits non-zero on any failure.

The reference closes over the ``data``/``lengths`` tensors it built, so those
tensors are mutated in place when a case needs different contents.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from time import perf_counter_ns

import torch

torch.set_num_threads(1)

ROOT = Path(__file__).resolve().parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare(expected, got, atol=1e-8, rtol=1e-8):
    expected = torch.as_tensor(expected, dtype=torch.float64)
    got = torch.as_tensor(got, dtype=torch.float64)
    if tuple(expected.shape) != tuple(got.shape):
        return {"ok": False, "reason": "shape",
                "expected_shape": list(expected.shape), "got_shape": list(got.shape)}
    diff = (expected - got).abs()
    bound = atol + rtol * expected.abs()
    ratios = (diff / bound).reshape(-1)
    worst = int(ratios.argmax())
    tiny = torch.finfo(torch.float64).tiny
    return {
        "ok": bool(not (diff > bound).any()),
        "max_abs": float(diff.max()),
        "max_rel": float((diff / expected.abs().clamp_min(tiny)).max()),
        "n_violations": int((diff > bound).sum()),
        "worst_flat_index": worst,
        "expected_at_worst": float(expected.reshape(-1)[worst]),
        "got_at_worst": float(got.reshape(-1)[worst]),
    }


def plant_padding(data, lengths, seed):
    """Fill the trailing (non-audio) region with large non-zero values."""
    g = torch.Generator().manual_seed(seed)
    padded = data.clone()
    m = data.shape[1]
    filler = torch.randint(-10**6, 10**6, data.shape, generator=g).double()
    region = torch.arange(m)[None, :] >= lengths[:, None]
    padded[region] = filler[region]
    return padded


def main():
    B13 = _load("B13_reference", ROOT / "B13.py")
    impl = _load("fastspec", ROOT / "fastspec.py")

    observations = {}
    failures = []

    def record(name, ok, detail):
        observations[name] = detail
        if not ok:
            failures.append(name)

    # --- 1. Full agreement with the reference across seeds and tiers -------
    agreement = []
    for tier, seeds in ((0, [17, 42, 2024]), (1, [17, 99])):
        for seed in seeds:
            params, ref = B13.fixture(seed, tier)
            expected = ref()
            got = impl.power_spectrum(params["data"], params["lengths"],
                                      params["window"], params["step"])
            cmp = compare(expected, got)
            agreement.append({"tier": tier, "seed": seed, "shape": list(got.shape),
                              "n_records": int(got.shape[0]),
                              "values_head": [float(v) for v in got.reshape(-1)[:6].tolist()],
                              **cmp})
            if not cmp["ok"]:
                failures.append(f"agreement tier={tier} seed={seed}")
    record("reference_agreement", all(a["ok"] for a in agreement), agreement)

    # --- 2. Non-zero trailing padding must not change the output ----------
    padding = []
    for tier, seed in ((0, 123), (1, 7)):
        params, ref = B13.fixture(seed, tier)
        lengths = params["lengths"]
        padded = plant_padding(params["data"], lengths, seed + 5000)
        params["data"].copy_(padded)          # reference shares this tensor
        expected = ref()
        got = impl.power_spectrum(padded, lengths, params["window"], params["step"])
        m = padded.shape[1]
        cmp = compare(expected, got)
        padding.append({"tier": tier, "seed": seed,
                        "records_with_padding": int((lengths < m).sum()),
                        "padded_samples": int((torch.arange(m)[None, :]
                                                >= lengths[:, None]).sum()), **cmp})
        if not cmp["ok"]:
            failures.append(f"padding tier={tier} seed={seed}")
    record("padding_invariance", all(p["ok"] for p in padding), padding)

    # --- 3. Boundary cases ------------------------------------------------
    boundaries = []
    seed = 31
    params, ref = B13.fixture(seed, 1)       # (270, 180, 40), step = 13
    data, window, step, lengths = (params["data"], params["window"],
                                   params["step"], params["lengths"])
    n, m = data.shape
    cases = [
        ("all_zero_length", torch.zeros(n, dtype=torch.long)),
        ("all_full_length", torch.full((n,), m, dtype=torch.long)),
        ("single_sample", torch.ones(n, dtype=torch.long)),
        ("length_minus_one", torch.full((n,), m - 1, dtype=torch.long)),
    ]
    for label, new_lengths in cases:
        lengths.copy_(new_lengths)           # reference shares this tensor
        expected = ref()
        got = impl.power_spectrum(data, new_lengths, window, step)
        cmp = compare(expected, got)
        boundaries.append({"case": label,
                           "zero_value_count": int((expected == 0).sum()),
                           "total_elements": int(expected.numel()), **cmp})
        if not cmp["ok"]:
            failures.append(f"boundary {label}")

    # Records whose true edge is not on a window boundary / empty + full mix.
    mixed = torch.arange(n, dtype=torch.long) % (m + 1)
    lengths.copy_(mixed)
    expected = ref()
    got = impl.power_spectrum(data, mixed, window, step)
    cmp = compare(expected, got)
    all_zero = expected.sum(dim=-1) == 0
    boundaries.append({"case": "mixed_lengths", "shape": list(expected.shape),
                       "all_zero_rows": int(all_zero.sum()),
                       "nonempty_records": int((mixed > 0).sum()), **cmp})
    if not cmp["ok"]:
        failures.append("boundary mixed_lengths")
    record("boundaries", all(b["ok"] for b in boundaries), boundaries)

    # --- 4. Runtime target: <= 1/10 of the same-machine per-record baseline
    def median_ms(fn, repeat):
        readings = []
        for _ in range(repeat):
            start = perf_counter_ns()
            fn()
            readings.append((perf_counter_ns() - start) / 1e6)
        readings.sort()
        return readings[len(readings) // 2]

    params, ref = B13.fixture(17, 1)
    baseline_ms = median_ms(ref, 5)
    fast_ms = median_ms(lambda: impl.power_spectrum(params["data"], params["lengths"],
                                                    params["window"], params["step"]), 15)
    ratio = fast_ms / baseline_ms if baseline_ms > 0 else float("inf")
    timing = {"n_records": int(params["data"].shape[0]),
              "shape": list(impl.power_spectrum(params["data"], params["lengths"],
                                                params["window"], params["step"]).shape),
              "baseline_ms": baseline_ms, "fast_ms": fast_ms,
              "ratio": ratio, "limit": 0.1}
    record("timing", ratio <= 0.1, timing)

    # --- Report -----------------------------------------------------------
    print(json.dumps({"observations": observations, "failures": failures},
                     ensure_ascii=False, indent=2, allow_nan=False))
    if failures:
        print(f"FAILED: {', '.join(failures)}", file=sys.stderr)
        return 1
    print("OK: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
