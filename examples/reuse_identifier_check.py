#!/usr/bin/env python3
"""复核示例：两个容器复用同一资源标识 ``logo``，但密级不同。

场景结构（合成数据，全部离线）::

    root (multipart/mixed, internal)
    ├── outer-related (multipart/related, internal)          <- 外层容器 R1
    │   ├── outer-alt (multipart/alternative, internal)
    │   │   ├── outer-plain (text/plain, approved, PUBLIC)  <- 已批准等价正文
    │   │   └── outer-html  (text/html, CONFIDENTIAL)
    │   │       内容含 <img src="cid:logo">
    │   └── logo-outer (image/png, Content-ID: <logo>, CONFIDENTIAL)
    └── nested-msg (message/rfc822 附件, internal)          <- 客户端会单独打开
        └── nested-related (multipart/related, internal)     <- 内层容器 R2
            ├── nested-html (text/html, PUBLIC)
            │   内容含 <img src="cid:logo">
            └── logo-inner (image/png, Content-ID: <logo>, PUBLIC)

关键点：两次 ``cid:logo`` 必须分别按所属容器解析——
外层引用命中 R1 的机密 logo（触发隔离决定并记录引用位置），
内层引用命中 R2 的公开 logo（保留）。若做全局 cid 映射，两者会被错误合并。

运行: python3 examples/reuse_identifier_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dlpdecision import (  # noqa: E402
    Classification,
    ClientBehavior,
    DecisionRequest,
    MimePart,
    MimeTree,
    RecipientPolicy,
    solve,
)
from dlpdecision.report import render_text  # noqa: E402


def build_request() -> DecisionRequest:
    outer_plain = MimePart(
        uid="outer-plain",
        media_type="text/plain",
        content="这是已批准的公开等价正文：请查看随附说明。",
        approved=True,
        role="required-body",
        tags=("approved-equivalent",),
    )
    outer_html = MimePart(
        uid="outer-html",
        media_type="text/html",
        content=(
            "<html><body><p>季度机密说明（HTML 版）</p>"
            '<img src="cid:logo" alt="logo"></body></html>'
        ),
        tags=("confidential-body",),
    )
    outer_alt = MimePart(
        uid="outer-alt",
        media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="alt-boundary"'},
        children=[outer_plain, outer_html],
    )
    logo_outer = MimePart(
        uid="logo-outer",
        media_type="image/png",
        headers={"Content-ID": "<logo>", "Content-Disposition": 'inline; filename="logo.png"'},
        content=b"SYNTHETIC-CONFIDENTIAL-OUTER-LOGO",
        disposition="inline",
        filename="logo.png",
        tags=("brand-asset",),
    )
    outer_related = MimePart(
        uid="outer-related",
        media_type="multipart/related",
        headers={
            "Content-Type": 'multipart/related; boundary="rel-boundary"; type="multipart/alternative"'
        },
        children=[outer_alt, logo_outer],
    )

    nested_html = MimePart(
        uid="nested-html",
        media_type="text/html",
        content='<html><body>转发邮件正文 <img src="cid:logo"></body></html>',
    )
    logo_inner = MimePart(
        uid="logo-inner",
        media_type="image/png",
        headers={"Content-ID": "<logo>", "Content-Disposition": 'inline; filename="logo.png"'},
        content=b"SYNTHETIC-PUBLIC-INNER-LOGO",
        disposition="inline",
        filename="logo.png",
    )
    nested_related = MimePart(
        uid="nested-related",
        media_type="multipart/related",
        headers={"Content-Type": 'multipart/related; boundary="nested-rel"'},
        children=[nested_html, logo_inner],
    )
    nested_msg = MimePart(
        uid="nested-msg",
        media_type="message/rfc822",
        headers={
            "Content-Type": 'message/rfc822; name="forwarded.eml"',
            "Content-Disposition": 'attachment; filename="forwarded.eml"',
        },
        disposition="attachment",
        filename="forwarded.eml",
        children=[nested_related],
    )

    root = MimePart(
        uid="root",
        media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="root-boundary"'},
        children=[outer_related, nested_msg],
    )
    tree = MimeTree(root)

    levels = {
        "root": Classification.INTERNAL,
        "outer-related": Classification.INTERNAL,
        "outer-alt": Classification.INTERNAL,
        "outer-plain": Classification.PUBLIC,
        "outer-html": Classification.CONFIDENTIAL,
        "logo-outer": Classification.CONFIDENTIAL,
        "nested-msg": Classification.INTERNAL,
        "nested-related": Classification.INTERNAL,
        "nested-html": Classification.PUBLIC,
        "logo-inner": Classification.PUBLIC,
    }

    recipients = [RecipientPolicy("partner@example.com", Classification.INTERNAL)]
    clients = [
        ClientBehavior(
            name="html-client",
            displays=frozenset({"outer-html", "nested-html"}),
            saves=frozenset({"nested-msg"}),
            opens_messages=frozenset({"nested-msg"}),
            can_render=frozenset({"text/plain", "text/html"}),
            prefer=("text/html", "text/plain"),
        ),
        ClientBehavior(
            name="text-only-client",
            displays=frozenset({"outer-plain"}),
            can_render=frozenset({"text/plain"}),
            prefer=("text/plain",),
        ),
    ]

    return DecisionRequest(
        tree=tree,
        levels=levels,
        recipients=recipients,
        clients=clients,
        message_id="reuse-id-demo-001",
    )


def main() -> int:
    request = build_request()
    result = solve(request)
    print(render_text(result))

    # 机器可核对的复核断言（与 tests/test_reuse_identifier.py 一致）
    refs = result.analysis.references
    by_referrer = {r.referrer_uid: r for r in refs.locations}
    outer_ref = by_referrer["outer-html"]
    inner_ref = by_referrer["nested-html"]
    assert outer_ref.resolved and outer_ref.target_uid == "logo-outer", outer_ref
    assert outer_ref.target_level == "confidential"
    assert inner_ref.resolved and inner_ref.target_uid == "logo-inner", inner_ref
    assert inner_ref.target_level == "public"
    assert outer_ref.scope_uid == "outer-related"
    assert inner_ref.scope_uid == "nested-related"

    q_targets = {q.target_uid for q in result.quarantine_decisions}
    assert "logo-outer" in q_targets, q_targets
    assert "logo-inner" not in q_targets
    assert result.feasible, result.blocking_reasons
    assert all(r.readable for r in result.optimal.verification.readability.values())

    print("\n[复核断言全部通过] 同一标识 cid:logo 在两个容器中分别解析到")
    print(f"  外层: {outer_ref.target_uid} (confidential) -> 已列入隔离决定")
    print(f"  内层: {inner_ref.target_uid} (public) -> 保留")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
