#!/usr/bin/env python3
"""文书边界模块端到端演示（合成数据，无外部输入）。

运行（工作区根目录）::

    python3 -I examples/demo_roundtrip.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# -I 模式下不自动带当前目录，显式把工作区根加入 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from doc_boundary import (  # noqa: E402
    AnnotationItem,
    BoundaryService,
    Classification,
    CitableScope,
    build_fragment,
)
from doc_boundary.models import ParagraphNode  # noqa: E402


def node(node_id: str, text: str, classification: Classification) -> ParagraphNode:
    return ParagraphNode(
        node_id,
        text,
        classification,
        tuple(f"{node_id}-origin-{i}" for i in range(len(text))),
    )


def main() -> int:
    service = BoundaryService()
    service.seed(
        nodes=(
            node("p1", "alpha bravo charlie", Classification.INTERNAL),
            node("p2", "delta echo foxtrot", Classification.CONFIDENTIAL),
        ),
        fragments=(
            build_fragment("f1", [("p1", 6, 11)]),       # "bravo"
            build_fragment("f2", [("p2", 0, 5)]),        # "delta"
        ),
    )

    # 1) 分别向两个审核方披露
    disc_alice = service.create_disclosure(
        "alice", CitableScope(frozenset({"f1"}), Classification.SECRET)
    )
    disc_bob = service.create_disclosure(
        "bob", CitableScope(frozenset({"f2"}), Classification.CONFIDENTIAL)
    )
    view_alice = service.reviewer_view(disc_alice.disclosure_id, "alice")
    view_bob = service.reviewer_view(disc_bob.disclosure_id, "bob")
    alice_anchor = view_alice.fragments[0].anchors[0].anchor
    bob_anchor = view_bob.fragments[0].anchors[0].anchor
    print(f"[披露] alice 锚点={alice_anchor[:16]}…  bob 锚点={bob_anchor[:16]}…")
    assert alice_anchor != bob_anchor, "不同审核方不得共享锚点"

    # 2) 源稿演进：拆段 + 密级上调（bob 的天花板会被击穿）
    service.split_paragraph("p1", (11,), "按句拆段")
    service.upgrade_classification("p2", Classification.SECRET, "密级上调")

    # 3) alice 的批注：拆段后同源仍合法 -> 合入
    outcome_a, ack_a = service.submit_annotation(
        disc_alice.disclosure_id,
        "alice",
        (AnnotationItem((alice_anchor,), "建议替换措辞"),),
    )
    print(f"[alice] {outcome_a.value} -> {ack_a.status.value}")

    # 4) bob 的批注：密级击穿 -> 整批挂起，内部可查原因
    outcome_b, ack_b = service.submit_annotation(
        disc_bob.disclosure_id,
        "bob",
        (AnnotationItem((bob_anchor,), "此处需补充依据"),),
        batch_id="bob-batch-1",
    )
    print(f"[bob]   {outcome_b.value} -> {ack_b.status.value}")
    report = service.suspension_report("bob-batch-1")
    failure = report.failures[0]
    print(
        f"[内部复查] {failure.code.value} @r{failure.record_revision} "
        f"原因={report.reason_summary}"
    )
    assert "密级上调" in report.reason_summary
    # 外部响应不含内部原因
    assert "密级上调" not in ack_b.note

    merged = service.merged_annotations()
    print(f"[合入结果] 共 {len(merged)} 条，内部定位={dict(merged[0].targets)}")
    print("DEMO_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
