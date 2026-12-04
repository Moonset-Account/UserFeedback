"""输出隐私边界与序列化测试。

检验台只能输出页签位置与不透明编号，不得输出正文或收件人姓名字段；
本测试同时固定公共序列化结构，便于外部系统消费。
"""

from __future__ import annotations

import json
import unittest

from sealing_audit import (
    CONFLICT,
    INSUFFICIENT_EVIDENCE,
    AuditResult,
    audit_dict,
)

from tests._builders import PAGES_4, make_problem

# 模拟真实数据里可能混入的敏感字样；它们只能作为普通不透明编号的取值，
# 核对器没有任何正文/姓名语义字段。
SECRET_NAME = "收件人真名张三"
SECRET_BODY = "正文机密段落"


class PrivacyBoundaryTests(unittest.TestCase):
    def test_result_only_carries_opaque_identifiers_and_positions(self):
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "tA": ["p1", "p3"],
                "tB": ["p2", "p4"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4"]),
            ],
            envelopes=[
                ("E1", "tA", "tB", 2),
                ("E2", "tA", "tB", 2),
            ],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, INSUFFICIENT_EVIDENCE)

        allowed_keys = {
            "verdict",
            "compatible_packing_count",
            "correct_packing_count",
            "misinserted_packing_count",
            "rescan_positions",
            "envelope_positions",
            "conflict",
        }
        payload = result.to_dict()
        self.assertEqual(set(payload), allowed_keys)
        for envelope in payload["envelope_positions"].values():
            for position in envelope:
                self.assertEqual(
                    set(position), {"position", "possible_page_ids", "observed_tab"}
                )
                self.assertNotIn("recipient", position)
                self.assertNotIn("name", position)
                self.assertNotIn("body", position)
                self.assertNotIn("content", position)
        # 补扫清单只含封套编号和封内位置序号
        for envelope_id, positions in result.rescan_positions.items():
            self.assertIsInstance(envelope_id, str)
            for pos in positions:
                self.assertIsInstance(pos, int)

    def test_no_sensitive_semantics_even_if_identifier_looks_like_a_name(self):
        # 即使调用方把敏感字符串塞进不透明编号，结果结构里也没有姓名/正文字段；
        # recipient_id 不会出现在 AuditResult 的任何输出中。
        data = make_problem(
            pages=[(SECRET_BODY, "D1", 1)],
            tab_candidates={"t1": [SECRET_BODY]},
            recipients=[(SECRET_NAME, [SECRET_BODY])],
            envelopes=[("E1", "t1", "t1", 1)],
        )
        result = audit_dict(data)
        payload = result.to_dict()
        serialized = json.dumps(payload, ensure_ascii=False)
        # 收件人标识不进入核对结论输出
        self.assertNotIn(SECRET_NAME, serialized)
        # 实体页编号作为不透明标识可出现，但不存在正文/姓名命名字段
        self.assertNotIn('"name"', serialized)
        self.assertNotIn('"body"', serialized)
        self.assertNotIn('"recipient_id"', serialized)

    def test_conflict_payload_shape(self):
        data = make_problem(
            pages=[("p1", "D1", 1), ("p2", "D1", 2)],
            tab_candidates={"t1": ["p1"], "t2": ["p2"]},
            recipients=[("r1", ["p1", "p2"])],
            envelopes=[("E1", "t2", "t1", 2)],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, CONFLICT)
        payload = result.to_dict()
        self.assertEqual(payload["conflict"]["reason_code"], "no_compatible_packing")
        self.assertEqual(payload["conflict"]["envelope_ids"], ["E1"])
        self.assertEqual(payload["rescan_positions"], {})
        self.assertEqual(payload["envelope_positions"], {})
        # 整体 JSON 可序列化
        json.dumps(payload, ensure_ascii=False)

    def test_result_is_frozen_dataclass(self):
        data = make_problem(
            pages=[("p1", "D1", 1)],
            tab_candidates={"t1": ["p1"]},
            recipients=[("r1", ["p1"])],
            envelopes=[("E1", "t1", "t1", 1)],
        )
        result = audit_dict(data)
        self.assertIsInstance(result, AuditResult)
        with self.assertRaises(Exception):
            result.verdict = CONFLICT  # type: ignore[misc]


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
