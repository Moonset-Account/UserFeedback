"""校验位规则的单元测试：加权计算、结构校验、自定义字符表。"""

from __future__ import annotations

import unittest
from itertools import islice

from deid import (
    ChecksumRule,
    NumberPlan,
    ReservedDigit,
    Segment,
    build_candidate_pool,
    build_synthetic_plan,
    is_structurally_valid,
)
from deid.numbers import candidates_for_segment, compute_check_digit


class ChecksumTests(unittest.TestCase):
    def test_compute_check_digit_basic_mod10(self) -> None:
        rule = ChecksumRule(
            name="R",
            check_position=2,
            weights=(1, 3, 7),
            positions=(0, 1, 3),
            modulus=10,
        )
        chars = list("42?9")
        # (1*4 + 3*2 + 7*9) mod 10 = (4 + 6 + 63) mod 10 = 73 mod 10 = 3
        self.assertEqual(compute_check_digit(rule, chars), "3")

    def test_synthetic_plan_pool_size_and_validity(self) -> None:
        plan = build_synthetic_plan()
        # 3 个自由位，两个号段，共 2 * 10^3 = 2000 个结构合法候选。
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 10_000)
        self.assertEqual(len(pool), 2000)
        self.assertEqual(len(set(pool)), len(pool))
        for number in pool:
            self.assertTrue(is_structurally_valid(number, plan))
        # 保留位固定。
        for number in pool:
            self.assertEqual(number[2], "9")
            self.assertEqual(number[8], "7")

    def test_tampered_digit_fails_validation(self) -> None:
        plan = build_synthetic_plan()
        number = next(candidates_for_segment(plan, plan.segments[0], 10_000))
        self.assertTrue(is_structurally_valid(number, plan))
        tampered = number[:4] + str((int(number[4]) + 1) % 10) + number[5:]
        self.assertNotEqual(tampered, number)
        self.assertFalse(is_structurally_valid(tampered, plan))

    def test_reserved_digit_violation_fails(self) -> None:
        plan = build_synthetic_plan()
        number = next(candidates_for_segment(plan, plan.segments[0], 10_000))
        bad = number[:2] + "8" + number[3:]
        self.assertFalse(is_structurally_valid(bad, plan))

    def test_unknown_prefix_fails(self) -> None:
        plan = build_synthetic_plan()
        number = next(candidates_for_segment(plan, plan.segments[0], 10_000))
        self.assertFalse(is_structurally_valid("99" + number[2:], plan))

    def test_custom_alphabet_with_x_check_character(self) -> None:
        # 长度 3：前缀 5，自由位 1，校验位 2；模 11，字符表 0-9+X。
        plan = NumberPlan(
            length=3,
            segments=(Segment(code="X1", prefix="5", length=3),),
            checksum_rules=(
                ChecksumRule(
                    name="mod11",
                    check_position=2,
                    weights=(4,),
                    positions=(1,),
                    modulus=11,
                    alphabet="0123456789X",
                ),
            ),
        )
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        self.assertEqual(len(pool), 10)
        # d1=9 -> 4*9=36 mod 11 = 3 -> "3"；d1=8 -> 32 mod 11 = 10 -> "X"
        self.assertIn("593", pool)
        self.assertIn("58X", pool)
        self.assertTrue(is_structurally_valid("58X", plan))
        self.assertFalse(is_structurally_valid("589", plan))

    def test_dependent_rules_use_topological_order(self) -> None:
        # 长度 3：位置 0 前缀 7；位置 1 为校验 B（依赖前缀位 0，先算）；
        # 位置 2 为校验 A（同时引用位置 1，即依赖 B，后算）。
        plan = NumberPlan(
            length=3,
            segments=(Segment(code="D", prefix="7", length=3),),
            checksum_rules=(
                ChecksumRule(
                    name="A",
                    check_position=2,
                    weights=(2, 3),
                    positions=(0, 1),
                    modulus=10,
                ),
                ChecksumRule(
                    name="B",
                    check_position=1,
                    weights=(5,),
                    positions=(0,),
                    modulus=10,
                ),
            ),
        )
        # 无自由位：B(1) = 5*7 mod 10 = 5；A(2) = (2*7 + 3*5) mod 10 = 9。
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        self.assertEqual(pool, ["759"])
        self.assertTrue(is_structurally_valid("759", plan))
        self.assertFalse(is_structurally_valid("758", plan))
        self.assertEqual(
            [rule.name for rule in plan.rule_order], ["B", "A"]
        )

    def test_cyclic_rule_dependency_rejected(self) -> None:
        with self.assertRaises(ValueError):
            NumberPlan(
                length=3,
                segments=(Segment(code="C", prefix="3", length=3),),
                checksum_rules=(
                    ChecksumRule(
                        name="A",
                        check_position=1,
                        weights=(1,),
                        positions=(2,),
                        modulus=10,
                    ),
                    ChecksumRule(
                        name="B",
                        check_position=2,
                        weights=(1,),
                        positions=(1,),
                        modulus=10,
                    ),
                ),
            )

    def test_reserved_and_check_position_overlap_rejected(self) -> None:
        with self.assertRaises(ValueError):
            NumberPlan(
                length=2,
                segments=(Segment(code="O", prefix="6", length=2),),
                reserved=(ReservedDigit(position=1, digit="0"),),
                checksum_rules=(
                    ChecksumRule(
                        name="A",
                        check_position=1,
                        weights=(1,),
                        positions=(0,),
                        modulus=10,
                    ),
                ),
            )

    def test_generation_is_deterministic_and_sorted(self) -> None:
        plan = build_synthetic_plan()
        first = list(
            islice(candidates_for_segment(plan, plan.segments[0], 10_000), 5)
        )
        second = list(
            islice(candidates_for_segment(plan, plan.segments[0], 10_000), 5)
        )
        self.assertEqual(first, second)
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 10_000)
        self.assertEqual(pool, sorted(pool))


if __name__ == "__main__":
    unittest.main()
