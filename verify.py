"""Local verification entry point: /usr/local/bin/python3 verify.py

Runs the project implementation (``solution.py``) against the fixture and the
per-recording reference shipped in ``B01.py``, and checks the run metrics the
task states:

* exact agreement on every window reading (350 recordings x 150 windows =
  52,500 readings per request), including windows crossing either end and
  windows that only cover part of a recording;
* bit-identical results when a request is split into micro-batches and
  re-assembled by original position;
* single-threaded wall time at most 1/20 of the per-item reference;
* no single CPU tensor allocation above 512 KiB, output included.

Prints the observed values as JSON and exits non-zero on any failure.
"""

from __future__ import annotations

import json
import statistics
import sys
import time

import torch
from torch.utils._python_dispatch import TorchDispatchMode

torch.set_num_threads(1)

import B01  # noqa: E402  (the published reference fixture; kept untouched)
import solution  # noqa: E402

MAX_ALLOC_BYTES = 512 * 1024
SPEEDUP_TARGET = 20.0

failures: list[str] = []
observations: dict[str, object] = {}
checks = 0


def report(key: str, value) -> None:
    observations[key] = value
    print(json.dumps({key: value}, ensure_ascii=False, allow_nan=False))


def check(key: str, ok: bool, detail) -> None:
    global checks
    checks += 1
    report(key, {"pass": bool(ok), **detail})
    if not ok:
        failures.append(key)


# --------------------------------------------------------------------------
# Allocation audit: every CPU tensor a call produces, output included.
# --------------------------------------------------------------------------
class AllocationAudit(TorchDispatchMode):
    def __init__(self) -> None:
        super().__init__()
        self.max_bytes = 0
        self.max_op = None
        self.tensors = 0

    def __torch_dispatch__(self, func, types, args=(), kwargs=None):
        out = func(*args, **(kwargs or {}))
        for t in out if isinstance(out, (tuple, list)) else (out,):
            if isinstance(t, torch.Tensor) and t.device.type == "cpu":
                nbytes = t.numel() * t.element_size()
                self.tensors += 1
                if nbytes > self.max_bytes:
                    self.max_bytes = nbytes
                    self.max_op = str(func)
        return out


def audit(fn):
    with AllocationAudit() as a:
        out = fn()
    return out, a


# --------------------------------------------------------------------------
# Exactness against the published reference, several seeds and both tiers.
# --------------------------------------------------------------------------
EXACT_CASES = [(0, seed) for seed in (17, 0, 5)] + [
    (1, seed) for seed in (17, 0, 5, 42)
]

for tier, seed in EXACT_CASES:
    data, reference = B01.fixture(seed, tier)
    expected = reference()
    got = solution.solve(data)
    same_shape = tuple(got.shape) == tuple(expected.shape)
    mismatch = 0 if same_shape else -1
    if same_shape:
        mismatch = int((got != expected).sum())
    check(
        f"exact_tier{tier}_seed{seed}",
        same_shape and mismatch == 0,
        {
            "shape": list(got.shape),
            "readings": int(got.numel()),
            "mismatches": mismatch,
            "dtype": str(got.dtype),
        },
    )

# --------------------------------------------------------------------------
# Micro-batching with re-assembly by original position.
# --------------------------------------------------------------------------
data, reference = B01.fixture(17, 1)
expected = reference()
reader = solution.WindowReader(data["bounds"], data["value"])
total = expected.numel()
gen = torch.Generator().manual_seed(2026)
perm = torch.randperm(total, generator=gen)

micro_cases = {
    "batch512_inorder": reader.read_microbatched(data["span"], data["end"], batch=512),
    "batch1_inorder": reader.read_microbatched(data["span"], data["end"], batch=1),
    "batch7_permuted": reader.read_microbatched(
        data["span"], data["end"], batch=7, order=perm
    ),
    "batch4096_permuted": reader.read_microbatched(
        data["span"], data["end"], batch=4096, order=perm
    ),
    "batch70000_permuted": reader.read_microbatched(
        data["span"], data["end"], batch=70000, order=perm
    ),
}
for name, got in micro_cases.items():
    mismatch = int((got != expected).sum())
    check(
        f"microbatch_{name}",
        mismatch == 0,
        {"shape": list(got.shape), "mismatches": mismatch},
    )

# A permuted request must also match a single unbatched read bit for bit.
got_single = reader.read(data["span"], data["end"])
check(
    "microbatch_matches_single_read",
    torch.equal(got_single, expected)
    and all(torch.equal(v, got_single) for v in micro_cases.values()),
    {"mismatches": int((got_single != expected).sum())},
)

# --------------------------------------------------------------------------
# Edge cases: windows past either end, straddling both, partial coverage,
# zero-width and inverted windows, and a model that starts away from zero.
# Built independently of the fixture generator and checked with a scalar
# per-segment reference so the two computations share no code paths.
# --------------------------------------------------------------------------
def scalar_reference(bounds, value, lo, hi):
    out = []
    for b_row, v_row, l_row, r_row in zip(
        bounds.tolist(), value.tolist(), lo.tolist(), hi.tolist()
    ):
        row = []
        for l, r in zip(l_row, r_row):
            acc = 0
            for k in range(len(v_row)):
                a, b = b_row[k], b_row[k + 1]
                acc += max(0, min(b, r) - max(a, l)) * v_row[k]
            row.append(acc if r > l else 0)
        out.append(row)
    return torch.tensor(out, dtype=torch.int64)


edge_bounds = torch.tensor(
    [
        [0, 3, 3, 10, 21, 40],  # zero-width segment at 3
        [5, 9, 12, 30, 31, 60],  # starts away from zero
        [0, 1, 2, 3, 4, 5],
    ],
    dtype=torch.int64,
)
edge_values = torch.tensor(
    [[7, -4, 5, 0, -11], [3, 9, -2, 8, -6], [-5, 4, 0, 12, -1]],
    dtype=torch.int64,
)
edge_span = torch.tensor(
    [
        [-50, -7, 0, 3, 6, 21, 39, 40, 41, 10],
        [-3, 0, 5, 9, 11, 30, 31, 60, 61, 12],
        [0, 4, 4, 5, -1, 6, 2, 3, 1, 0],
    ],
    dtype=torch.int64,
)
edge_end = torch.tensor(
    [
        [-20, -3, 0, 3, 9, 25, 40, 45, 60, 3],
        [-1, 4, 8, 11, 12, 30, 31, 60, 100, 9],
        [0, 4, 5, 4, 6, -1, 3, 2, 0, 1],
    ],
    dtype=torch.int64,
)
edge_expected = scalar_reference(edge_bounds, edge_values, edge_span, edge_end)
edge_got = solution.window_readings(edge_bounds, edge_values, edge_span, edge_end)
check(
    "edge_windows_exact",
    torch.equal(edge_got, edge_expected),
    {
        "cases": [
            "far left",
            "left overlap",
            "zero width",
            "touch boundary",
            "right overlap",
            "past right end",
            "full extent",
            "straddle both ends",
            "recording starts at 5",
            "inverted window",
        ],
        "mismatches": int((edge_got != edge_expected).sum()),
        "got": edge_got.tolist(),
    },
)

# One window per recording (vector input) must agree with the [n, 1] form.
vec_got = solution.window_readings(
    edge_bounds, edge_values, edge_span[:, 0], edge_end[:, 0]
)
check(
    "vector_window_shape",
    vec_got.shape == (edge_bounds.shape[0], 1)
    and torch.equal(vec_got, edge_expected[:, :1]),
    {"shape": list(vec_got.shape), "got": vec_got.tolist()},
)

# Reject malformed models rather than silently mis-read them.
bad_model_rejected = False
try:
    solution.window_readings(edge_bounds, edge_values[:, :-1], edge_span, edge_end)
except ValueError:
    bad_model_rejected = True
check("rejects_bad_model_shape", bad_model_rejected, {})

# --------------------------------------------------------------------------
# Allocation ceiling on the real request (prefix build + read, output too).
# --------------------------------------------------------------------------
data, reference = B01.fixture(17, 1)
expected = reference()
_, audit_full = audit(lambda: solution.solve(data))
_, audit_reader = audit(
    lambda: solution.WindowReader(data["bounds"], data["value"]).read(
        data["span"], data["end"]
    )
)
out_bytes = int(expected.numel() * 8)
check(
    "allocation_ceiling",
    audit_full.max_bytes <= MAX_ALLOC_BYTES
    and audit_reader.max_bytes <= MAX_ALLOC_BYTES
    and out_bytes <= MAX_ALLOC_BYTES,
    {
        "limit_bytes": MAX_ALLOC_BYTES,
        "max_alloc_solve_bytes": audit_full.max_bytes,
        "max_alloc_solve_op": audit_full.max_op,
        "max_alloc_reader_bytes": audit_reader.max_bytes,
        "max_alloc_reader_op": audit_reader.max_op,
        "output_bytes": out_bytes,
        "tensors_solve": audit_full.tensors,
    },
)

# --------------------------------------------------------------------------
# Timing: single-threaded, our full request vs the per-item reference.
# --------------------------------------------------------------------------
def timed(fn, repeats):
    samples = []
    result = None
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        result = fn()
        samples.append((time.perf_counter_ns() - t0) / 1e6)
    return result, statistics.median(samples)


got_timed, ours_ms = timed(lambda: solution.solve(data), repeats=9)
_, ref_ms = timed(lambda: reference(), repeats=3)
ratio = ref_ms / ours_ms if ours_ms > 0 else float("inf")
check(
    "exact_under_timing",
    torch.equal(got_timed, expected),
    {"mismatches": int((got_timed != expected).sum())},
)
check(
    "speedup_at_least_20x",
    ratio >= SPEEDUP_TARGET,
    {
        "reference_ms": round(ref_ms, 4),
        "implementation_ms": round(ours_ms, 4),
        "speedup": round(ratio, 2),
        "target": SPEEDUP_TARGET,
        "threads": torch.get_num_threads(),
    },
)

report(
    "summary",
    {
        "checks": checks,
        "passed": checks - len(failures),
        "failed": len(failures),
        "failures": failures,
        "speedup": observations.get("speedup_at_least_20x", {}).get("speedup"),
        "max_alloc_bytes": observations.get("allocation_ceiling", {}).get(
            "max_alloc_solve_bytes"
        ),
    },
)

sys.exit(1 if failures else 0)
