"""输入前提校验测试：题面约束在构造阶段即拒绝自相矛盾的数据。"""

from __future__ import annotations

import unittest

from sealing_audit import ValidationError, audit_dict, problem_from_dict

from tests._builders import PAGES_4, make_problem


def _valid_data() -> dict:
    return make_problem(
        pages=PAGES_4,
        tab_candidates={
            "t1": ["p1"], "t2": ["p2"], "t3": ["p3"], "t4": ["p4"],
        },
        recipients=[
            ("r1", ["p1", "p2"]),
            ("r2", ["p3", "p4"]),
        ],
        envelopes=[
            ("E1", "t1", "t2", 2),
            ("E2", "t3", "t4", 2),
        ],
    )


class ValidationTests(unittest.TestCase):
    def test_valid_data_accepted(self):
        problem = problem_from_dict(_valid_data())
        self.assertEqual(len(problem.pages), 4)

    def test_duplicate_page_id_rejected(self):
        data = _valid_data()
        data["pages"].append(dict(data["pages"][0]))
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_duplicate_document_index_rejected(self):
        data = _valid_data()
        data["pages"][1]["doc_index"] = 1
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_more_than_ten_pages_rejected(self):
        pages = [(f"p{i}", "D1", i) for i in range(1, 12)]
        tabs = {f"t{i}": [f"p{i}"] for i in range(1, 12)}
        data = make_problem(
            pages=pages,
            tab_candidates=tabs,
            recipients=[("r1", [f"p{i}" for i in range(1, 12)])],
            envelopes=[("E1", "t1", "t11", 11)],
        )
        with self.assertRaisesRegex(ValidationError, "10"):
            problem_from_dict(data)

    def test_unknown_page_in_tab_candidate_rejected(self):
        data = _valid_data()
        data["tab_candidates"]["t1"] = ["p1", "pX"]
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_empty_tab_candidates_rejected(self):
        data = _valid_data()
        data["tab_candidates"]["t1"] = []
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_duplicate_candidates_rejected(self):
        data = _valid_data()
        data["tab_candidates"]["t1"] = ["p1", "p1"]
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_bundle_must_be_contiguous_same_document(self):
        # 同文件但跳过中间页 -> 拒绝（同文件检查先于连续性检查，故用同文件数据）
        data = _valid_data()
        data["bundles"] = [{"bundle_id": "b1", "page_ids": ["p1"]}]
        data["pages"] = [
            {"page_id": "p1", "document_id": "D1", "doc_index": 1},
            {"page_id": "p2", "document_id": "D1", "doc_index": 2},
            {"page_id": "p3", "document_id": "D1", "doc_index": 3},
            {"page_id": "p4", "document_id": "D2", "doc_index": 1},
        ]
        data["bundles"] = [{"bundle_id": "b1", "page_ids": ["p1", "p3"]}]
        with self.assertRaisesRegex(ValidationError, "连续"):
            problem_from_dict(data)
        # 跨文件 -> 拒绝
        data = _valid_data()
        data["bundles"] = [{"bundle_id": "b1", "page_ids": ["p2", "p3"]}]
        with self.assertRaisesRegex(ValidationError, "同一份文件"):
            problem_from_dict(data)

    def test_overlapping_bundles_rejected(self):
        data = _valid_data()
        data["bundles"] = [
            {"bundle_id": "b1", "page_ids": ["p1", "p2"]},
            {"bundle_id": "b2", "page_ids": ["p2", "p3"]},
        ]
        # p3 属于 D2，与 p2 跨文件 -> 先触发同文件错误；
        # 为专门覆盖重叠分支，改用同文件三页数据
        data["pages"] = [
            {"page_id": "p1", "document_id": "D1", "doc_index": 1},
            {"page_id": "p2", "document_id": "D1", "doc_index": 2},
            {"page_id": "p3", "document_id": "D1", "doc_index": 3},
            {"page_id": "p4", "document_id": "D2", "doc_index": 1},
        ]
        with self.assertRaisesRegex(ValidationError, "多个折页束"):
            problem_from_dict(data)

    def test_bundle_below_two_pages_rejected(self):
        data = _valid_data()
        data["bundles"] = [{"bundle_id": "b1", "page_ids": ["p1"]}]
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_expected_sequences_must_cover_every_page_once(self):
        # 漏一页
        data = _valid_data()
        data["recipients"][0]["expected_page_ids"] = ["p1"]
        with self.assertRaisesRegex(ValidationError, "覆盖全部实体页"):
            problem_from_dict(data)
        # 同一页分给两个收件人
        data = _valid_data()
        data["recipients"][1]["expected_page_ids"] = ["p2", "p4"]
        with self.assertRaisesRegex(ValidationError, "多个收件人"):
            problem_from_dict(data)

    def test_expected_sequence_must_keep_document_order(self):
        data = _valid_data()
        data["recipients"][0]["expected_page_ids"] = ["p2", "p1"]
        with self.assertRaisesRegex(ValidationError, "页序"):
            problem_from_dict(data)

    def test_envelope_count_must_match_recipient_count(self):
        data = _valid_data()
        data["envelopes"].append(
            {"envelope_id": "E3", "front_tab": "t1", "back_tab": "t1",
             "sheet_count": 1}
        )
        with self.assertRaisesRegex(ValidationError, "一一对应"):
            problem_from_dict(data)

    def test_sheet_total_must_equal_page_count(self):
        data = _valid_data()
        data["envelopes"][1]["sheet_count"] = 1
        with self.assertRaisesRegex(ValidationError, "总张数之和"):
            problem_from_dict(data)

    def test_non_positive_sheet_count_rejected(self):
        data = _valid_data()
        data["envelopes"][0]["sheet_count"] = 0
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_unknown_tab_on_envelope_rejected(self):
        data = _valid_data()
        data["envelopes"][0]["front_tab"] = "tX"
        with self.assertRaises(ValidationError):
            problem_from_dict(data)

    def test_duplicate_identifiers_rejected(self):
        data = _valid_data()
        data["envelopes"][1]["envelope_id"] = "E1"
        with self.assertRaisesRegex(ValidationError, "封套编号重复"):
            problem_from_dict(data)

        data = _valid_data()
        data["recipients"][1]["recipient_id"] = "r1"
        with self.assertRaisesRegex(ValidationError, "收件人编号重复"):
            problem_from_dict(data)

    def test_audit_dict_accepts_mapping_and_returns_result(self):
        result = audit_dict(_valid_data())
        self.assertEqual(result.compatible_packing_count, 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
