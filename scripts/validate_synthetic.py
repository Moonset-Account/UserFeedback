#!/usr/bin/env python3
"""Offline synthetic validation evidence for call_eval.

Runs, with only the Python standard library and local synthetic data:

1. Hand-computed boundary / interleaving assertions (same-minute
   receipt-before-escalation, shared-switch persistence, distinct-person
   rule, horizon edges).
2. DP-vs-enumeration exact agreement on the built-in two-plan demo.
3. A seeded Monte Carlo cross-check of the exact demo curve.

Run from the workspace root::

    python3 scripts/validate_synthetic.py
"""

from __future__ import annotations

import random
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import call_eval as ce  # noqa: E402

F = Fraction
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(condition), detail))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))


def hand_checks() -> None:
    roles = ("主责", "独立复核")

    # 1. Same-minute receipt suppresses the escalation (probabilistic tie).
    plan = {"name": "tie", "rounds": [
        {"name": "r1", "at": 0, "contacts": ["A"]},
        {"name": "esc", "at": 2, "contacts": ["B"], "backup": {"watch": ["A"]}},
    ]}
    members = {"A": ["主责"], "B": ["独立复核"]}
    delays = {"A": {"2": "1/2", "3": "1/2"}, "B": {"0": "1"}}
    scn = ce.build_scenario(plan, members, delays, required_roles=roles)
    dp = ce.evaluate(scn, method="dp")
    en = ce.evaluate(scn, method="enumerate")
    check("tie: dp/enum curves identical", dp.cumulative == en.cumulative)
    check("tie: C(2)=0 (receipt at minute 2 beats escalation)", dp.cumulative[2] == F(0),
          str(dp.cumulative[2]))
    check("tie: C(3)=1/2", dp.cumulative[3] == F(1, 2), str(dp.cumulative[3]))
    check("tie: P(none)=1/2", dp.no_success_probability == F(1, 2),
          str(dp.no_success_probability))
    check("tie deterministic d=2 -> no assembly",
          ce.simulate_world(scn, {}, {"A": 2, "B": 0}) is None)
    check("tie deterministic d=3 -> assembly at 3",
          ce.simulate_world(scn, {}, {"A": 3, "B": 0}) == 3)

    # 2. Shared switch persists across rounds; exact rational arithmetic.
    plan2 = {"name": "shared", "rounds": [
        {"name": "r1", "at": 0, "contacts": ["A", "B"]},
        {"name": "r2", "at": 2, "contacts": ["A"]},
    ]}
    members2 = {"A": ["主责"], "B": ["独立复核"]}
    delays2 = {"A": {"1": "1"}, "B": {"0": "1"}}
    switches2 = [{"id": "P", "fault_probability": "1/2",
                  "affects": [["r1", "A"], ["r2", "A"]]}]
    res2 = ce.evaluate_plan(plan2, members2, delays2, switches2,
                            required_roles=roles, method="enumerate")
    check("shared switch: C(1)=1/2 (persistent draw, not per-call)",
          res2.cumulative[1] == F(1, 2), str(res2.cumulative[1]))
    check("shared switch: C(10)=1/2", res2.cumulative[10] == F(1, 2))

    # 3. Repeated calls to one person never count as two guarantees.
    plan3 = {"name": "same", "rounds": [
        {"name": "r1", "at": 0, "contacts": ["M"]},
        {"name": "r2", "at": 1, "contacts": ["M"]},
    ]}
    members3 = {"M": ["主责", "独立复核"]}
    res3 = ce.evaluate_plan(plan3, members3, {"M": {"0": "1"}},
                            required_roles=roles, method="dp")
    check("same person holding both roles -> C(10)=0", res3.cumulative[10] == F(0))

    # 4. Horizon edges.
    plan4 = {"name": "horizon", "rounds": [
        {"name": "r1", "at": 0, "contacts": ["A", "B"]},
    ]}
    members4 = {"A": ["主责"], "B": ["独立复核"]}
    r10 = ce.evaluate_plan(plan4, members4, {"A": {"10": "1"}, "B": {"0": "1"}},
                           required_roles=roles)
    r11 = ce.evaluate_plan(plan4, members4, {"A": {"11": "1"}, "B": {"0": "1"}},
                           required_roles=roles)
    check("delay exactly 10 counts at horizon", r10.cumulative[10] == F(1))
    check("delay 11 excluded at horizon 10", r11.cumulative[10] == F(0))

    # 5. Demo golden curves.
    spec = ce.demo_spec()
    a = ce.evaluate(spec.scenario("方案甲-并行早升级"), method="dp")
    b = ce.evaluate(spec.scenario("方案乙-串行错峰"), method="dp")
    check("demo A C(2)=51/80", a.cumulative[2] == F(51, 80), str(a.cumulative[2]))
    check("demo A C(10)=209/240", a.cumulative[10] == F(209, 240))
    check("demo B C(3)=19/80", b.cumulative[3] == F(19, 80), str(b.cumulative[3]))
    check("demo B C(8)=209/240", b.cumulative[8] == F(209, 240))
    a_en = ce.evaluate(spec.scenario("方案甲-并行早升级"), method="enumerate")
    check("demo A dp/enum exact agreement", a.cumulative == a_en.cumulative)


def monte_carlo() -> None:
    spec = ce.demo_spec()
    scn = spec.scenario("方案甲-并行早升级")
    exact = ce.evaluate(scn, method="dp")
    rng = random.Random(SEED := 424242)
    n = 100000
    pids = scn.contacted_persons()
    diffs = []
    hits = {t: 0 for t in range(1, 11)}
    for _ in range(n):
        tripped = {sw.id: rng.random() < float(sw.fault_probability) for sw in scn.switches}
        delays = {}
        for pid in pids:
            dist = scn.delay_for(pid)
            r = rng.random()
            acc = 0.0
            chosen = dist.support()[-1]
            for minute, mass in dist.masses.items():
                acc += float(mass)
                if r <= acc:
                    chosen = minute
                    break
            delays[pid] = chosen
        minute = ce.simulate_world(scn, tripped, delays)
        if minute is not None:
            for t in range(minute, 11):
                hits[t] += 1
    for t in range(1, 11):
        emp = hits[t] / n
        ex = float(exact.cumulative[t])
        diffs.append(abs(emp - ex))
        print(f"  MC t={t:>2}: empirical={emp:+.5f} exact={ex:.5f} |diff|={abs(emp - ex):.5f}")
    worst = max(diffs)
    check(f"monte carlo {n} samples within 0.01 of exact curve (worst={worst:.5f})",
          worst < 0.01, f"worst abs diff {worst:.5f}")


def main() -> int:
    print("=" * 78)
    print("call_eval synthetic validation (offline, stdlib only)")
    print("=" * 78)
    hand_checks()
    print("-" * 78)
    print("Monte Carlo cross-check of demo plan A ...")
    monte_carlo()
    print("-" * 78)
    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    if failed:
        print("FAILED:", failed)
        return 1
    print("ALL VALIDATION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
