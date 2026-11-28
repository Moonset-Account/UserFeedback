"""端到端示例：用本地合成数据演示三类缺口与分叉隔离。

运行：
    python3 examples/demo_review.py
（不联网、不读凭据、不安装依赖，仅使用标准库与本工作区代码。）
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许直接以脚本方式运行：把工作区根目录加入 sys.path。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from terminal_audit_review import (  # noqa: E402
    HeadSignature,
    MaintenanceRecord,
    ReviewInput,
    TailSignature,
    gap_label,
    review,
)

COUNTER_MAX = 9


def main() -> int:
    # A 盘：在最大值处正常回绕到 0（回绕与重置出现在同一编号 0 附近）。
    a9 = TailSignature("disk-A", 0, 9, "d-a9", prev_digest="d-a8")
    a10 = TailSignature("disk-A", 1, 0, "d-a10", prev_digest="d-a9")

    # 分叉 B：首签明确引用 a10，且有完整双人维护记录 -> 已核准换盘。
    head_b = HeadSignature(
        new_disk_id="disk-B",
        counter=0,
        anchor_digest="d-head-B",
        old_tail_digest="d-a10",
        old_disk_id="disk-A",
        maintenance_event_id="EV-1",
    )
    record_b = MaintenanceRecord(
        event_id="EV-1",
        old_disk_id="disk-A",
        new_disk_id="disk-B",
        old_tail_digest="d-a10",
        new_head_digest="d-head-B",
        signer_a="alice",
        signer_b="bob",
    )
    b1 = TailSignature("disk-B", 0, 1, "d-b1", prev_digest="d-head-B")

    # 分叉 C：引用同一尾签 a10，但没有任何维护记录 -> 证据不足。
    head_c = HeadSignature(
        new_disk_id="disk-C",
        counter=0,
        anchor_digest="d-head-C",
        old_tail_digest="d-a10",
        old_disk_id="disk-A",
        maintenance_event_id="EV-MISSING",
    )

    # A 盘早期出现一次非回绕倒退 -> 确定计数缺失。
    ax = TailSignature("disk-X", 0, 5, "d-x5")
    ax_bad = TailSignature("disk-X", 1, 2, "d-x6", prev_digest="d-x5")

    review_input = ReviewInput(
        tails=(a9, a10, b1, ax, ax_bad),
        heads=(head_b, head_c),
        maintenance_records=(record_b,),
        counter_max=COUNTER_MAX,
    )
    result = review(review_input)

    print("== 各条连续链 ==")
    for chain in result.chains:
        print(f"[{chain.chain_id}] " + " -> ".join(chain.node_ids))

    print("\n== 缺口定性（按边） ==")
    for gap in result.gaps:
        print(
            f"- {gap.predecessor_id}  ->  {gap.successor_id}\n"
            f"    判定: {gap_label(gap.kind)}（{gap.kind.value}）\n"
            f"    依据: {gap.reason}"
        )

    print("\n== 辅助发现 ==")
    for finding in result.findings or ():
        print(f"- [{finding.code}] {finding.message}")
    if not result.findings:
        print("- 无")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
