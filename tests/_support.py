"""测试共用的本地合成数据构造器（全部为离线虚构数据）。"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dlpdecision import (  # noqa: E402
    ApprovedBody,
    Classification as C,
    ClientBehavior,
    CostConfig,
    DecisionRequest,
    MimePart,
    MimeTree,
    PublicCopy,
    RecipientPolicy,
    RequiredBodySpec,
)


def tree(root: MimePart) -> MimeTree:
    return MimeTree(root)


def public_client(name: str = "client", **kw) -> ClientBehavior:
    defaults = dict(
        displays=frozenset(),
        saves=frozenset(),
        opens_messages=frozenset(),
        can_render=frozenset({"text/plain", "text/html"}),
        prefer=("text/html", "text/plain"),
    )
    defaults.update(kw)
    return ClientBehavior(name=name, **defaults)


def recipient(name: str = "r@example.com", level: C = C.INTERNAL) -> RecipientPolicy:
    return RecipientPolicy(name=name, max_level=level)


# ---------------------------------------------------------------------------
# 场景 1：干净邮件（全部公开、双替代正文均已批准）
# ---------------------------------------------------------------------------

def clean_request() -> DecisionRequest:
    plain = MimePart(
        uid="plain", media_type="text/plain",
        content="这是必需正文的纯文本已批准版本。",
        approved=True, role="required-body",
    )
    html = MimePart(
        uid="html", media_type="text/html",
        content="<html><body>这是必需正文的 HTML 已批准版本。</body></html>",
        approved=True, role="required-body",
    )
    alt = MimePart(
        uid="alt", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="a"'},
        children=[plain, html],
    )
    root = MimePart(
        uid="root", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="r"'},
        children=[alt],
    )
    t = tree(root)
    levels = {"root": C.PUBLIC, "alt": C.PUBLIC, "plain": C.PUBLIC, "html": C.PUBLIC}
    return DecisionRequest(
        tree=t,
        levels=levels,
        recipients=[recipient("external", C.PUBLIC)],
        clients=[
            public_client("html-client", displays=frozenset({"html"})),
            public_client("text-client", displays=frozenset({"plain"}),
                          can_render=frozenset({"text/plain"}), prefer=("text/plain",)),
        ],
        required_body=RequiredBodySpec(group_uid="alt"),
    )


# ---------------------------------------------------------------------------
# 场景 2：机密附件被客户端另存 -> 隔离决定带标签（无引用）
# ---------------------------------------------------------------------------

def attachment_quarantine_request() -> DecisionRequest:
    plain = MimePart(
        uid="plain", media_type="text/plain",
        content="正文：请查收附件（附件已按策略处置）。",
        approved=True, role="required-body",
    )
    alt = MimePart(
        uid="alt", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="a"'},
        children=[plain],
    )
    pdf = MimePart(
        uid="secret-pdf", media_type="application/pdf",
        headers={
            "Content-Type": "application/pdf; name=plan.pdf",
            "Content-Disposition": 'attachment; filename="plan.pdf"',
        },
        content=b"SYNTHETIC-SECRET-PDF-CONTENT",
        disposition="attachment", filename="plan.pdf",
        tags=("finance", "quarterly"),
    )
    root = MimePart(
        uid="root", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="r"'},
        children=[alt, pdf],
    )
    return DecisionRequest(
        tree=tree(root),
        levels={
            "root": C.INTERNAL, "alt": C.PUBLIC, "plain": C.PUBLIC,
            "secret-pdf": C.SECRET,
        },
        recipients=[recipient("partner", C.CONFIDENTIAL)],
        clients=[
            public_client("saver", displays=frozenset({"plain"}),
                          saves=frozenset({"secret-pdf"})),
        ],
        required_body=RequiredBodySpec(group_uid="alt"),
    )


# ---------------------------------------------------------------------------
# 场景 3：机密 HTML 替代正文 + 树内已批准公开纯文本兄弟 -> 采用
# ---------------------------------------------------------------------------

def adopt_existing_request(ceiling: C = C.INTERNAL,
                           costs: CostConfig | None = None) -> DecisionRequest:
    plain = MimePart(
        uid="approved-plain", media_type="text/plain",
        content="已批准的公开等价正文（纯文本）。",
        approved=True, role="required-body", tags=("approved-equivalent",),
    )
    html = MimePart(
        uid="conf-html", media_type="text/html",
        content="<html><body>机密 HTML 正文，含敏感措辞。</body></html>",
        tags=("confidential-body",),
    )
    alt = MimePart(
        uid="body-alt", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="a"'},
        children=[plain, html],
    )
    root = MimePart(
        uid="root", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="r"'},
        children=[alt],
    )
    kwargs = {}
    if costs is not None:
        kwargs["costs"] = costs
    return DecisionRequest(
        tree=tree(root),
        levels={
            "root": C.INTERNAL, "body-alt": C.INTERNAL,
            "approved-plain": C.PUBLIC, "conf-html": C.CONFIDENTIAL,
        },
        recipients=[recipient("external", ceiling)],
        clients=[
            public_client("html-client", displays=frozenset({"conf-html"})),
            public_client("text-client", displays=frozenset({"approved-plain"}),
                          can_render=frozenset({"text/plain"}), prefer=("text/plain",)),
        ],
        required_body=RequiredBodySpec(group_uid="body-alt"),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 场景 4：只有机密 HTML 正文；外部提供已批准等价正文候选
# ---------------------------------------------------------------------------

def candidate_body_request(carrier: MimePart | None = None,
                           client_can_render: frozenset[str] | None = None,
                           candidate_cost: float = 1.0) -> DecisionRequest:
    html = MimePart(
        uid="only-html", media_type="text/html",
        content="<html><body>机密且唯一的 HTML 正文。</body></html>",
    )
    alt = MimePart(
        uid="body-alt", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="a"'},
        children=[html],
    )
    root = MimePart(
        uid="root", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="r"'},
        children=[alt],
    )
    if carrier is None:
        carrier = MimePart(
            uid="cand-public-html", media_type="text/html",
            content="<html><body>已批准的公开 HTML 等价正文。</body></html>",
        )
    candidate = ApprovedBody(
        id="pub-body-1", group_uid="body-alt", root=carrier,
        classification=C.PUBLIC, cost=candidate_cost, tags=("approved",),
    )
    can = client_can_render or frozenset({"text/html", "text/plain"})
    return DecisionRequest(
        tree=tree(root),
        levels={"root": C.INTERNAL, "body-alt": C.INTERNAL, "only-html": C.CONFIDENTIAL},
        recipients=[recipient("external", C.PUBLIC)],
        clients=[
            public_client("html-only", displays=frozenset({"only-html"}),
                          can_render=can, prefer=("text/html", "text/plain")),
            public_client("text-only", displays=frozenset(),
                          can_render=frozenset({"text/plain"}), prefer=("text/plain",)),
        ],
        approved_bodies=[candidate],
        required_body=RequiredBodySpec(group_uid="body-alt"),
    )


def approved_bundle_carrier() -> MimePart:
    """含公开 plain + html 的已批准 alternative 束。"""
    p = MimePart(uid="bundle-plain", media_type="text/plain",
                 content="公共副本：已批准纯文本正文。")
    h = MimePart(uid="bundle-html", media_type="text/html",
                 content="<html><body>公共副本：已批准 HTML 正文。</body></html>")
    return MimePart(
        uid="approved-bundle", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="b"'},
        children=[p, h],
    )


# ---------------------------------------------------------------------------
# 场景 5：multipart/signed 签名组内含违规 -> 只能整体替换为公共副本
# ---------------------------------------------------------------------------

def signed_request(with_copy: bool = True, ceiling: C = C.INTERNAL) -> DecisionRequest:
    body = MimePart(
        uid="signed-body", media_type="text/plain",
        content="签名覆盖的机密正文。",
        tags=("signed-content",),
    )
    pdf = MimePart(
        uid="signed-pdf", media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="inside.pdf"'},
        content=b"SYNTHETIC-SIGNED-SECRET",
        disposition="attachment", filename="inside.pdf",
    )
    group = MimePart(
        uid="signed-group", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="sg"'},
        children=[body, pdf],
    )
    sig = MimePart(
        uid="signature", media_type="application/pgp-signature",
        headers={"Content-Type": "application/pgp-signature; name=signature.asc"},
        content=b"SYNTHETIC-FAKE-SIGNATURE",
    )
    env = MimePart(
        uid="signed-env", media_type="multipart/signed",
        headers={
            "Content-Type": 'multipart/signed; protocol="application/pgp-signature"; '
                            'micalg="pgp-sha256"; boundary="se"'
        },
        children=[group, sig],
    )
    root = MimePart(
        uid="root", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="r"'},
        children=[env],
    )
    copies = []
    if with_copy:
        pub_body = MimePart(
            uid="copy-body", media_type="text/plain",
            content="公共副本：签名组替换后的已批准公开正文。",
        )
        copy_root = MimePart(
            uid="public-copy-root", media_type="multipart/mixed",
            headers={"Content-Type": 'multipart/mixed; boundary="pc"'},
            children=[pub_body],
        )
        copies.append(PublicCopy(
            id="pub-copy-1", signed_unit_uid="signed-env", root=copy_root,
            classification=C.PUBLIC, cost=5.0, tags=("public-copy",),
        ))
    return DecisionRequest(
        tree=tree(root),
        levels={
            "root": C.INTERNAL, "signed-env": C.INTERNAL,
            "signed-group": C.INTERNAL, "signed-body": C.CONFIDENTIAL,
            "signed-pdf": C.SECRET, "signature": C.PUBLIC,
        },
        recipients=[recipient("external", ceiling)],
        clients=[
            public_client("sign-viewer", displays=frozenset({"signed-body"}),
                          saves=frozenset({"signed-pdf"})),
        ],
        public_copies=copies,
        required_body=RequiredBodySpec(group_uid="signed-group"),
    )


# ---------------------------------------------------------------------------
# 场景 6：外层干净正文 + 嵌套邮件内含违规；
#         可“内部采用批准正文”（便宜）或“整封嵌套邮件隔离”（贵）
# ---------------------------------------------------------------------------

def nested_tradeoff_request(costs: CostConfig | None = None) -> DecisionRequest:
    outer_plain = MimePart(
        uid="outer-plain", media_type="text/plain",
        content="外层必需正文（公开已批准）。", approved=True, role="required-body",
    )
    outer_html = MimePart(
        uid="outer-html", media_type="text/html",
        content="<html><body>外层必需正文 HTML。</body></html>", approved=True,
    )
    outer_alt = MimePart(
        uid="outer-alt", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="oa"'},
        children=[outer_plain, outer_html],
    )

    inner_plain = MimePart(
        uid="inner-plain", media_type="text/plain",
        content="嵌套邮件里的已批准公开等价正文。", approved=True,
    )
    inner_html = MimePart(
        uid="inner-conf-html", media_type="text/html",
        content="<html><body>嵌套邮件中的机密 HTML。</body></html>",
        tags=("nested-confidential",),
    )
    inner_alt = MimePart(
        uid="inner-alt", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="ia"'},
        children=[inner_plain, inner_html],
    )
    inner_root = MimePart(
        uid="inner-root", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="ir"'},
        children=[inner_alt],
    )
    nested_msg = MimePart(
        uid="nested-msg", media_type="message/rfc822",
        headers={
            "Content-Type": 'message/rfc822; name="forwarded.eml"',
            "Content-Disposition": 'attachment; filename="forwarded.eml"',
        },
        disposition="attachment", filename="forwarded.eml",
        children=[inner_root],
    )
    root = MimePart(
        uid="root", media_type="multipart/mixed",
        headers={"Content-Type": 'multipart/mixed; boundary="r"'},
        children=[outer_alt, nested_msg],
    )
    kwargs = {"costs": costs} if costs is not None else {}
    return DecisionRequest(
        tree=tree(root),
        levels={
            "root": C.INTERNAL, "outer-alt": C.PUBLIC,
            "outer-plain": C.PUBLIC, "outer-html": C.PUBLIC,
            "nested-msg": C.INTERNAL, "inner-root": C.INTERNAL,
            "inner-alt": C.INTERNAL, "inner-plain": C.PUBLIC,
            "inner-conf-html": C.CONFIDENTIAL,
        },
        recipients=[recipient("external", C.INTERNAL)],
        clients=[
            public_client(
                "opener",
                displays=frozenset({"outer-html", "inner-conf-html"}),
                saves=frozenset({"nested-msg"}),
                opens_messages=frozenset({"nested-msg"}),
            ),
        ],
        required_body=RequiredBodySpec(group_uid="outer-alt"),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 场景 7：签名组在嵌套邮件内且无公共副本 -> 整封嵌套邮件隔离是唯一出路
# ---------------------------------------------------------------------------

def nested_signed_no_copy_request() -> DecisionRequest:
    outer_plain = MimePart(
        uid="outer-plain", media_type="text/plain",
        content="外层公开正文。", approved=True,
    )
    outer_alt = MimePart(
        uid="outer-alt", media_type="multipart/alternative",
        children=[outer_plain],
    )
    signed_body = MimePart(
        uid="nested-signed-body", media_type="text/plain",
        content="嵌套签名邮件中的机密正文。",
    )
    signed_group = MimePart(
        uid="nested-signed-group", media_type="multipart/mixed",
        children=[signed_body],
    )
    sig = MimePart(uid="nested-sig", media_type="application/pgp-signature",
                   content=b"fake-sig")
    signed_env = MimePart(
        uid="nested-signed-env", media_type="multipart/signed",
        headers={"Content-Type": 'multipart/signed; protocol="application/pgp-signature"'},
        children=[signed_group, sig],
    )
    nested_msg = MimePart(
        uid="nested-msg", media_type="message/rfc822",
        headers={"Content-Disposition": 'attachment; filename="nested-signed.eml"'},
        disposition="attachment", filename="nested-signed.eml",
        children=[signed_env],
    )
    root = MimePart(
        uid="root", media_type="multipart/mixed", children=[outer_alt, nested_msg],
    )
    return DecisionRequest(
        tree=tree(root),
        levels={
            "root": C.INTERNAL, "outer-alt": C.PUBLIC, "outer-plain": C.PUBLIC,
            "nested-msg": C.INTERNAL, "nested-signed-env": C.INTERNAL,
            "nested-signed-group": C.INTERNAL, "nested-signed-body": C.CONFIDENTIAL,
            "nested-sig": C.PUBLIC,
        },
        recipients=[recipient("external", C.INTERNAL)],
        clients=[
            public_client("opener", displays=frozenset({"outer-plain"}),
                          opens_messages=frozenset({"nested-msg"})),
        ],
        required_body=RequiredBodySpec(group_uid="outer-alt"),
    )
