"""一次性演示脚本：打印真实规划与复核结果，供 README 引用。"""

from datetime import datetime

from flight_scan.model import FoldPolicy
from flight_scan.planner import explain_skips, plan_scan
from flight_scan.verify import reconcile
from tests.synthdata import (
    xny_partitions,
    xny_rows,
    xny_schedule,
)

sch = xny_schedule()
parts = xny_partitions()
rows = xny_rows()
q0, q1 = datetime(2026, 11, 1, 1, 0), datetime(2026, 11, 1, 3, 0)

for policy in FoldPolicy:
    plan = plan_scan(sch, q0, q1, policy, parts)
    report = reconcile(rows, sch, q0, q1, policy, plan, parts)
    print(f"=== policy={policy.value} ===")
    print("UTC intervals:", [
        f"[{s:%H:%M},{e:%H:%M})" for s, e in plan.utc_intervals
    ])
    print("scan:", [s.partition.partition_id for s in plan.scans])
    print("skip:")
    for line in explain_skips(plan):
        print("   -", line)
    print(
        "reconcile matched=",
        report.matched,
        "planned=",
        len(report.planned_ids),
        "reference=",
        len(report.reference_ids),
    )
    print()
