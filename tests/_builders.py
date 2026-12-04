"""测试用合成输入构造器（全部为不透明编号，不含正文或姓名）。"""

from __future__ import annotations

from typing import Any, Sequence


def make_problem(
    pages: Sequence[tuple[str, str, int]],
    tab_candidates: dict[str, Sequence[str]],
    recipients: Sequence[tuple[str, Sequence[str]]],
    envelopes: Sequence[tuple[str, str, str, int]],
    bundles: Sequence[tuple[str, Sequence[str]]] | None = None,
) -> dict[str, Any]:
    return {
        "pages": [
            {"page_id": pid, "document_id": doc, "doc_index": idx}
            for pid, doc, idx in pages
        ],
        "tab_candidates": {
            tab: list(candidates) for tab, candidates in tab_candidates.items()
        },
        "bundles": [
            {"bundle_id": bid, "page_ids": list(pids)}
            for bid, pids in (bundles or [])
        ],
        "recipients": [
            {"recipient_id": rid, "expected_page_ids": list(pids)}
            for rid, pids in recipients
        ],
        "envelopes": [
            {
                "envelope_id": eid,
                "front_tab": front,
                "back_tab": back,
                "sheet_count": count,
            }
            for eid, front, back, count in envelopes
        ],
    }


# 常用的 4 页两文件材料：
# D1: p1(序1) p2(序2)；D2: p3(序1) p4(序2)
PAGES_4 = [("p1", "D1", 1), ("p2", "D1", 2), ("p3", "D2", 1), ("p4", "D2", 2)]
