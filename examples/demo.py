#!/usr/bin/env python3
"""端到端合成演示（仅本地数据，无网络）。

场景对应题面要求：

- 素数 p=101，双方指数 3 与 7 均与群阶 100 互素；
- 同一标识在持有方对应多行（如代表值 5 在 A 侧有 3 行、B 侧有 2 行），
  线上每方只交换一份代表值；
- 两个首批交叉传输（B->A 先投递）；
- 两个首批的回包都重复送达一次（一次性回执号去重）。

运行：``python3 examples/demo.py``（仅依赖标准库）。
输出同时打印双方各自可见的消息清单，并把结构化转录写入
``examples/sample_transcript.json``。
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

# 允许从仓库根目录直接运行本脚本（无需安装包）。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from set_reconcile import (  # noqa: E402
    drive_reconciliation,
    format_views,
)


def main() -> int:
    prime = 101  # 题面意义上的素数样例；群阶 p-1 = 100
    records_a = {
        2: [1001, 1002],
        5: [2001, 2002, 2003],   # 与 B 共享，A 侧 3 行
        11: [3001],              # 与 B 共享，A 侧 1 行
    }
    records_b = {
        5: [7, 8],               # 与 A 共享，B 侧 2 行
        11: [9],                 # 与 A 共享
        13: [10, 11],            # 仅 B 持有
    }

    # 延迟导入以保证上面的 sys.path 生效。
    from set_reconcile import Party  # noqa: E402

    party_a = Party("A", prime, 3, records_a, rng=random.Random(20261203))
    party_b = Party("B", prime, 7, records_b, rng=random.Random(20261204))

    run = drive_reconciliation(
        party_a,
        party_b,
        cross_first_batches=True,   # 两个批次交叉传输
        cross_replies=False,
        duplicate_replies=("both",),  # 首批的回包重复送达
    )

    print("=" * 78)
    print("双方各自能看到的消息（进程内 Mailbox 台账，含重复投递记录）")
    print("=" * 78)
    print(format_views(run.views, max_items=None))

    print("\n" + "=" * 78)
    print("核对结束：双方在本地恢复的交集与全部原行号")
    print("=" * 78)
    print(f"A 命中代表值: {run.result_a.matched_representatives}")
    print(f"A 恢复的全部行号: {run.result_a.row_numbers}")
    for hit in run.result_a.hits:
        print(f"  A 代表值 {hit.representative} -> 行号 {hit.row_numbers}")
    print(f"B 命中代表值: {run.result_b.matched_representatives}")
    print(f"B 恢复的全部行号: {run.result_b.row_numbers}")
    for hit in run.result_b.hits:
        print(f"  B 代表值 {hit.representative} -> 行号 {hit.row_numbers}")

    print("\n投递事件台账（seq / 方向 / 类型 / 第几次尝试）:")
    for event in run.mailbox.events:
        receipt = f" receipt={event.receipt_id}" if event.receipt_id else ""
        batch = f" batch={event.batch_id}" if event.batch_id else ""
        print(f"  #{event.seq} {event.sender} -> {event.recipient} "
              f"{event.kind} attempt={event.attempt}{batch}{receipt}")

    transcript = {
        party_id: [record.to_dict() for record in view.messages]
        for party_id, view in run.views.items()
    }
    out_path = Path(__file__).resolve().parent / "sample_transcript.json"
    out_path.write_text(
        json.dumps(transcript, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"\n结构化消息转录已写入: {out_path}")

    # 简单的演示自检：预期交集为 {5, 11}。
    assert run.result_a.matched_representatives == (5, 11)
    assert run.result_b.matched_representatives == (5, 11)
    assert run.result_a.row_numbers == (2001, 2002, 2003, 3001)
    assert run.result_b.row_numbers == (7, 8, 9)
    print("演示自检通过：双方交集与行号均符合朴素集合交集预期。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
