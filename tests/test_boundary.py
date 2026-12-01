"""边界条件与静态输入校验：12 人上限、空输入、枚举上限、规划合法性。"""

from __future__ import annotations

import unittest

from deid import (
    ChecksumRule,
    NumberPlan,
    ReservedDigit,
    Segment,
    build_synthetic_plan,
)
from deid.numbers import CandidateSpaceOverflow
from deid.solver import MAX_PERSONS, assign_pseudonyms

from _synth import assert_valid_assignment, make_request, mini_plan


class BoundaryTests(unittest.TestCase):
    def test_twelve_persons_are_supported_and_distinct(self) -> None:
        plan = build_synthetic_plan()
        person_tables = {f"P{i:02d}": ["t1"] for i in range(1, MAX_PERSONS + 1)}
        request = make_request(person_tables, plan)
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(len(result.mapping), MAX_PERSONS)
        self.assertEqual(result.changed_count, MAX_PERSONS)

    def test_more_than_twelve_persons_rejected(self) -> None:
        plan = mini_plan()
        person_tables = {f"P{i:02d}": ["t1"] for i in range(MAX_PERSONS + 2)}
        request = make_request(person_tables, plan)
        with self.assertRaises(ValueError) as ctx:
            assign_pseudonyms(request)
        self.assertIn("超过上限", str(ctx.exception))

    def test_empty_input_returns_empty_mapping(self) -> None:
        result = assign_pseudonyms(make_request({}, mini_plan()))
        self.assertEqual(result.mapping, {})
        self.assertEqual(result.changed_count, 0)
        self.assertEqual(result.retained, frozenset())

    def test_candidate_cap_overflow_is_surfaces(self) -> None:
        plan = build_synthetic_plan()  # 3 个自由位 -> 每号段 10^3 组合
        request = make_request(
            {"P1": ["t1"]}, plan, candidate_cap=999
        )
        with self.assertRaises(CandidateSpaceOverflow):
            assign_pseudonyms(request)

    def test_candidate_cap_allows_generation_at_boundary(self) -> None:
        plan = build_synthetic_plan()
        request = make_request(
            {"P1": ["t1"]}, plan, candidate_cap=1000
        )
        result = assign_pseudonyms(request)
        self.assertEqual(len(result.mapping), 1)

    def test_nested_prefixes_rejected(self) -> None:
        with self.assertRaises(ValueError):
            NumberPlan(
                length=5,
                segments=(
                    Segment(code="X", prefix="12", length=5),
                    Segment(code="Y", prefix="123", length=5),
                ),
            )

    def test_inconsistent_segment_length_rejected(self) -> None:
        with self.assertRaises(ValueError):
            NumberPlan(
                length=4,
                segments=(
                    Segment(code="X", prefix="1", length=4),
                    Segment(code="Y", prefix="2", length=5),
                ),
            )

    def test_checksum_alphabet_size_must_match_modulus(self) -> None:
        with self.assertRaises(ValueError):
            ChecksumRule(
                name="bad",
                check_position=1,
                weights=(1,),
                positions=(0,),
                modulus=11,
                alphabet="0123456789",  # 长度 10 != 11
            )

    def test_routing_unknown_segment_rejected(self) -> None:
        plan = mini_plan()
        request = make_request(
            {"P1": ["t1"]},
            plan,
            allowed_segments={"t1": ("NOPE",)},
        )
        with self.assertRaises(ValueError):
            assign_pseudonyms(request)

    def test_routing_unknown_table_rejected(self) -> None:
        plan = mini_plan()
        request = make_request(
            {"P1": ["t1"]},
            plan,
            allowed_segments={"ghost-table": ("M1",)},
        )
        with self.assertRaises(ValueError):
            assign_pseudonyms(request)

    def test_duplicate_reserved_position_rejected(self) -> None:
        with self.assertRaises(ValueError):
            NumberPlan(
                length=3,
                segments=(Segment(code="Z", prefix="9", length=3),),
                reserved=(
                    ReservedDigit(position=1, digit="1"),
                    ReservedDigit(position=1, digit="2"),
                ),
            )

    def test_weight_position_length_mismatch_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ChecksumRule(
                name="bad",
                check_position=2,
                weights=(1, 2),
                positions=(0,),
                modulus=10,
            )


if __name__ == "__main__":
    unittest.main()
