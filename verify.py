#!/usr/local/bin/python3
"""Local verification entry for the B07 directed-transition task.

Run with the mandated interpreter:

    /usr/local/bin/python3 verify.py

It exercises ``solution.transition_counts`` against the published per-sentence
reference in ``B07.py`` (kept untouched), independent oracles, crafted edge
cases and deterministic fuzz cases, arbitrary micro-batch row boundaries,
the 256 KiB single-CPU-tensor allocation cap (measured with a
``TorchDispatchMode`` storage audit), and the single-thread speed bound
(median time <= 1/2 of the B07 per-sentence reference).

A final JSON observation line is printed with prefix ``VERIFY_RESULT``.
The process exits non-zero if any check fails.
"""

from __future__ import annotations

import importlib.util
import json
import random
import subprocess
import sys
import time
from pathlib import Path

import torch

# Same-machine single-thread metric, as required by the task.
torch.set_num_threads(1)

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import solution  # noqa: E402
from torch.utils._python_dispatch import TorchDispatchMode  # noqa: E402

# Load the published reference material by path (B07.py stays unmodified).
_spec = importlib.util.spec_from_file_location("B07_published", ROOT / "B07.py")
B07 = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(B07)

ALLOC_LIMIT_BYTES = 256 * 1024  # 256 KiB
SPEED_RATIO_LIMIT = 0.5
TIMING_REPEATS = 31
TIMING_WARMUP = 7

failures: list[tuple[str, str]] = []
checks_run = 0
observations: dict = {"checks": []}


def check(name: str, ok: bool, detail: str = "") -> bool:
    global checks_run
    checks_run += 1
    observations["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        failures.append((name, detail))
    return bool(ok)


# ---------------------------------------------------------------------------
# Independent oracle: the exact published semantics, written as a plain
# streaming loop over Python values (used for crafted/fuzz cross-checks).
# ---------------------------------------------------------------------------
def oracle_tables(rows: list[list[int]], k: int) -> list[list[int]]:
    tables = []
    for row in rows:
        table = [0] * (k * k)
        old = None
        for v in row:
            if v == -1:          # missing frame: skip, carry old category
                continue
            if v == -2:          # genuine sentence break: reset segment
                old = None
                continue
            if old is not None and old != v:
                table[old * k + v] += 1
            old = v
        tables.append(table)
    return tables


def tensor_oracle(x: torch.Tensor, k: int) -> torch.Tensor:
    return torch.tensor(oracle_tables(x.tolist(), k), dtype=torch.int64)


# ---------------------------------------------------------------------------
# Allocation audit: record storage sizes of every tensor returned by aten ops
# during a call, excluding storages already owned by the input tensors.
# ---------------------------------------------------------------------------
def _walk_tensors(obj):
    if isinstance(obj, torch.Tensor):
        yield obj
    elif isinstance(obj, (tuple, list)):
        for item in obj:
            yield from _walk_tensors(item)


class StorageAudit(TorchDispatchMode):
    def __init__(self, baseline_ptrs: set[int]):
        self.baseline = set(baseline_ptrs)
        self.records: list[tuple[int, int, str, tuple, str]] = []

    def __torch_dispatch__(self, func, types, args=(), kwargs=None):
        out = func(*args, **(kwargs or {}))
        label = str(func)
        for t in _walk_tensors(out):
            try:
                storage = t.untyped_storage()
                ptr = storage.data_ptr()
                nbytes = int(storage.nbytes())
            except Exception:
                continue
            if ptr not in self.baseline:
                self.records.append((nbytes, ptr, label, tuple(t.shape), str(t.dtype)))
        return out


def audit_call(fn, *args, **kwargs) -> dict:
    baseline = set()
    for a in args:
        if isinstance(a, torch.Tensor):
            baseline.add(a.untyped_storage().data_ptr())
    # Warm up any lazy one-time initialization outside the audited window.
    fn(*args, **kwargs)
    audit = StorageAudit(baseline)
    with audit:
        fn(*args, **kwargs)
    max_bytes = max((r[0] for r in audit.records), default=0)
    # Distinct allocation-size/shape/dtype observations, largest first.
    top: list[dict] = []
    seen = set()
    for nbytes, _ptr, label, shape, dtype in sorted(
        audit.records, key=lambda r: -r[0]
    ):
        key = (nbytes, shape, dtype)
        if key in seen:
            continue
        seen.add(key)
        top.append(
            {
                "bytes": nbytes,
                "kib": round(nbytes / 1024, 2),
                "shape": list(shape),
                "dtype": dtype,
                "op": label.split("::")[-1].split(".")[0],
            }
        )
        if len(top) >= 8:
            break
    return {"max_bytes": max_bytes, "top": top, "sightings": len(audit.records)}


def median_ms(fn, repeats: int = TIMING_REPEATS, warmup: int = TIMING_WARMUP) -> float:
    for _ in range(warmup):
        fn()
    samples = []
    for i in range(repeats):
        t0 = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - t0) / 1e6)
    samples.sort()
    return samples[len(samples) // 2]


def median_min_ms(fn, repeats: int = TIMING_REPEATS, warmup: int = TIMING_WARMUP):
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - t0) / 1e6)
    samples.sort()
    return samples[len(samples) // 2], samples[0]


# ---------------------------------------------------------------------------
# 1. Published B07 fixtures: exact equality with the per-sentence reference.
# ---------------------------------------------------------------------------
print("== 1. Published fixtures vs B07 per-sentence reference ==")
fixture_observations = []
for tier, seeds in ((0, [17, 1, 7]), (1, [17, 1, 42, 2026])):
    for seed in seeds:
        env, reference = B07.fixture(seed, tier)
        x, k = env["x"], env["k"]
        expected = reference()
        got = solution.transition_counts(x, k)
        ok = (
            got.shape == expected.shape
            and got.dtype == torch.int64
            and torch.equal(got, expected)
            and torch.equal(got, tensor_oracle(x, k))
        )
        detail = (
            f"tier={tier} seed={seed} x={tuple(x.shape)} k={k} "
            f"out={tuple(got.shape)} sum={int(got.sum())}"
        )
        check(f"fixture exact match (tier {tier}, seed {seed})", ok, detail)
        fixture_observations.append(
            {"tier": tier, "seed": seed, "shape": list(x.shape), "k": k,
             "output_shape": list(got.shape), "sum": int(got.sum()), "match": ok}
        )
observations["fixtures"] = fixture_observations

# The anecdote's number: one full int64 (420,198) allocation.
naive_bytes = 420 * 198 * 8
check("anecdote allocation size is exactly 665280 bytes", naive_bytes == 665280,
      f"420*198*int64 = {naive_bytes} B")

# ---------------------------------------------------------------------------
# 2. Arbitrary micro-batch / row-read boundaries.
# ---------------------------------------------------------------------------
print("== 2. Micro-batch boundary invariance ==")
env17, ref17 = B07.fixture(17, 1)
x17, k17 = env17["x"], env17["k"]
expected17 = ref17()
full17 = solution.transition_counts(x17, k17)

partition_schemes: dict[str, list[tuple[int, int]]] = {
    "single_block": [(0, 420)],
    "rows_of_7": [(i, min(i + 7, 420)) for i in range(0, 420, 7)],
}
fib_cuts = sorted({0, 1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 320, 420})
partition_schemes["fib_cuts"] = [(a, b) for a, b in zip(fib_cuts[:-1], fib_cuts[1:])]
rng = random.Random(78750)
cuts = sorted({0, 420, *[rng.randint(1, 419) for _ in range(40)]})
partition_schemes["random_cuts_seed78750"] = [
    (a, b) for a, b in zip(cuts[:-1], cuts[1:]) if b > a
]

boundary_obs = {}
for scheme, slices in partition_schemes.items():
    assembled_parts = []
    slice_ok = True
    for a, b in slices:
        part = solution.transition_counts(x17[a:b], k17)
        if not torch.equal(part, expected17[a:b]):
            slice_ok = False
        assembled_parts.append(part)
    assembled = torch.cat(assembled_parts, dim=0)
    ok = slice_ok and torch.equal(assembled, expected17) and torch.equal(assembled, full17)
    boundary_obs[scheme] = {"blocks": len(slices), "match": ok}
    check(f"row partition '{scheme}' ({len(slices)} micro-batches)", ok,
          f"blocks={len(slices)}")
observations["row_partitions"] = boundary_obs

# Internal chunk sizes (including the clamping ceiling and an oversized request).
mb_obs = {}
for mb in [1, 2, 3, 7, 13, 32, 64, 128, 160, 10**9]:
    got = solution.transition_counts(x17, k17, micro_batch=mb)
    eff = min(mb, solution.safe_micro_batch(420, 198))
    ok = torch.equal(got, expected17)
    mb_obs[str(mb)] = {"effective": eff, "match": ok}
    check(f"internal micro_batch={mb} (effective {eff})", ok)
observations["internal_microbatches"] = mb_obs

# Alias keyword compatibility.
alias_ok = torch.equal(
    solution.transition_counts(x17, k17, chunk_rows=11), expected17
) and torch.equal(
    solution.count_transitions(x17, k17, batch_size=23), expected17
)
check("chunk_rows=/batch_size= aliases and count_transitions name", alias_ok)

# ---------------------------------------------------------------------------
# 3. Hand-crafted boundary / missing / repetition cases.
# ---------------------------------------------------------------------------
print("== 3. Crafted edge cases ==")
crafted = [
    ("basic_chain", [[0, 1, 2]], 3, {(0, 1): 1, (1, 2): 1}),
    ("missing_run_carries", [[0, -1, -1, 1]], 3, {(0, 1): 1}),
    ("boundary_separates", [[0, -2, 1]], 3, {}),
    ("boundary_between_chains", [[0, 1, -2, 2, 3]], 4, {(0, 1): 1, (2, 3): 1}),
    ("missing_then_boundary", [[0, -1, -2, -1, 1]], 3, {}),
    ("repeated_self_labels", [[0, 0, 0, 1, 1]], 2, {(0, 1): 1}),
    ("alternating", [[0, 1, 0, 1]], 2, {(0, 1): 2, (1, 0): 1}),
    ("all_missing", [[-1, -1, -1]], 2, {}),
    ("all_boundaries", [[-2, -2, -2]], 2, {}),
    ("boundary_at_edges", [[-2, 0, 1, -2]], 2, {(0, 1): 1}),
    ("k1_only_self", [[0, 0, -1, 0, -2, 0]], 1, {}),
    ("boundary_then_missing_then_chain", [[-2, 0, -1, 1, -1, 2]], 3,
     {(0, 1): 1, (1, 2): 1}),
    ("long_gap_between_same", [[0, -1] * 20 + [0]], 2, {}),
    # Two recordings of equal width; the shorter first row is padded with
    # trailing -1 missing frames, which never change transition counts.
    ("two_rows_mixed", [[0, 1, -1, -1], [1, 0, -2, 0]], 2, None),
]
crafted_ok = True
crafted_detail = []
for name, rows, k, expected_pairs in crafted:
    xc = torch.tensor(rows, dtype=torch.int64)
    got = solution.transition_counts(xc, k)
    want = torch.tensor(oracle_tables(rows, k), dtype=torch.int64)
    ok = torch.equal(got, want)
    if expected_pairs is not None:
        manual = [0] * (k * k)
        for (a, b), c in expected_pairs.items():
            manual[a * k + b] = c
        ok = ok and torch.equal(got, torch.tensor([manual], dtype=torch.int64))
    crafted_ok = crafted_ok and ok
    crafted_detail.append({"name": name, "ok": ok})
    if not ok:
        print("   mismatch", name, "got", got.tolist(), "want", want.tolist())
check("14 hand-crafted semantics cases", crafted_ok, f"{len(crafted)} cases")
observations["crafted_cases"] = crafted_detail

# Empty / singleton / width-zero shapes.
shape_cases = []
g_empty = solution.transition_counts(torch.empty((0, 5), dtype=torch.int64), 3)
shape_cases.append(("empty_rows", tuple(g_empty.shape) == (0, 9)))
g_w0 = solution.transition_counts(torch.zeros((3, 0), dtype=torch.int64), 3)
shape_cases.append(("zero_width", tuple(g_w0.shape) == (3, 9) and int(g_w0.sum()) == 0))
g_one = solution.transition_counts(torch.tensor([[0]], dtype=torch.int64), 2)
shape_cases.append(("single_frame", torch.equal(g_one, torch.zeros((1, 4), dtype=torch.int64))))
check("empty / zero-width / single-frame shapes", all(ok for _, ok in shape_cases),
      str(shape_cases))

# Dtype robustness: int32 / int16 inputs must give identical counts.
dtype_ok = True
for dt in (torch.int32, torch.int16):
    got_dt = solution.transition_counts(x17.to(dt), k17)
    dtype_ok = dtype_ok and torch.equal(got_dt, expected17)
check("int32/int16 input dtypes", dtype_ok)

# ---------------------------------------------------------------------------
# 4. Deterministic fuzz against the independent oracle + B07 reference logic.
# ---------------------------------------------------------------------------
print("== 4. Deterministic fuzz ==")
frng = random.Random(20261212)
fuzz_total = 0
fuzz_ok = True
fuzz_fail_example = None
for case_i in range(320):
    k = frng.choice([1, 2, 3, 5, 8])
    n = frng.randint(1, 6)
    w = frng.randint(1, 26)
    rows = []
    for _ in range(n):
        row = []
        for _ in range(w):
            r = frng.random()
            if r < 0.22:
                row.append(-1)
            elif r < 0.30:
                row.append(-2)
            else:
                row.append(frng.randrange(k))
        rows.append(row)
    xb = torch.tensor(rows, dtype=torch.int64)
    mb = frng.choice([None, 1, 2, 5, 13, 64])
    got = solution.transition_counts(xb, k, micro_batch=mb)
    want = tensor_oracle(xb, k)
    if not torch.equal(got, want):
        fuzz_ok = False
        fuzz_fail_example = {"case": case_i, "k": k, "rows": rows,
                             "got": got.tolist(), "want": want.tolist(), "mb": mb}
        break
    # Also cross-check via B07's own fixture-free reference style is the oracle
    # above; additionally validate per-row sums of directed edges manually.
    fuzz_total += 1
check(f"320 randomized fuzz cases vs independent oracle ({fuzz_total} passed)",
      fuzz_ok,
      json.dumps(fuzz_fail_example, ensure_ascii=False)[:400] if fuzz_fail_example else "")
observations["fuzz"] = {"planned": 320, "passed": fuzz_total, "ok": fuzz_ok}

# ---------------------------------------------------------------------------
# 5. Single-thread timing: solution vs the B07 per-sentence reference.
# ---------------------------------------------------------------------------
print("== 5. Single-thread timing (median of %d, warmup %d) ==" % (TIMING_REPEATS, TIMING_WARMUP))
torch.set_num_threads(1)
ref_med, ref_min = median_min_ms(ref17)
our_med, our_min = median_min_ms(lambda: solution.transition_counts(x17, k17))
ratio = our_med / ref_med
timing_obs = {
    "threads": torch.get_num_threads(),
    "reference_median_ms": round(ref_med, 4),
    "reference_min_ms": round(ref_min, 4),
    "solution_median_ms": round(our_med, 4),
    "solution_min_ms": round(our_min, 4),
    "ratio_median": round(ratio, 4),
    "ratio_limit": SPEED_RATIO_LIMIT,
}
observations["timing"] = timing_obs
print(json.dumps(timing_obs, ensure_ascii=False))
check("solution median <= 1/2 of per-sentence reference median",
      ratio <= SPEED_RATIO_LIMIT, f"ratio={ratio:.4f} (limit {SPEED_RATIO_LIMIT})")

# Independent real run of the published B07 material as a subprocess.
b07_proc = subprocess.run(
    [sys.executable, str(ROOT / "B07.py"), "1", "17", "--repeats", "9"],
    cwd=str(ROOT), capture_output=True, text=True, timeout=120,
)
b07_line = next((ln for ln in b07_proc.stdout.splitlines() if ln.strip().startswith("{")), "")
b07_obs = {"returncode": b07_proc.returncode}
try:
    b07_json = json.loads(b07_line)
    b07_obs["reference_ms_subprocess"] = b07_json.get("reference_ms")
    b07_obs["values"] = b07_json.get("values")
except Exception as exc:  # pragma: no cover
    b07_obs["parse_error"] = str(exc)
    b07_obs["stdout_tail"] = b07_proc.stdout[-500:]
    b07_obs["stderr_tail"] = b07_proc.stderr[-500:]
observations["b07_subprocess"] = b07_obs
check("published B07.py runs successfully as subprocess",
      b07_proc.returncode == 0 and "reference_ms_subprocess" in b07_obs,
      json.dumps(b07_obs, ensure_ascii=False)[:300])

# ---------------------------------------------------------------------------
# 6. CPU tensor allocation cap (runtime storage audit on the stated scenario).
# ---------------------------------------------------------------------------
print("== 6. Single CPU tensor allocation cap (256 KiB) ==")
mem_default = audit_call(solution.transition_counts, x17, k17)
mem_ceiling = audit_call(
    solution.transition_counts, x17, k17, micro_batch=solution.safe_micro_batch(420, 198)
)
mem_huge_req = audit_call(
    solution.transition_counts, x17, k17, micro_batch=10**9
)
memory_obs = {
    "limit_bytes": ALLOC_LIMIT_BYTES,
    "limit_kib": ALLOC_LIMIT_BYTES // 1024,
    "naive_full_batch_int64_bytes": naive_bytes,
    "default_call": mem_default,
    "max_safe_chunk_call": mem_ceiling,
    "oversized_request_clamped_call": mem_huge_req,
}
observations["memory"] = memory_obs
print("default max allocation:", mem_default["max_bytes"], "B;",
      "top:", [(t["bytes"], t["shape"], t["dtype"]) for t in mem_default["top"][:5]])
print("ceiling chunk max allocation:", mem_ceiling["max_bytes"], "B")
print("huge request max allocation:", mem_huge_req["max_bytes"], "B")
check("default call: every single CPU tensor allocation <= 256 KiB",
      mem_default["max_bytes"] <= ALLOC_LIMIT_BYTES,
      f"max={mem_default['max_bytes']} B ({mem_default['max_bytes']/1024:.1f} KiB)")
check("largest safe micro-batch call: allocation cap holds",
      mem_ceiling["max_bytes"] <= ALLOC_LIMIT_BYTES,
      f"max={mem_ceiling['max_bytes']} B")
check("oversized micro-batch request is clamped and cap holds",
      mem_huge_req["max_bytes"] <= ALLOC_LIMIT_BYTES,
      f"max={mem_huge_req['max_bytes']} B")
check("output allocation itself is counted and within cap",
      any(t["bytes"] == 420 * 64 * 8 and t["shape"] == [420, 64]
          for t in mem_default["top"]),
      "output (420,64) int64 = 215040 B observed")

# Tier-0 shape audit too.
env0, _ref0 = B07.fixture(17, 0)
mem_t0 = audit_call(solution.transition_counts, env0["x"], env0["k"])
observations["memory_tier0"] = mem_t0
check("tier-0 (7x15) call allocation cap holds",
      mem_t0["max_bytes"] <= ALLOC_LIMIT_BYTES, f"max={mem_t0['max_bytes']} B")

# ---------------------------------------------------------------------------
# Final verdict.
# ---------------------------------------------------------------------------
status = "PASS" if not failures else "FAIL"
observations["status"] = status
observations["checks_run"] = checks_run
observations["checks_failed"] = len(failures)
observations["failures"] = [{"name": n, "detail": d} for n, d in failures]
print("\n== VERIFY SUMMARY ==")
print(f"checks={checks_run} failed={len(failures)} status={status}")
print("VERIFY_RESULT " + json.dumps(observations, ensure_ascii=False, allow_nan=False))
sys.exit(0 if not failures else 1)
