"""本地合成数据工厂：所有数据均为本测试自行构造，无外部来源。"""

from __future__ import annotations

try:  # 同时兼容 `discover -s tests`（顶层模块）与包方式导入
    from doc_boundary.models import (
        Classification,
        CitableScope,
        FragmentPart,
        ParagraphNode,
        PublicFragment,
        Span,
        build_fragment,
    )
    from doc_boundary.service import BoundaryService
except ImportError:  # pragma: no cover - 仅路径差异
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from doc_boundary.models import (
        Classification,
        CitableScope,
        FragmentPart,
        ParagraphNode,
        PublicFragment,
        Span,
        build_fragment,
    )
    from doc_boundary.service import BoundaryService

P1_TEXT = "alpha bravo charlie"          # 19 字符
P2_TEXT = "delta echo foxtrot"           # 18 字符
P3_TEXT = "golf hotel india"             # 16 字符


def make_node(
    node_id: str,
    text: str,
    classification: Classification = Classification.INTERNAL,
    origin_prefix: str | None = None,
) -> ParagraphNode:
    prefix = origin_prefix or node_id
    origins = tuple(f"{prefix}-o{i}" for i in range(len(text)))
    return ParagraphNode(node_id, text, classification, origins)


def baseline_nodes() -> tuple[ParagraphNode, ...]:
    return (
        make_node("p1", P1_TEXT, Classification.INTERNAL),
        make_node("p2", P2_TEXT, Classification.CONFIDENTIAL),
        make_node("p3", P3_TEXT, Classification.PUBLIC),
    )


def baseline_fragments() -> tuple[PublicFragment, ...]:
    # f1：p1 上 "bravo"（区间 [6,11)）
    f1 = build_fragment("f1", [("p1", 6, 11)])
    # f2：p3 全段
    f2 = build_fragment("f2", [("p3", 0, len(P3_TEXT))])
    # f3：跨节点片段，p1 尾部 "charlie" + p3 头部 "golf"
    f3 = PublicFragment(
        "f3",
        (
            FragmentPart("p1", Span(12, 19)),
            FragmentPart("p3", Span(0, 4)),
        ),
    )
    return f1, f2, f3


def make_service() -> BoundaryService:
    service = BoundaryService()
    service.seed(baseline_nodes(), baseline_fragments())
    return service


def scope(fragment_ids, ceiling: Classification) -> CitableScope:
    return CitableScope(frozenset(fragment_ids), ceiling)
