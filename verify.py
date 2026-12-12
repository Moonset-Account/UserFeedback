#!/usr/bin/env python3
"""Local verification entry point for this round's task.

Run from the project root::

    /usr/local/bin/python3 verify.py

It exercises the project implementation in ``solve.py`` against the published
reference material ``B27.py`` and prints every observed value it measured.  Any
failed assertion exits with a non-zero status.

Checks
------
1. exactness       batched result == B27 reference, bit for bit (tiers 0 and 1)
2. alignment       every graph evaluated on its own == the same row of the
                   360-graph batch == the single-graph model's node output
3. reordering      permuting the graphs and de-permuting the result reproduces
                   the original batch exactly
4. rebatching      evaluating arbitrary sub-batches (sizes 1, 5, 13, 97) and
                   concatenating them reproduces the original batch exactly
5. isolation       replacing one graph's active edge class changes only that
                   graph's nodes; its new row still matches the reference
6. heavy edges     duplicate (a, b) edges and negative weights are exact
7. timing          a single-threaded batch takes at most 1/10 of the per-graph
                   reference time
8. memory          one call allocates at most 320 KiB of CPU tensors,
                   output tensor included
"""

import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import torch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import B27                                      # published reference material
import solve                                    # implementation under test

BUDGET = 320 * 1024
KEY = ("a", "b", "ch", "active", "x", "weight")

RESULTS = []
FAILURES = []


def check(name, ok, observed):
    RESULTS.append(dict(check=name, ok=bool(ok), observed=observed))
    if not ok:
        FAILURES.append(name)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {json.dumps(observed, default=str)}")


def reference(payload):
    """The published reference, run over the whole payload graph by graph."""
    n = int(payload["n"]); v = int(payload["v"])
    a = payload["a"].reshape(n, -1); b = payload["b"].reshape(n, -1)
    ch = payload["ch"].reshape(n, -1); w = payload["weight"].reshape(n, -1)
    act = payload["active"].reshape(n, -1)
    rows = []
    for i in range(n):
        old = payload["x"].reshape(n, v)[i].tolist()
        ai = int(act[i][0])
        for _ in range(3):
            row = old.copy()
            for a0, b0, c, wv in zip(a[i].tolist(), b[i].tolist(), ch[i].tolist(), w[i].tolist()):
                if c == ai:
                    row[b0] += wv * old[a0]
            old = row
        rows.append(old)
    return torch.tensor(rows, dtype=torch.int64)


def ref_one(payload, i):
    return reference(sub(payload, [i]))[0]


def sub(payload, idx):
    """Extract graphs ``idx`` into a standalone payload."""
    out = dict(payload)
    idx = torch.as_tensor(idx, dtype=torch.long)
    for k in KEY:
        out[k] = payload[k][idx]
    out["n"] = int(idx.numel())
    return out


def b27_reference(seed, tier):
    _, fn = B27.fixture(seed, tier)
    return fn()


# --------------------------------------------------------------------------- #
# 1. exactness against the published reference
# --------------------------------------------------------------------------- #
print("== 1. exactness vs B27 reference ==")
EXACT = {}
for seed in (17, 5, 3):
    for tier in (0, 1):
        payload, _ = B27.fixture(seed, tier)
        expected = b27_reference(seed, tier)
        started = perf_counter_ns()
        got = solve.infer(payload)
        elapsed_ms = (perf_counter_ns() - started) / 1e6
        EXACT[(seed, tier)] = (payload, got, expected)
        check(
            f"exact tier{tier} seed{seed}",
            torch.equal(got, expected) and got.dtype == expected.dtype,
            dict(shape=list(got.shape), dtype=str(got.dtype),
                 equal=bool(torch.equal(got, expected)),
                 max_abs=int(expected.abs().max()), ms=round(elapsed_ms, 3)),
        )

# --------------------------------------------------------------------------- #
# 2. single-graph alignment (the "single-graph model reproduces 84-node output")
# --------------------------------------------------------------------------- #
print("== 2. single-graph vs batched alignment ==")
payload1, got1, exp1 = EXACT[(17, 1)]
per_graph_rows = [0, 1, 137, 200, 359]
alone = []
for i in per_graph_rows:
    row = solve.infer(sub(payload1, [i]))
    alone.append(bool(torch.equal(row[0], got1[i])) and bool(torch.equal(row[0], exp1[i])))
check("each graph alone == its batch row == reference",
      all(alone), dict(graphs=per_graph_rows, rows_match=alone))

# tier 0 is the literal single-graph model of the task; check it row by row
payload0, got0, exp0 = EXACT[(17, 0)]
rows0 = [bool(torch.equal(solve.infer(sub(payload0, [i]))[0], exp0[i]))
         for i in range(int(payload0["n"]))]
check("tier0 per-graph model output aligned", all(rows0),
      dict(graphs=int(payload0["n"]), rows_match=rows0))

# --------------------------------------------------------------------------- #
# 3. reordering then restoring gives back the original batch
# --------------------------------------------------------------------------- #
print("== 3. reorder round-trip ==")
for seed in (17, 5):
    payload, got, _ = EXACT[(seed, 1)]
    n = int(payload["n"])
    perm = torch.randperm(n, generator=torch.Generator().manual_seed(seed + 7))
    shuffled = sub(payload, perm)
    out = solve.infer(shuffled)
    restored = out[torch.argsort(perm)]
    check(f"reorder seed{seed}", torch.equal(restored, got),
          dict(equal=bool(torch.equal(restored, got)),
               perm_head=perm[:6].tolist(), n=n))

# --------------------------------------------------------------------------- #
# 4. re-batching: independent sub-batches concatenate back exactly
# --------------------------------------------------------------------------- #
print("== 4. re-batch and re-concatenate ==")
payload, got, _ = EXACT[(17, 1)]
n = int(payload["n"])
for size in (1, 5, 13, 97):
    pieces = [solve.infer(sub(payload, list(range(s, min(s + size, n)))))
              for s in range(0, n, size)]
    joined = torch.cat(pieces)
    check(f"rebatch size{size}", torch.equal(joined, got),
          dict(equal=bool(torch.equal(joined, got)), pieces=len(pieces)))

# --------------------------------------------------------------------------- #
# 5. changing one graph's effective edge class affects only that graph
# --------------------------------------------------------------------------- #
print("== 5. per-graph isolation of the active edge class ==")
target = 211
edited = {k: (v.clone() if torch.is_tensor(v) else v) for k, v in payload.items()}
edited["active"][target] = (int(edited["active"][target]) + 2) % 4
changed = solve.infer(edited)
others = torch.equal(changed[:target], got[:target]) and torch.equal(changed[target + 1:], got[target + 1:])
moved = not torch.equal(changed[target], got[target])
exact_row = torch.equal(changed[target], ref_one(edited, target))
check("active-class edit is isolated and exact", others and moved and exact_row,
      dict(graph=target, neighbours_unchanged=bool(others),
           row_changed=bool(moved), row_exact=bool(exact_row)))

# --------------------------------------------------------------------------- #
# 6. duplicate (a, b) edges plus negative weights
# --------------------------------------------------------------------------- #
print("== 6. duplicate edges with negative weights ==")
heavy = {k: (v.clone() if torch.is_tensor(v) else v) for k, v in payload.items()}
i = 9
heavy["a"][i][:6] = 3
heavy["b"][i][:6] = 7
heavy["ch"][i][:6] = heavy["active"][i][0]
heavy["weight"][i][:6] = torch.tensor([-2, -2, 1, 2, -1, -2])
heavy_out = solve.infer(heavy)
heavy_exp = reference(heavy)
neg_count = int((heavy["weight"] < 0).sum())
check("duplicate + negative-weight edges exact",
      torch.equal(heavy_out, heavy_exp),
      dict(equal=bool(torch.equal(heavy_out, heavy_exp)),
           duplicate_edges=6, negative_weights=neg_count,
           row_abs_max=int(heavy_exp[i].abs().max())))

# --------------------------------------------------------------------------- #
# 7. timing: single-threaded batch <= 1/10 of the per-graph reference
# --------------------------------------------------------------------------- #
print("== 7. timing: batch vs per-graph reference ==")
torch.set_num_threads(1)
for tier, (payload_t, got_t, _) in ((1, EXACT[(17, 1)]), (0, EXACT[(17, 0)])):
    _, ref_fn = B27.fixture(17, tier)
    ref_times = []
    for _ in range(3):
        started = perf_counter_ns()
        ref_fn()
        ref_times.append((perf_counter_ns() - started) / 1e6)
    ref_ms = median(ref_times)
    batch_times = []
    for _ in range(9):
        started = perf_counter_ns()
        solve.infer(payload_t)
        batch_times.append((perf_counter_ns() - started) / 1e6)
    batch_ms = median(batch_times)
    limit_ms = ref_ms / 10
    check(f"batch <= reference/10 tier{tier}", batch_ms <= limit_ms,
          dict(reference_ms=round(ref_ms, 2), batch_ms=round(batch_ms, 3),
               tenth_ms=round(limit_ms, 2), speedup=round(ref_ms / batch_ms, 1),
               threads=torch.get_num_threads()))

# --------------------------------------------------------------------------- #
# 8. CPU tensor allocation per call, output included
# --------------------------------------------------------------------------- #
print("== 8. per-call CPU tensor allocation ==")
from torch.profiler import ProfilerActivity, profile


def allocated_bytes(payload_t):
    solve.infer(payload_t)                                   # warm up
    with profile(activities=[ProfilerActivity.CPU], profile_memory=True) as prof:
        solve.infer(payload_t)
    events = [e for e in prof.events() if e.cpu_memory_usage]
    total = sum(e.cpu_memory_usage for e in events if e.cpu_memory_usage > 0)
    live = 0
    peak = 0
    for e in events:
        live += e.cpu_memory_usage
        peak = max(peak, live)
    return total, peak


for tier, (payload_t, got_t, _) in ((1, EXACT[(17, 1)]), (0, EXACT[(17, 0)])):
    total, peak = allocated_bytes(payload_t)
    out_bytes = got_t.numel() * got_t.element_size()
    check(f"allocation <= 320 KiB tier{tier}", total <= BUDGET,
          dict(total_bytes=total, total_kib=round(total / 1024, 1),
               peak_live_bytes=peak, output_bytes=out_bytes,
               budget_bytes=BUDGET, headroom_bytes=BUDGET - total))

# the scrub-batch path must also honour the budget for other shapes
for label, n_g, v_g, e_g in (("wide", 120, 300, 500), ("deep", 80, 40, 3000)):
    g = torch.Generator().manual_seed(41)
    p = dict(a=torch.randint(0, v_g, (n_g, e_g), generator=g),
             b=torch.randint(0, v_g, (n_g, e_g), generator=g),
             ch=torch.randint(0, 4, (n_g, e_g), generator=g),
             active=torch.randint(0, 4, (n_g, 1), generator=g),
             x=torch.randint(-2, 3, (n_g, v_g), generator=g),
             weight=torch.randint(-2, 3, (n_g, e_g), generator=g),
             n=n_g, v=v_g, e=e_g)
    total, peak = allocated_bytes(p)
    check(f"allocation <= 320 KiB shape-{label}", total <= BUDGET,
          dict(shape=[n_g, v_g, e_g], total_bytes=total,
               headroom_bytes=BUDGET - total))

# --------------------------------------------------------------------------- #
# summary
# --------------------------------------------------------------------------- #
print("== summary ==")
print(json.dumps(dict(checks=len(RESULTS),
                      passed=sum(1 for r in RESULTS if r["ok"]),
                      failed=[r["check"] for r in RESULTS if not r["ok"]]),
                 ensure_ascii=False))
if FAILURES:
    print(f"VERIFY FAILED: {len(FAILURES)} check(s): {FAILURES}")
    sys.exit(1)
print("VERIFY OK")
