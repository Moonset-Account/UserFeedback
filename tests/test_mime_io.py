"""用标准库构造的真实合成 MIME 报文验证解析器、端到端决策与序列化回读。"""

import os
import sys
import unittest
from email.mime.message import MIMEMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from dlpdecision import (  # noqa: E402
    Classification as C,
    ClientBehavior,
    DecisionRequest,
    RecipientPolicy,
    parse_mime,
    solve,
    to_mime_bytes,
)


def build_raw_message() -> bytes:
    # 外层：mixed > related > alternative(plain 已批准 + html 引用 cid:logo) + 机密 logo
    outer_alt = MIMEMultipart("alternative")
    outer_alt.attach(MIMEText("APPROVED-PLAIN 已批准公开正文", "plain", "utf-8"))
    outer_alt.attach(MIMEText(
        '<html><body>机密 HTML <img src="cid:logo"></body></html>', "html", "utf-8"))

    outer_rel = MIMEMultipart("related")
    outer_rel.attach(outer_alt)
    secret_logo = MIMEImage(b"SYNTHETIC-SECRET-LOGO-BYTES", _subtype="png")
    secret_logo.add_header("Content-ID", "<logo>")
    secret_logo.add_header("Content-Disposition", "inline", filename="logo.png")
    outer_rel.attach(secret_logo)

    # 嵌套附件邮件：自己的 related 复用同一个 cid:logo，但资源是公开的
    inner_html = MIMEText('<html><body>转发 <img src="cid:logo"></body></html>',
                          "html", "utf-8")
    public_logo = MIMEImage(b"SYNTHETIC-PUBLIC-LOGO-BYTES", _subtype="png")
    public_logo.add_header("Content-ID", "<logo>")
    inner_rel = MIMEMultipart("related")
    inner_rel.attach(inner_html)
    inner_rel.attach(public_logo)
    nested = MIMEMessage(inner_rel)
    nested.add_header("Content-Disposition", 'attachment; filename="forwarded.eml"')

    root = MIMEMultipart("mixed")
    root["Subject"] = "synthetic dlp parse test"
    root["From"] = "sender@example.com"
    root["To"] = "partner@example.com"
    root.attach(outer_rel)
    root.attach(nested)
    return root.as_bytes()


class MimeIoTest(unittest.TestCase):
    def test_parse_real_mime_and_scope_ids(self) -> None:
        tree = parse_mime(build_raw_message())
        # 找到两个 Content-ID 同为 <logo> 的图片
        logos = [p for p in tree.iter_parts()
                 if p.media_type == "image/png" and p.content_id == "logo"]
        self.assertEqual(len(logos), 2)
        # 嵌套 message/rfc822 被解析为带内嵌实体子树的节点
        messages = [p for p in tree.iter_parts() if p.is_message]
        self.assertEqual(len(messages), 1)
        self.assertTrue(messages[0].children and messages[0].children[0].is_related)

        from dlpdecision import resolve_references
        index = resolve_references(tree)
        targets = {}
        for loc in index.locations:
            targets[(loc.scope_path, loc.referrer_uid)] = (loc.target_uid, loc.resolved)
        resolved = {loc.referrer_uid: loc for loc in index.locations}
        # 两个 html 引用各自解析
        html_parts = [p for p in tree.iter_parts() if p.media_type == "text/html"]
        self.assertEqual(len(html_parts), 2)
        for h in html_parts:
            self.assertIn(h.uid, resolved)
            self.assertTrue(resolved[h.uid].resolved)
        target_uids = {loc.target_uid for loc in index.locations}
        self.assertEqual(len(target_uids), 2)  # 没有塌缩成同一个目标

    def test_end_to_end_decision_on_parsed_tree(self) -> None:
        tree = parse_mime(build_raw_message())
        # 依据解析出的 uid 构造分级：按内容特征定位
        levels = {uid: C.INTERNAL for uid in tree.all_uids()}
        approved_plain = None
        secret_logo_uid = None
        public_logo_uid = None
        outer_html_uid = None
        for p in tree.iter_parts():
            if p.media_type == "text/plain" and p.content and "APPROVED-PLAIN" in p.content:
                p.approved = True
                p.role = "required-body"
                approved_plain = p.uid
            if p.media_type == "image/png" and p.content == b"SYNTHETIC-SECRET-LOGO-BYTES":
                levels[p.uid] = C.CONFIDENTIAL
                secret_logo_uid = p.uid
            if p.media_type == "image/png" and p.content == b"SYNTHETIC-PUBLIC-LOGO-BYTES":
                levels[p.uid] = C.PUBLIC
                public_logo_uid = p.uid
            if p.media_type == "text/html" and p.content and "机密 HTML" in p.content:
                levels[p.uid] = C.CONFIDENTIAL
                outer_html_uid = p.uid
        self.assertTrue(all([approved_plain, secret_logo_uid, public_logo_uid, outer_html_uid]))

        req = DecisionRequest(
            tree=tree,
            levels=levels,
            recipients=[RecipientPolicy("partner", C.INTERNAL)],
            clients=[
                ClientBehavior("html-client", displays=frozenset({outer_html_uid})),
                ClientBehavior("text-client",
                               displays=frozenset({approved_plain}),
                               can_render=frozenset({"text/plain"}),
                               prefer=("text/plain",)),
            ],
        )
        result = solve(req)
        self.assertTrue(result.feasible, result.blocking_reasons)
        q_targets = {q.target_uid for q in result.quarantine_decisions}
        self.assertIn(secret_logo_uid, q_targets)
        self.assertNotIn(public_logo_uid, q_targets)
        self.assertEqual(
            {a.kind.value for a in result.optimal.actions},
            {"quarantine", "adopt_body"},
        )
        # 隔离决定的引用位置指向解析后的外层 html
        q = next(q for q in result.quarantine_decisions if q.target_uid == secret_logo_uid)
        self.assertEqual(q.reference_locations[0].referrer_uid, outer_html_uid)

        # 序列化外发结构并重新解析：机密字节消失、通知正文可读
        outbound_bytes = to_mime_bytes(result.outbound_tree)
        self.assertNotIn(b"SYNTHETIC-SECRET-LOGO-BYTES", outbound_bytes)
        reparsed = parse_mime(outbound_bytes)
        texts = [p.content for p in reparsed.iter_parts()
                 if p.is_text_body and isinstance(p.content, str)]
        self.assertTrue(any("隔离通知" in t for t in texts))
        # 公开的内层 logo 仍在
        self.assertTrue(any(
            p.media_type == "image/png" and p.content == b"SYNTHETIC-PUBLIC-LOGO-BYTES"
            for p in reparsed.iter_parts()
        ))


if __name__ == "__main__":
    unittest.main(verbosity=2)
