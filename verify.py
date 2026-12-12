#!/usr/bin/env python3
"""Local verification entry point for the B21 sign-count task.

Invocation (from the project root or anywhere)::

    /usr/local/bin/python3 verify.py

What it does
------------
1. Unit / boundary tests for the compact 2-bit sign packing, its inverse and
   the four category counters (all-zero, all-same-sign, opposite, one-side
   non-zero, hand-built partitions and a brute-force random property test).
2. Real end-to-end cross-checks: for every scenario case it runs the published
   reference ``B21.py`` (two real gloo CPU processes) as the oracle and runs
   the project implementation ``signcount.py`` (also two real gloo processes),
   then compares every one of the ``steps x 4`` counts on both ranks exactly.
3. Independent communication-metric observation: a metered two-process run
   wraps the actual ``dist.all_gather`` collective and records the dtype and
   element count of every submitted payload, asserting the two ranks' total
   64-bit words is at most 3200 for the 12-step x 4123-position case.

Every observed value is printed and written to ``verify_report.json``.  The
process exits non-zero if any check fails or an error escapes.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import torch  # noqa: E402
import torch.multiprocessing as mp  # noqa: E402

import signcount as sc  # noqa: E402

B21_PATH = ROOT / "B21.py"
SOLUTION_PATH = ROOT / "signcount.py"
REPORT_PATH = ROOT / "verify_report.json"

# (tier, seed) scenarios: tier 0 is the small boundary (4 x 89),
# tiers 1/2 are the headline 12 x 4123 metric; tier 2 adds the rank-1
# every-third-row sign perturbation from the reference.
E2E_CASES = [
    (0, 17),
    (1, 17),
    (1, 42),
    (2, 17),
    (2, 99),
]
METRIC_CASE = (1, 17)

CHECKS: list[dict] = []
REPORT: dict = {
    "command": f"{sys.executable} verify.py",
    "python": sys.version.split()[0],
    "python_executable": sys.executable,
    "torch": torch.__version__,
    "root": str(ROOT),
    "checks": CHECKS,
    "unit": {},
    "end_to_end": [],
    "metered": None,
    "summary": {},
}


def check(name: str, ok: bool, detail: str = "") -> bool:
    """Record and print one check; returns the boolean outcome."""
    CHECKS.append({"name": name, "ok": bool(ok), "detail": detail})
    tag = "PASS" if ok else "FAIL"
    line = f"[{tag}] {name}"
    if detail:
        line += f" -- {detail}"
    print(line, flush=True)
    return bool(ok)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Pure unit / boundary tests (no distributed runtime)
# ---------------------------------------------------------------------------

def brute_force_counts(s0: torch.Tensor, s1: torch.Tensor) -> list[list[int]]:
    """Straight nested-loop oracle for the four categories."""
    steps, m = s0.shape
    out = [[0, 0, 0, 0] for _ in range(steps)]
    for i in range(steps):
        for j in range(m):
            a = int(s0[i, j])
            b = int(s1[i, j])
            if a > 0 and b > 0:
                out[i][0] += 1
            elif a < 0 and b < 0:
                out[i][1] += 1
            elif (a > 0 and b < 0) or (a < 0 and b > 0):
                out[i][2] += 1
            elif (a != 0) != (b != 0):
                out[i][3] += 1
            # both zero: deliberately uncounted
    return out


def run_unit_tests() -> dict:
    print("\n=== 1. Unit / boundary tests (in-process) ===", flush=True)
    obs: dict = {}

    # --- 1a. Reference material preserved and importable project module ----
    check("B21.py reference material present", B21_PATH.is_file(), str(B21_PATH))
    if B21_PATH.is_file():
        digest = sha256_of(B21_PATH)
        obs["B21_sha256"] = digest
        print(f"      B21.py sha256={digest}")
    check("signcount.py implementation present", SOLUTION_PATH.is_file())

    # --- 1b. Pack/unpack round trips over boundary lengths -----------------
    lengths = [0, 1, 2, 30, 31, 32, 61, 62, 63, 64, 89, 356, 4123, 49476]
    gen = torch.Generator().manual_seed(20261212)
    roundtrip_ok = True
    details = []
    for n in lengths:
        signs = torch.randint(-1, 2, (n,), generator=gen, dtype=torch.int64)
        packed = sc.pack_signs(signs)
        decoded = sc.unpack_signs(packed, n)
        ok = packed.dtype == torch.int64 and torch.equal(decoded, signs)
        expected_w = sc.packed_word_count(n)
        ok = ok and packed.numel() == expected_w
        # Our layout never sets bit 63 -> words stay non-negative int64.
        ok = ok and bool((packed >= 0).all())
        roundtrip_ok = roundtrip_ok and ok
        details.append(f"n={n}:W={packed.numel()}")
    check("pack/unpack round-trip (boundary lengths incl. 49476)", roundtrip_ok,
          "; ".join(details[:6]) + " ...")
    obs["roundtrip_lengths"] = lengths

    # Explicit code mapping check on a tiny vector.
    tiny = torch.tensor([-1, 0, 1, 1, -1, 0], dtype=torch.int64)
    p = sc.pack_signs(tiny)
    back = sc.unpack_signs(p, tiny.numel())
    check("code mapping -1->2, 0->0, +1->1", torch.equal(back, tiny),
          f"packed={p.tolist()} decoded={back.tolist()}")

    # --- 1c. Budget arithmetic for the headline shape ---------------------
    steps, m = sc.tier_dims(1)
    n = steps * m
    w = sc.packed_word_count(n)
    total = w * 2
    check("headline dims are 12 x 4123", (steps, m) == (12, 4123), f"got {(steps, m)}")
    check("headline payload exactly 1596 words/rank (31 codes/word divides 49476)",
          w == 1596 and n % sc.CODES_PER_WORD == 0,
          f"n={n} words_per_rank={w}")
    check("total submitted 64-bit words <= 3200",
          total <= sc.BUDGET_64BIT_WORDS_TOTAL,
          f"total={total} budget={sc.BUDGET_64BIT_WORDS_TOTAL} headroom={sc.BUDGET_64BIT_WORDS_TOTAL - total}")
    obs["headline_words_per_rank"] = w
    obs["headline_words_total"] = total
    obs["baseline_words_total"] = 2 * n

    # Tier-0 budget too.
    s0, m0 = sc.tier_dims(0)
    w0 = sc.packed_word_count(s0 * m0)
    check("tier-0 packing also within budget", 2 * w0 <= 3200,
          f"tier0 n={s0*m0} words/rank={w0} total={2*w0}")

    # --- 1d. Hand-built category boundary cases ----------------------------
    def expect_counts(name: str, a: torch.Tensor, b: torch.Tensor, expected: list[list[int]]):
        got = sc.four_counts(a, b).tolist()
        check(name, got == expected, f"got={got} expected={expected}")

    z = torch.zeros((3, 5), dtype=torch.int64)
    expect_counts("all zero -> four zero counters", z, z.clone(), [[0, 0, 0, 0]] * 3)

    ones = torch.ones((2, 4), dtype=torch.int64)
    expect_counts("both all-positive -> both-positive=m", ones, ones,
                  [[4, 0, 0, 0], [4, 0, 0, 0]])
    expect_counts("both all-negative -> both-negative=m", -ones, -ones,
                  [[0, 4, 0, 0], [0, 4, 0, 0]])
    expect_counts("opposite signs -> opposite=m", ones, -ones,
                  [[0, 0, 4, 0], [0, 0, 4, 0]])

    a_one = torch.zeros((1, 5), dtype=torch.int64)
    a_one[0, :3] = 1
    expect_counts("only rank0 non-zero -> one-side counter", a_one,
                  torch.zeros_like(a_one), [[0, 0, 0, 3]])
    b_one = torch.zeros((1, 5), dtype=torch.int64)
    b_one[0, 2:] = -1
    expect_counts("only rank1 non-zero (negative) -> one-side counter",
                  torch.zeros_like(b_one), b_one, [[0, 0, 0, 3]])

    # Seven-position partition covering every category plus both-zero.
    hand_a = torch.tensor([[1, -1, 1, -1, 1, 0, 0]], dtype=torch.int64)
    hand_b = torch.tensor([[1, -1, -1, 1, 0, -1, 0]], dtype=torch.int64)
    # pairs: ++ ; -- ; +- ; -+ ; +0 ; 0- ; 00  => [1,1,2,2]
    expect_counts("hand-built disjoint partition incl. both-zero exclusion",
                  hand_a, hand_b, [[1, 1, 2, 2]])

    # Partition invariant on the hand case: four counts + both-zero == m.
    counts = sc.four_counts(hand_a, hand_b)[0].tolist()
    both_zero = int(((hand_a == 0) & (hand_b == 0)).sum())
    check("four categories + both-zero cover all positions",
          sum(counts) + both_zero == hand_a.numel(),
          f"four_sum={sum(counts)} both_zero={both_zero} m={hand_a.numel()}")

    # --- 1e. Randomized property test against the brute-force oracle ------
    pg = torch.Generator().manual_seed(987654321)
    prop_ok = True
    prop_detail = []
    for case_idx in range(40):
        steps = int(torch.randint(1, 9, (1,), generator=pg))
        m = int(torch.randint(1, 80, (1,), generator=pg))
        a = torch.randint(-1, 2, (steps, m), generator=pg, dtype=torch.int64)
        b = torch.randint(-1, 2, (steps, m), generator=pg, dtype=torch.int64)
        got = sc.four_counts(a, b).tolist()
        want = brute_force_counts(a, b)
        if got != want:
            prop_ok = False
            prop_detail.append(f"case{case_idx} shape={(steps,m)} got={got} want={want}")
            break
        # Packed round trip must preserve the matrices used for counting.
        pa = sc.unpack_signs(sc.pack_signs(a), a.numel()).reshape(steps, m)
        pb = sc.unpack_signs(sc.pack_signs(b), b.numel()).reshape(steps, m)
        if not (torch.equal(pa, a) and torch.equal(pb, b)):
            prop_ok = False
            prop_detail.append(f"case{case_idx} pack mismatch")
            break
    check("40 random shapes: four_counts equals brute force and pack round-trips",
          prop_ok, "; ".join(prop_detail) or "40 cases passed")
    obs["property_cases"] = 40

    REPORT["unit"] = obs
    return obs


# ---------------------------------------------------------------------------
# Real end-to-end runs against B21.py oracle and signcount.py implementation
# ---------------------------------------------------------------------------

def run_json_script(path: Path, tier: int, seed: int) -> tuple[list, str]:
    """Run a B21-style JSON-list script in two real gloo processes."""
    env = dict(os.environ)
    env["OMP_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    proc = subprocess.run(
        [sys.executable, str(path), str(tier), str(seed)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"{path.name} tier={tier} seed={seed} exited {proc.returncode}\n"
            f"STDOUT (tail): {proc.stdout[-1500:]}\n"
            f"STDERR (tail): {proc.stderr[-4000:]}"
        )
    payload = None
    for line in proc.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            payload = json.loads(stripped)
    if payload is None:
        payload = json.loads(proc.stdout)
    if not isinstance(payload, list) or len(payload) != 2:
        raise RuntimeError(f"{path.name} did not emit a 2-rank JSON list: {proc.stdout[-500:]}")
    return payload, proc.stderr


def run_end_to_end() -> dict:
    print("\n=== 2. End-to-end: real B21.py oracle vs signcount.py ===", flush=True)
    observations = []
    oracle_values = {}

    for tier, seed in E2E_CASES:
        label = f"tier={tier} seed={seed}"
        print(f"\n-- scenario {label} --", flush=True)
        ref, ref_err = run_json_script(B21_PATH, tier, seed)
        ours, ours_err = run_json_script(SOLUTION_PATH, tier, seed)

        steps = sc.tier_dims(tier)[0]
        m = sc.tier_dims(tier)[1]
        n = steps * m
        expected_w = sc.packed_word_count(n)

        case_obs = {"tier": tier, "seed": seed, "steps": steps, "m": m}

        # Oracle self-consistency (both published ranks agree).
        oracle_rank_agree = ref[0]["values"] == ref[1]["values"]
        check(f"B21 oracle both ranks agree ({label})", oracle_rank_agree)

        # Our two ranks must agree exactly (the core requirement).
        ours_rank_agree = ours[0]["values"] == ours[1]["values"]
        check(f"signcount both ranks agree exactly ({label})", ours_rank_agree,
              f"shape={ours[0].get('shape')}")

        # Exact count equality with the real reference run, per rank.
        match0 = ours[0]["values"] == ref[0]["values"]
        match1 = ours[1]["values"] == ref[1]["values"]
        check(f"signcount counts == B21 real run rank0 ({label})", match0,
              f"headline step0={ours[0]['values'][0]}")
        check(f"signcount counts == B21 real run rank1 ({label})", match1)

        # Shape and four columns per step.
        shape_ok = ours[0]["shape"] == [steps, 4] and all(
            len(row) == 4 for row in ours[0]["values"]
        )
        check(f"output shape is ({steps}, 4) with four counters ({label})", shape_ok)

        # Communication accounting from the real worker.
        w0 = int(ours[0]["input_words_for_communication"])
        w1 = int(ours[1]["input_words_for_communication"])
        total_field = int(ours[0]["communication_words_total"])
        comm_ok = (
            w0 == w1 == expected_w
            and total_field == w0 + w1 == 2 * expected_w
            and ours[0]["packed_dtype"] == "int64"
            and total_field <= sc.BUDGET_64BIT_WORDS_TOTAL
        )
        check(
            f"communication <= 3200 64-bit words ({label})",
            comm_ok,
            f"per_rank={w0} (formula={expected_w}), total={total_field}, "
            f"budget={sc.BUDGET_64BIT_WORDS_TOTAL}, baseline_total={2*int(ref[0]['input_words_for_communication'])}",
        )

        # Headline-specific exact metric values.
        if tier in (1, 2):
            metric_exact = (steps, m, w0, total_field) == (12, 4123, 1596, 3192)
            check(f"headline metric exact (12x4123 -> 1596/rank, 3192 total) ({label})",
                  metric_exact, f"observed w={w0} total={total_field}")

        # Count sanity: every counter is a non-negative int and partition holds
        # against the oracle's own totals only via the matched values.
        vals = ours[0]["values"]
        counts_nonneg = all(isinstance(v, int) and v >= 0 for row in vals for v in row)
        check(f"all four counts are non-negative integers ({label})", counts_nonneg)

        case_obs.update(
            {
                "oracle_rank_agree": oracle_rank_agree,
                "ours_rank_agree": ours_rank_agree,
                "matches_oracle_rank0": match0,
                "matches_oracle_rank1": match1,
                "words_per_rank": w0,
                "words_total": total_field,
                "budget": sc.BUDGET_64BIT_WORDS_TOTAL,
                "baseline_words_total": 2 * int(ref[0]["input_words_for_communication"]),
                "counts_rank0": vals,
                "stderr_tail_ours": ours_err[-300:] if ours_err else "",
            }
        )
        observations.append(case_obs)
        oracle_values[(tier, seed)] = ref[0]["values"]
        print(f"      observed counts rank0: {vals}", flush=True)
        print(f"      observed comm: {w0} words/rank, {total_field} total "
              f"(baseline {case_obs['baseline_words_total']})", flush=True)

    REPORT["end_to_end"] = observations
    REPORT["_oracle_values"] = {f"{k[0]},{k[1]}": v for k, v in oracle_values.items()}
    return {f"{t},{s}": oracle_values[(t, s)] for t, s in E2E_CASES}


# ---------------------------------------------------------------------------
# Instrumented real-collective communication measurement
# ---------------------------------------------------------------------------

def run_metered_check(oracle: dict) -> dict:
    print("\n=== 3. Metered two-process collective measurement (tier=1 seed=17) ===",
          flush=True)
    tier, seed = METRIC_CASE
    with tempfile.TemporaryDirectory(prefix="sc_verify_meter_") as directory:
        rendezvous = str(Path(directory) / "gloo_meter")
        mp.spawn(
            sc.metered_worker,
            args=(rendezvous, seed, tier, directory),
            nprocs=2,
            join=True,
        )
        records = [
            json.loads((Path(directory) / f"meter_{rank}.json").read_text())
            for rank in range(2)
        ]

    obs = {"records": records}
    check("metered run produced 2 rank records", len(records) == 2)

    all_ok = True
    for rec in records:
        rank = rec["rank"]
        inputs = rec["collective_inputs"]
        one_int64 = len(inputs) == 1 and inputs[0]["dtype"] == "int64"
        words = rec["measured_64bit_words"]
        numel = rec["packed_numel"]
        ok = one_int64 and words == numel == 1596
        all_ok = all_ok and ok
        check(f"rank {rank}: exactly one int64 all_gather payload of 1596 words",
              ok, f"inputs={inputs} packed_numel={numel}")

    total_measured = sum(int(r["measured_64bit_words"]) for r in records)
    check("instrumented total submitted 64-bit words <= 3200",
          total_measured <= sc.BUDGET_64BIT_WORDS_TOTAL,
          f"measured_total={total_measured}")
    obs["measured_words_total"] = total_measured

    expected = oracle[f"{tier},{seed}"]
    agree = all(r["values"] == expected and r["values"] == records[0]["values"]
                for r in records)
    check("metered protocol counts match B21 oracle and both ranks", agree,
          f"rank0 step0={records[0]['values'][0]}")
    obs["counts"] = records[0]["values"]

    # Compression headline.
    baseline_total = 2 * sc.tier_dims(tier)[0] * sc.tier_dims(tier)[1]
    ratio = baseline_total / total_measured
    obs["baseline_words_total"] = baseline_total
    obs["compression_ratio_x"] = round(ratio, 2)
    print(f"      OBSERVED communication: {total_measured} 64-bit words total "
          f"vs B21 baseline {baseline_total} ({ratio:.2f}x reduction)", flush=True)
    print(f"      OBSERVED headline counts: {records[0]['values']}", flush=True)

    REPORT["metered"] = obs
    return obs


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------

def main() -> int:
    print("=" * 78)
    print("B21 sign-count task — local verification")
    print(f"interpreter : {sys.executable} ({sys.version.split()[0]})")
    print(f"torch       : {torch.__version__}")
    print(f"workspace   : {ROOT}")
    print(f"budget      : {sc.BUDGET_64BIT_WORDS_TOTAL} 64-bit words total "
          f"(two ranks, 12 steps x {sc.METRIC_M} positions)")
    print("=" * 78, flush=True)

    try:
        run_unit_tests()
        oracle = run_end_to_end()
        run_metered_check(oracle)
    except Exception:
        print("\n[ERROR] verification harness raised an exception:", flush=True)
        traceback.print_exc()
        CHECKS.append({"name": "harness exception", "ok": False,
                       "detail": traceback.format_exc().splitlines()[-1]})

    passed = sum(1 for c in CHECKS if c["ok"])
    failed = sum(1 for c in CHECKS if not c["ok"])
    REPORT["summary"] = {
        "checks_total": len(CHECKS),
        "checks_passed": passed,
        "checks_failed": failed,
        "all_passed": failed == 0,
    }
    try:
        REPORT_PATH.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2))
        print(f"\nReport written: {REPORT_PATH}")
    except OSError as exc:
        print(f"\n[WARN] could not write report: {exc}")

    print("\n" + "=" * 78)
    if failed == 0:
        print(f"VERIFY RESULT: PASS  ({passed}/{len(CHECKS)} checks passed)")
        print("Observed headline metric: 3192/3200 64-bit words submitted in total;")
        print("all 12x4 four-count vectors match the real B21.py reference on both ranks.")
        print("=" * 78, flush=True)
        return 0
    print(f"VERIFY RESULT: FAIL  ({passed} passed, {failed} failed)")
    for c in CHECKS:
        if not c["ok"]:
            print(f"  FAILED: {c['name']} -- {c['detail']}")
    print("=" * 78, flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
