"""封后串封核对器的合成数据演示（本地运行，不联网、不读外部文件）。

运行：python3 examples/demo.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sealing_audit import (  # noqa: E402
    ALL_CORRECT,
    ALL_MISINSERTED,
    CONFLICT,
    INSUFFICIENT_EVIDENCE,
    audit_dict,
)

VERDICT_TEXT = {
    ALL_CORRECT: "所有相容装封都正确",
    ALL_MISINSERTED: "所有相容装封都串封",
    INSUFFICIENT_EVIDENCE: "证据不足",
    CONFLICT: "无相容装封（冲突）",
}


def main() -> None:
    # 场景：两份文件各两页，单封套 4 张，首尾页签都含混。
    data = {
        "pages": [
            {"page_id": "p1", "document_id": "D1", "doc_index": 1},
            {"page_id": "p2", "document_id": "D1", "doc_index": 2},
            {"page_id": "p3", "document_id": "D2", "doc_index": 1},
            {"page_id": "p4", "document_id": "D2", "doc_index": 2},
        ],
        "tab_candidates": {
            "tFront": ["p1", "p3"],
            "tBack": ["p2", "p4"],
        },
        "bundles": [],
        "recipients": [
            {"recipient_id": "r1", "expected_page_ids": ["p1", "p2", "p3", "p4"]},
        ],
        "envelopes": [
            {
                "envelope_id": "E1",
                "front_tab": "tFront",
                "back_tab": "tBack",
                "sheet_count": 4,
            }
        ],
    }

    result = audit_dict(data)
    print("结论:", VERDICT_TEXT[result.verdict], f"({result.verdict})")
    print(
        "相容装封:",
        result.compatible_packing_count,
        "正确:",
        result.correct_packing_count,
        "串封:",
        result.misinserted_packing_count,
    )
    print("需补扫的封内页签位置:", dict(result.rescan_positions))
    print("完整结构化结果:")
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
