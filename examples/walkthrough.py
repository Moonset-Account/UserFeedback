#!/usr/bin/env python3
"""教学内核演示：干净参照 + 单点断电重启 + 全断点矩阵验证。

运行方式（在仓库根目录）：

    python3 examples/walkthrough.py

仅使用标准库与本地合成数据，不访问网络。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_kernel.simulator import (  # noqa: E402
    breakpoint_matrix,
    demo_initial_pages,
    demo_script,
    run_recovery_once,
    run_script_at_crash,
    trace_clean_run,
)
from recovery_kernel.verification import verify_final_state  # noqa: E402


def main() -> int:
    initial = demo_initial_pages()

    # 1) 无故障参照运行：得到 19 个可选断点与预期最终映像。
    trace = trace_clean_run(initial, demo_script)
    print(f"[1] 干净参照：持久化断点 {len(trace.events)} 个 "
          f"(log {sum(e.phase == 'log' for e in trace.events)} / "
          f"page {sum(e.phase == 'page' for e in trace.events)})")
    print("    最终页 1:", trace.disk.pages[1].slots,
          "水位", trace.disk.pages[1].page_lsn)
    print("    最终页 2:", trace.disk.pages[2].slots,
          "水位", trace.disk.pages[2].page_lsn)
    verify_final_state(trace.disk, initial).assert_ok()

    # 2) 选一个代表性断点：第 10 个断点 = T3 的补偿记录 CLR(lsn=7) 刚落盘。
    crashed = run_script_at_crash(initial, demo_script, 10)
    print(f"[2] 在断点 #{crashed.crash_point.seq} "
          f"{crashed.crash_point.point_id} 注入断电")
    print("    断电时日志末尾:",
          [(r.lsn, r.kind, r.txn_id) for r in crashed.disk.log[-3:]])

    # 3) 重启恢复（不再注入断电）。
    recovered = run_recovery_once(crashed.disk)
    assert recovered.clean
    result = verify_final_state(recovered.disk, initial)
    result.assert_ok()
    print("[3] 重启恢复完成："
          f"重做 {len(recovered.report.redone)} 条，"
          f"新写 CLR {len(recovered.report.clrs_written)} 条，"
          f"撤销事务 {recovered.report.aborted_txns}")
    print("    恢复后页 1:", recovered.disk.pages[1].slots)
    print("    CLR 计数（target_lsn -> 条数）:", dict(result.clr_counts))

    # 4) 全断点矩阵：每个主断点 + 每个恢复断点的二次断电 + 重复首断点链。
    matrix = breakpoint_matrix(initial, demo_script)
    bad = 0
    for leaf in matrix.leaves:
        if not verify_final_state(leaf.disk, initial).ok:
            bad += 1
    print(f"[4] 断点矩阵：主断点 {matrix.main_breakpoints} 个，"
          f"干净叶 {len(matrix.leaves)} 个，链叶 {matrix.chain_leaves} 个，"
          f"非法叶 {bad} 个")
    if bad:
        return 1

    print("\nWALKTHROUGH PASSED：所有断点重启后的提交值、事务终结与 CLR 幂等均成立。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
