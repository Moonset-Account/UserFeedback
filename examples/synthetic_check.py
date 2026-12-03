#!/usr/bin/env python3
"""Local synthetic-data validation for the near-field distance gate.

Runs curated hand-computed scenarios covering the normal path and every
boundary / interleaving case called out by the specification, plus an
independent differential check of the projection core against a generic
half-plane vertex enumeration oracle and deterministic ground-truth replay.

Run from the workspace root (or anywhere):

    python3 examples/synthetic_check.py

Only the Python standard library and the local ``nearfield`` package are used.
Exits non-zero if any check fails.
"""

from __future__ import annotations

import pathlib
import random
import sys
from fractions import Fraction as F

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nearfield import Interval, Verdict, assess_nearfield, project_wrap_combo  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f"  -- {detail}" if detail else ""))


def fmt_interval(iv: Interval) -> str:
    return f"[{iv.low}, {iv.high}]"


def fmt_union(report) -> str:
    if not report.intervals:
        return "∅"
    return " ∪ ".join(fmt_interval(iv) for iv in report.intervals)


def vertex_oracle(elapsed, *, tick_lo, tick_hi, speed, delay_lo, delay_hi):
    """Independent oracle: enumerate feasible intersections of constraint lines."""
    hv = speed / 2
    cons = [
        (F(1), F(0), -tick_lo),
        (F(-1), F(0), tick_hi),
        (F(0), F(1), F(0)),
    ]
    for e in elapsed:
        k = hv * F(e)
        cons.append((-k, F(1), hv * delay_hi))
        cons.append((k, F(-1), -hv * delay_lo))
    d_values = []
    for i in range(len(cons)):
        a1, b1, c1 = cons[i]
        for j in range(i + 1, len(cons)):
            a2, b2, c2 = cons[j]
            det = a1 * b2 - a2 * b1
            if det == 0:
                continue
            s = ((-c1) * b2 - b1 * (-c2)) / det
            d = (a1 * (-c2) - (-c1) * a2) / det
            if all(a * s + b * d + c >= 0 for a, b, c in cons):
                d_values.append(d)
    if not d_values:
        return None
    return Interval(min(d_values), max(d_values))


def curated_scenarios() -> None:
    print("\n== 1. 正常场景：两轮一致的近场核验（纳秒级合成数据） ==")
    ns = F(1, 10**9)
    delay_ns = (F(1, 10**8), F(1, 5 * 10**7))
    r = assess_nearfield(
        [(100, 300), (200, 400)],
        modulus=10**10,
        tick_seconds=ns,
        processing_delay=delay_ns,
        speed=F(300_000_000),
        max_wraps=0,
        admission_radius=F(30),
    )
    # Both rounds have E=200 ticks here (300-100 and 400-200).
    check(
        "两轮共同约束得到 [27, 57/2] m",
        r.intervals == (Interval(F(27), F(57, 2)),),
        f"U={fmt_union(r)}",
    )
    check("R=30 m 覆盖整个集合 -> ADMIT", r.verdict is Verdict.ADMIT, r.verdict.value)

    print("\n== 2. 边界：半径恰好等于可行上界（闭区间，算在内） ==")
    r = assess_nearfield(
        [(100, 300)], modulus=10**10, tick_seconds=ns,
        processing_delay=delay_ns, speed=F(300_000_000),
        max_wraps=0, admission_radius=F(57, 2),
    )
    check("R = 57/2 = 可行上界 -> ADMIT", r.verdict is Verdict.ADMIT, f"U={fmt_union(r)}")
    r = assess_nearfield(
        [(100, 300)], modulus=10**10, tick_seconds=ns,
        processing_delay=delay_ns, speed=F(300_000_000),
        max_wraps=0, admission_radius=F(57, 2) - F(1, 1000),
    )
    check(
        "R 比上界小 1/1000 -> 跨边界保守拒绝",
        r.verdict is Verdict.REJECT and r.relation.value == "straddle",
        f"U={fmt_union(r)} relation={r.relation.value}",
    )

    print("\n== 3. 共同时钟刻度范围（会话内同一 s） ==")
    r = assess_nearfield(
        [(100, 300)], modulus=10**10,
        tick_range=(F(9, 10**10), F(11, 10**10)),
        processing_delay=delay_ns, speed=F(300_000_000),
        max_wraps=0, admission_radius=F(63, 2),
    )
    check(
        "刻度范围 [0.9ns,1.1ns] -> U=[24, 63/2]",
        r.intervals == (Interval(F(24), F(63, 2)),), f"U={fmt_union(r)}",
    )
    check("R=31.5 恰为上界 -> ADMIT", r.verdict is Verdict.ADMIT)

    print("\n== 4. 回绕上界与交错区间带 ==")
    # M=10, W=1: A 的 E∈{5,15}, B 的 E∈{6,16}, delay∈[0,2].
    r = assess_nearfield(
        [(0, 5), (0, 6)], modulus=10, tick_seconds=F(1),
        processing_delay=(F(0), F(2)), speed=F(2),
        max_wraps=1, admission_radius=F(15),
    )
    expected = (Interval(F(4), F(5)), Interval(F(14), F(15)))
    check(
        "不同回绕组合给出交错并集 [4,5] ∪ [14,15]",
        r.intervals == expected, f"U={fmt_union(r)}",
    )
    check("4 个组合中 2 个可行", r.wrap_combinations_feasible == 2,
          f"tested={r.wrap_combinations_tested} feasible={r.wrap_combinations_feasible}")
    check("R=15 恰为最远带右端 -> ADMIT", r.verdict is Verdict.ADMIT)
    r = assess_nearfield(
        [(0, 5), (0, 6)], modulus=10, tick_seconds=F(1),
        processing_delay=(F(0), F(2)), speed=F(2),
        max_wraps=1, admission_radius=F(29, 2),
    )
    check("R=14.5 切入远带 -> STRADDLE/REJECT",
          r.verdict is Verdict.REJECT and r.relation.value == "straddle",
          f"relation={r.relation.value}")

    print("\n== 5. 同一刻度的联合约束（独立取刻度会错误放宽到 [1,8]） ==")
    r = assess_nearfield(
        [(0, 2), (0, 3)], modulus=1000, tick_range=(F(1), F(4)),
        processing_delay=(F(0), F(2)), speed=F(2),
        max_wraps=0, admission_radius=F(4),
    )
    check(
        "共享 s 耦合后 U=[1,4]（而非逐轮独立的 [1,8]）",
        r.intervals == (Interval(F(1), F(4)),), f"U={fmt_union(r)}",
    )
    check("R=4 边界 -> ADMIT", r.verdict is Verdict.ADMIT)

    print("\n== 6. 相互冲突的记录 -> 不可判定 ==")
    r = assess_nearfield(
        [(0, 2), (0, 3)], modulus=1000, tick_seconds=F(1),
        processing_delay=(F(0), F(0)), speed=F(2),
        max_wraps=0, admission_radius=F(100),
    )
    check("零时延下 E=2 与 E=3 无法共享 D",
          r.verdict is Verdict.UNDECIDABLE and r.intervals == (),
          f"verdict={r.verdict.value}")
    r = assess_nearfield(
        [(90, 10)], modulus=100, tick_seconds=F(1),
        processing_delay=(F(0), F(0)), speed=F(2),
        max_wraps=0, admission_radius=F(20),
    )
    check("b<a 且回绕上界 W=0 -> 无合法解释 -> UNDECIDABLE",
          r.verdict is Verdict.UNDECIDABLE, f"verdict={r.verdict.value}")

    print("\n== 7. 零刻度间隔与零半径边界 ==")
    r = assess_nearfield(
        [(7, 7)], modulus=100, tick_seconds=F(1, 1000),
        processing_delay=(F(0), F(0)), speed=F(2),
        max_wraps=0, admission_radius=F(0),
    )
    check("E=0、p=0 -> D=0；R=0 等号在内 -> ADMIT",
          r.verdict is Verdict.ADMIT and r.intervals == (Interval(F(0), F(0)),),
          f"U={fmt_union(r)}")

    print("\n== 8. 随机有理用例：主算法 vs 独立顶点预言机 ==")
    rng = random.Random(54678)
    mismatches = 0
    for trial in range(120):
        elapsed = [rng.randint(0, 60) for _ in range(rng.randint(1, 4))]
        s_lo = F(rng.randint(1, 5), rng.randint(1, 20))
        s_hi = s_lo + F(rng.randint(0, 8), rng.randint(1, 20))
        speed = F(rng.randint(1, 20))
        p_lo = F(rng.randint(0, 10), rng.randint(1, 10))
        p_hi = p_lo + F(rng.randint(0, 10), rng.randint(1, 10))
        got = project_wrap_combo(
            elapsed, tick_lo=s_lo, tick_hi=s_hi, speed=speed,
            delay_lo=p_lo, delay_hi=p_hi,
        )
        exp = vertex_oracle(
            elapsed, tick_lo=s_lo, tick_hi=s_hi, speed=speed,
            delay_lo=p_lo, delay_hi=p_hi,
        )
        if (got is None) != (exp is None) or (
            got is not None and (got.low != exp.low or got.high != exp.high)
        ):
            mismatches += 1
            print(f"  mismatch trial {trial}: elapsed={elapsed} got={got} oracle={exp}")
    check("120 组随机有理投影全部与顶点预言机一致", mismatches == 0,
          f"mismatches={mismatches}")


def main() -> int:
    print("Near-field conservative distance gate - synthetic validation")
    print(f"Python: {sys.version.split()[0]}")
    curated_scenarios()
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print(f"\n== SUMMARY: {passed}/{len(CHECKS)} checks passed ==")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
