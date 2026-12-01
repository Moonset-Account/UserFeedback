"""公开 API 契约与包元数据检查。"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import dlpdecision  # noqa: E402
from dlpdecision import (  # noqa: E402
    Action,
    ActionKind,
    ApprovedBody,
    Classification,
    ClientBehavior,
    CostConfig,
    DecisionRequest,
    MimePart,
    MimeTree,
    PublicCopy,
    RecipientPolicy,
    RequiredBodySpec,
    ReferenceLocation,
    analyze,
    build_catalog,
    parse_mime,
    render_text,
    solve,
    to_mime_bytes,
)


class PublicApiContractTest(unittest.TestCase):
    def test_version_and_exports(self) -> None:
        self.assertEqual(dlpdecision.__version__, "1.0.0")
        for name in [
            "Classification", "MimePart", "MimeTree", "DecisionRequest",
            "RecipientPolicy", "ClientBehavior", "ApprovedBody", "PublicCopy",
            "RequiredBodySpec", "CostConfig", "solve", "analyze",
            "build_catalog", "render_text", "parse_mime", "to_mime_bytes",
            "ReferenceLocation", "Action", "ActionKind",
        ]:
            self.assertTrue(hasattr(dlpdecision, name), name)

    def test_classification_ordering(self) -> None:
        self.assertLess(Classification.PUBLIC.rank, Classification.SECRET.rank)
        self.assertTrue(Classification.CONFIDENTIAL.allows(Classification.INTERNAL))
        self.assertFalse(Classification.INTERNAL.allows(Classification.CONFIDENTIAL))

    def test_render_text_returns_str_with_conclusion(self) -> None:
        plain = MimePart(uid="p", media_type="text/plain", content="ok", approved=True)
        tree = MimeTree(MimePart(uid="root", media_type="multipart/alternative",
                                 children=[plain]))
        req = DecisionRequest(
            tree=tree, levels={"root": Classification.PUBLIC, "p": Classification.PUBLIC},
            recipients=[RecipientPolicy("r", Classification.PUBLIC)],
            clients=[ClientBehavior("c", displays=frozenset({"p"}))],
            required_body=RequiredBodySpec(group_uid="root"),
        )
        result = solve(req)
        text = render_text(result)
        self.assertIn("邮件出站 DLP 离线决策报告", text)
        self.assertIn("存在合规结构", text)

    def test_action_kind_values(self) -> None:
        self.assertEqual(
            {k.value for k in ActionKind},
            {"quarantine", "adopt_body", "replace_signed"},
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
