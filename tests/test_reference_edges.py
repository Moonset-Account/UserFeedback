"""引用解析边界：容器作用域隔离、悬空引用、Content-Location、暴露闭包。"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from dlpdecision import (  # noqa: E402
    Classification as C,
    ClientBehavior,
    DecisionRequest,
    MimePart,
    MimeTree,
    RecipientPolicy,
    resolve_references,
)


def _part(uid, mt, content=None, **kw):
    return MimePart(uid=uid, media_type=mt, content=content, **kw)


class ReferenceScopeEdgeTest(unittest.TestCase):
    def test_dangling_cid_does_not_resolve_in_other_container(self) -> None:
        # R1 有 logo（机密）；R2 复用 logo（公开）；R3 引用 cid:logo 但池内没有
        logo_conf = _part("logo-conf", "image/png", b"X",
                          headers={"Content-ID": "<logo>"})
        r1 = _part("r1", "multipart/related", children=[
            _part("h1", "text/html", '<img src="cid:logo">'), logo_conf])

        logo_pub = _part("logo-pub", "image/png", b"Y",
                         headers={"Content-ID": "<logo>"})
        r2 = _part("r2", "multipart/related", children=[
            _part("h2", "text/html", '<img src="cid:logo">'), logo_pub])

        r3 = _part("r3", "multipart/related", children=[
            _part("h3", "text/html", '<img src="cid:logo">')])

        root = _part("root", "multipart/mixed", children=[r1, r2, r3])
        tree = MimeTree(root)
        index = resolve_references(tree, level_of=lambda uid: C.CONFIDENTIAL
                                   if uid == "logo-conf" else C.PUBLIC)

        by_ref = {loc.referrer_uid: loc for loc in index.locations}
        self.assertEqual(by_ref["h1"].target_uid, "logo-conf")
        self.assertEqual(by_ref["h2"].target_uid, "logo-pub")
        dangling = by_ref["h3"]
        self.assertFalse(dangling.resolved)
        self.assertIsNone(dangling.target_uid)
        self.assertEqual(dangling.scope_uid, "r3")
        # 关键：悬空引用绝不能跨容器命中 R1/R2 的同名标识
        self.assertNotIn("h3", index.targeting.get("logo-conf", []))
        self.assertNotIn("h3", index.targeting.get("logo-pub", []))

    def test_content_location_matched_within_scope(self) -> None:
        img = _part("loc-img", "image/png", b"Z",
                    headers={"Content-Location": "https://cdn.example.local/a/logo.png"})
        rel = _part("rel", "multipart/related", children=[
            _part("html", "text/html",
                  '<img src="logo.png">'),  # 相对引用，按 basename 匹配
            img])
        tree = MimeTree(_part("root", "multipart/mixed", children=[rel]))
        index = resolve_references(tree)
        loc = next(l for l in index.locations if l.referrer_uid == "html")
        self.assertEqual(loc.scheme, "location")
        self.assertTrue(loc.resolved)
        self.assertEqual(loc.target_uid, "loc-img")

    def test_absolute_external_url_is_not_a_container_reference(self) -> None:
        html = _part("html", "text/html",
                     '<img src="https://external.example.com/x.png">')
        tree = MimeTree(_part("root", "multipart/mixed", children=[html]))
        index = resolve_references(tree)
        self.assertEqual(index.locations, [])

    def test_exposure_closure_through_references_and_nested_open(self) -> None:
        logo = _part("logo", "image/png", b"L", headers={"Content-ID": "<logo>"})
        html = _part("html", "text/html", '<img src="cid:logo">')
        rel = _part("rel", "multipart/related", children=[html, logo])
        inner_body = _part("inner-body", "text/plain", "嵌套邮件正文")
        inner = _part("nested", "message/rfc822",
                      headers={"Content-Disposition": 'attachment; filename="n.eml"'},
                      disposition="attachment", filename="n.eml",
                      children=[_part("inner-root", "multipart/mixed", children=[inner_body])])
        root = _part("root", "multipart/mixed", children=[rel, inner])
        tree = MimeTree(root)
        req = DecisionRequest(
            tree=tree,
            levels={uid: C.PUBLIC for uid in tree.all_uids()},
            recipients=[RecipientPolicy("r", C.PUBLIC)],
            clients=[
                ClientBehavior("renderer", displays=frozenset({"html"})),
                ClientBehavior("opener", displays=frozenset(),
                               opens_messages=frozenset({"nested"})),
            ],
        )
        from dlpdecision import analyze

        analysis = analyze(req)
        # renderer 经引用闭包看到 logo
        self.assertIn("logo", analysis.exposure["renderer"])
        self.assertIn("html", analysis.exposure["renderer"])
        # opener 打开嵌套邮件 -> 整棵子树可见
        exposed = analysis.exposure["opener"]
        self.assertIn("nested", exposed)
        self.assertIn("inner-root", exposed)
        self.assertIn("inner-body", exposed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
