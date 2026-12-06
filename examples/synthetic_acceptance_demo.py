#!/usr/bin/env python3
"""Local synthetic acceptance demo for boot_measure.

Runs the interleaved three-library scenario defined in
``tests/test_07_synthetic_acceptance.py`` (same data the unittest suite
asserts against) and prints a Chinese acceptance report.  Everything is
synthetic and offline; no network, accounts or devices are involved.

Run from the workspace root::

    python3 examples/synthetic_acceptance_demo.py
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from boot_measure import Verdict, verify_boot  # noqa: E402
from test_07_synthetic_acceptance import build_scenario  # noqa: E402


def print_report(report) -> None:
    print("=" * 72)
    print(f"冷启动度量复核报告  boot_id={report.boot_id}")
    print("=" * 72)
    s = report.summary
    print(
        f"事件 {s['event_count']} 条 "
        f"(普通 {s['normal_event_count']} / 标记 {s['marker_event_count']} / "
        f"重置 {s['reset_event_count']})；检查点 {s['checkpoint_count']} 个"
    )
    print(
        "签认重置生效 "
        f"{s['signed_reset_events']} 次（目标 {s['reset_targets_applied']} 个）；"
        f"无签认重置忽略 {s['unsigned_reset_events_ignored']} 次"
    )
    print(
        "判定计数: "
        f"匹配={s['verdict_counts'][Verdict.MATCH]}  "
        f"明确不符={s['verdict_counts'][Verdict.MISMATCH]}  "
        f"证据不足={s['verdict_counts'][Verdict.INSUFFICIENT_EVIDENCE]}"
    )
    print("-" * 72)
    for cp in report.checkpoint_results:
        sign = "已签认" if cp.signed else "未签认"
        print(f"[{cp.verdict_zh}] 检查点 {cp.id} (after={cp.after}, {sign})")
        for claim in cp.claims:
            status_zh = Verdict.LABELS_ZH.get(claim.status, claim.status)
            line = f"    - {claim.coordinate:<22} {status_zh}"
            if claim.status == Verdict.MISMATCH:
                line += f"  expected={claim.expected[:16]}.. computed={claim.computed[:16]}.."
            elif claim.status == Verdict.INSUFFICIENT_EVIDENCE:
                line += f"  无法核验起点 step={claim.gap_start_step} reasons={claim.reasons}"
            print(line)
    print("-" * 72)
    print(f"缺证段（按 库/寄存器 独立记录）共 {len(report.gaps)} 段:")
    for gap in report.gaps:
        recovered = (
            f"，于 step {gap.recovered_at_step} 经签认重置恢复"
            if gap.recovered_at_step is not None
            else "，截至日志末尾仍未恢复"
        )
        print(
            f"    * 库={gap.library} 寄存器={gap.register} "
            f"从 step {gap.start_step} 起无法核验 "
            f"(event={gap.event_id}, reason={gap.reason}){recovered}"
        )
    print("=" * 72)


def main() -> int:
    boot, _, expected_verdicts = build_scenario()
    report = verify_boot(boot)
    print_report(report)

    actual = report.verdict_map()
    if actual != expected_verdicts:
        print("DEMO FAILED: verdict sequence mismatch")
        print("expected:", expected_verdicts)
        print("actual:  ", actual)
        return 1

    # Defensive sanity checks on the headline acceptance rules.
    assert len(report.gaps) == 2
    assert {(g.library, g.register) for g in report.gaps} == {
        ("sha1-bank", "pcr0"),
        ("sm3-bank", "pcr0"),
    }
    assert all(g.recovered_at_step == 7 for g in report.gaps)
    print("DEMO OK: 7 checkpoints classified as expected; the two shared-material")
    print("gap conclusions are kept per library and recovered by the signed reset.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
