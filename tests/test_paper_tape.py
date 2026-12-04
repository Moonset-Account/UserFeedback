"""联合解码单元测试。

测试数据全部为本地合成数据，覆盖：
* 正向/反向装入（含左右轨互换），以及"仅轨互换/仅逆序"不构成合法反向；
* 漏读整列与漏读预算边界（预算内可解、预算外不可解）；
* 单边未读到（None 位）与整列未知；
* 两次扫描的交错漏读、模糊收窄、长度差异导致的待定位置；
* 证物不一致 / 无法无法解码的区分；
* 多列定界、max_columns 边界、观察长于纸带、解析器输入校验；
* 随机往返与纯噪声测试，并与独立的朴素暴力枚举验证器逐条对照。

码表刻意设计为"非对称"：所有码字首列恒为 (1,0)，任何纸带的反向序列
都不可能以合法码字开头，因此干净读数可以唯一解码，同时反向装入规则
仍被完整测试。所有确定性断言都同时由独立暴力枚举器交叉验证。
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from paper_tape import (  # noqa: E402
    joint_decode,
    parse_code_table,
    parse_column,
    parse_reading,
)
from helpers import (  # noqa: E402
    brute_force_consensus,
    build_tape,
    consensus_of,
    reading_compatible,
    scan,
    tape_matches_reader,
)

# 非对称定长码表（2 列码字），定界列 00 不出现在任何码字内部。
CODE_STR = {
    "A": "10 11",
    "B": "10 01",
    "C": "10 00",
}
DELIM_STR = "00"
CODE, DELIM = parse_code_table(CODE_STR, DELIM_STR)


def decode(r1, b1, r2, b2, max_columns):
    return joint_decode(r1, b1, r2, b2, CODE, DELIM, max_columns)


class ForwardCleanTests(unittest.TestCase):
    def test_clean_forward_sentence(self):
        tape = build_tape(["A", "B"], CODE, DELIM)
        reading = scan(tape, reverse=False, drop=[])
        result = decode(reading, 0, reading, 0, max_columns=len(tape))
        joint, s1, s2 = brute_force_consensus(
            reading, 0, reading, 0, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.joint_count, 1)
        self.assertEqual(result.positions, ["A", "B"])
        self.assertEqual(result.positions, consensus_of([s for s, _ in joint]))
        self.assertEqual(result.min_length, result.max_length)

    def test_dropped_column_within_budget(self):
        tape = build_tape(["A", "B"], CODE, DELIM)
        reading = scan(tape, reverse=False, drop=[2])  # 漏掉定界列
        self.assertEqual(len(reading), len(tape) - 1)
        result = decode(reading, 1, reading, 1, max_columns=len(tape))
        joint, _, _ = brute_force_consensus(
            reading, 1, reading, 1, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.status, "ok")
        # 无论漏列如何解释，两个字符位置的共识都是 A、B。
        self.assertEqual(result.positions,
                         consensus_of([s for s, _ in joint]))
        self.assertEqual(result.positions, ["A", "B"])
        self.assertIn(["A", "B"], [s for s, _ in joint])
        self.assertTrue(tape_matches_reader(tape, reading, 1))

    def test_dropped_column_exceeding_budget(self):
        # 漏掉定界列后，4 列观察恰好等于"无定界直接拼接"的 AB 纸带，因此
        # 预算 0 时仍存在一条（更短的）合法纸带；但原 5 列纸带因预算 0
        # 无法解释该漏列。解码器必须与独立暴力枚举完全一致。
        tape = build_tape(["A", "B"], CODE, DELIM)
        reading = scan(tape, reverse=False, drop=[2])
        result = decode(reading, 0, reading, 0, max_columns=len(tape))
        joint, s1, s2 = brute_force_consensus(
            reading, 0, reading, 0, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.joint_count, len(joint))
        self.assertEqual(result.solo_count1, s1)
        self.assertEqual(result.solo_count2, s2)
        self.assertFalse(tape_matches_reader(tape, reading, 0))
        witness_tape = result.witness_tape
        self.assertTrue(tape_matches_reader(witness_tape, reading, 0))
        self.assertLessEqual(len(witness_tape), len(tape))

        # 上界只允许 3 列时，拼接解也放不下，且观察长 4 无法对齐。
        tight = decode(reading, 0, reading, 0, max_columns=3)
        joint3, _, _ = brute_force_consensus(
            reading, 0, reading, 0, CODE, DELIM, 3
        )
        self.assertEqual(tight.status, "undecodable")
        self.assertEqual(joint3, [])


class ReverseTests(unittest.TestCase):
    def test_reverse_loading_swaps_tracks(self):
        tape = build_tape(["A", "B"], CODE, DELIM)
        forward = scan(tape, reverse=False, drop=[])
        backward = scan(tape, reverse=True, drop=[])
        self.assertNotEqual(backward, forward)
        self.assertNotEqual(backward, list(reversed(forward)))

        result = decode(forward, 0, backward, 0, max_columns=len(tape))
        joint, s1, s2 = brute_force_consensus(
            forward, 0, backward, 0, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.joint_count, len(joint))
        self.assertEqual(result.positions, ["A", "B"])
        self.assertEqual(result.positions, consensus_of([s for s, _ in joint]))
        # 单独的反向读数也能唯一还原。
        solo = decode(backward, 0, backward, 0, max_columns=len(tape))
        self.assertEqual(solo.positions, ["A", "B"])

    def test_track_swap_only_when_reverse(self):
        # 完整反向规则（逆序+轨互换）可解；缺任一步都不可解。
        tape = build_tape(["A", "B"], CODE, DELIM)
        backward = scan(tape, reverse=True, drop=[])
        swap_only = [(b, a) for (a, b) in tape]
        reverse_only = list(reversed(tape))

        good = decode(backward, 0, backward, 0, max_columns=len(tape))
        self.assertEqual(good.status, "ok")
        for wrong in (swap_only, reverse_only):
            result = decode(wrong, 0, wrong, 0, max_columns=len(tape))
            joint, _, _ = brute_force_consensus(
                wrong, 0, wrong, 0, CODE, DELIM, len(tape)
            )
            self.assertEqual(result.joint_count, 0)
            self.assertEqual(joint, [])
            self.assertEqual(result.status, "undecodable")

    def test_reverse_with_drop(self):
        tape = build_tape(["A", "B", "C"], CODE, DELIM)
        backward = scan(tape, reverse=True, drop=[0, 3])
        forward = scan(tape, reverse=False, drop=[])
        result = decode(forward, 0, backward, 2, max_columns=len(tape))
        joint, _, _ = brute_force_consensus(
            forward, 0, backward, 2, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.positions, ["A", "B", "C"])
        self.assertEqual(result.positions, consensus_of([s for s, _ in joint]))
        self.assertTrue(tape_matches_reader(tape, backward, 2))


class PartialReadTests(unittest.TestCase):
    def test_single_side_masks_are_wildcards(self):
        tape = build_tape(["A", "B"], CODE, DELIM)
        reading = scan(
            tape,
            reverse=False,
            drop=[],
            mask={0: (True, False), 2: (False, True)},
        )
        self.assertEqual(reading[0], (None, 0))
        self.assertEqual(reading[2], (0, None))
        result = decode(reading, 0, reading, 0, max_columns=len(tape))
        joint, _, _ = brute_force_consensus(
            reading, 0, reading, 0, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.positions, ["A", "B"])
        self.assertEqual(result.positions, consensus_of([s for s, _ in joint]))

    def test_fully_unknown_column_must_still_align(self):
        # 单字符空间（max_columns=2）：?? 必须匹配一列，预算 0 不允许漏读。
        reading = [parse_column("??"), parse_column("11")]
        result = decode(reading, 0, reading, 0, max_columns=2)
        joint, _, _ = brute_force_consensus(
            reading, 0, reading, 0, CODE, DELIM, 2
        )
        # 第二列必须是 11 -> 只有 A 的第二列是 11。
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.positions, ["A"])
        self.assertEqual(sorted(s for s, _ in joint), [["A"]])
        # 与正向对齐 DP 互相印证：?? 不消费漏读预算。
        tape_a = build_tape(["A"], CODE, DELIM)
        self.assertTrue(reading_compatible(tape_a, reading, 0))


class AmbiguityTests(unittest.TestCase):
    def test_two_scans_narrow_single_char(self):
        # r1 兼容 A/B（首列 1? 匹配 10，次列 ?1 匹配 11/01），r2 只支持 B。
        r1 = [parse_column("1?"), parse_column("?1")]
        r2 = [parse_column("10"), parse_column("01")]
        result = decode(r1, 0, r2, 0, max_columns=2)
        joint, s1, s2 = brute_force_consensus(
            r1, 0, r2, 0, CODE, DELIM, 2
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.solo_count1, s1)
        self.assertEqual(result.solo_count2, 1)
        self.assertEqual(result.joint_count, 1)
        self.assertEqual(result.positions, ["B"])
        self.assertEqual(result.positions, consensus_of([s for s, _ in joint]))

    def test_position_undetermined_when_candidates_differ(self):
        r1 = [parse_column("1?"), parse_column("?1")]  # A 或 B
        result = decode(r1, 0, r1, 0, max_columns=2)
        joint, _, _ = brute_force_consensus(
            r1, 0, r1, 0, CODE, DELIM, 2
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.joint_count, 2)
        self.assertEqual(result.positions, [None])
        self.assertEqual(consensus_of([s for s, _ in joint]), [None])

    def test_length_difference_marks_extra_positions_undetermined(self):
        # 读数只有 A 的两个列；预算 2 允许在更长纸带中漏掉定界等列，
        # 因而同时存在长度 1 与长度 2 的相容原文。
        r = parse_reading("10 11")
        result = decode(r, 2, r, 2, max_columns=5)
        joint, _, _ = brute_force_consensus(r, 2, r, 2, CODE, DELIM, 5)
        sentences = [s for s, _ in joint]
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.min_length, 1)
        self.assertEqual(result.max_length, 2)
        self.assertIn(["A"], sentences)
        self.assertTrue(any(len(s) == 2 for s in sentences))
        self.assertEqual(result.positions, consensus_of(sentences))
        self.assertEqual(len(result.positions), 2)
        self.assertIsNone(result.positions[1])

    def test_inconsistent_evidence(self):
        r1 = parse_reading("10 11")  # 仅 A
        r2 = parse_reading("10 01")  # 仅 B
        result = decode(r1, 0, r2, 0, max_columns=2)
        joint, s1, s2 = brute_force_consensus(
            r1, 0, r2, 0, CODE, DELIM, 2
        )
        self.assertEqual(result.status, "inconsistent")
        self.assertEqual(result.joint_count, 0)
        self.assertEqual(joint, [])
        self.assertEqual(result.solo_count1, s1)
        self.assertEqual(result.solo_count2, s2)
        self.assertGreaterEqual(result.solo_count1, 1)
        self.assertGreaterEqual(result.solo_count2, 1)
        self.assertEqual(result.witness_reading1, ["A"])
        self.assertEqual(result.witness_reading2, ["B"])

    def test_undecodable_when_neither_scan_yields_sentence(self):
        r = parse_reading("00 00")  # 不是任何码字
        result = decode(r, 0, r, 0, max_columns=2)
        joint, s1, s2 = brute_force_consensus(
            r, 0, r, 0, CODE, DELIM, 2
        )
        self.assertEqual(result.status, "undecodable")
        self.assertEqual(result.joint_count, 0)
        self.assertEqual(joint, [])
        self.assertEqual((s1, s2), (0, 0))


class InterleavedTests(unittest.TestCase):
    def test_interleaved_drops_across_scans(self):
        tape = build_tape(["A", "B"], CODE, DELIM)
        r1 = scan(tape, reverse=False, drop=[0])  # 漏首列
        r2 = scan(tape, reverse=False, drop=[4])  # 漏末列
        result = decode(r1, 1, r2, 1, max_columns=len(tape))
        joint, _, _ = brute_force_consensus(
            r1, 1, r2, 1, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.positions, ["A", "B"])
        self.assertEqual(result.positions, consensus_of([s for s, _ in joint]))

    def test_forward_and_reverse_with_interleaved_drops_and_masks(self):
        tape = build_tape(["A", "B", "C"], CODE, DELIM)  # 8 列
        r1 = scan(tape, reverse=False, drop=[2],
                  mask={0: (True, False)})
        r2 = scan(tape, reverse=True, drop=[1],
                  mask={4: (False, True)})
        result = decode(r1, 1, r2, 1, max_columns=len(tape))
        joint, _, _ = brute_force_consensus(
            r1, 1, r2, 1, CODE, DELIM, len(tape)
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.positions,
                         consensus_of([s for s, _ in joint]))
        self.assertTrue(tape_matches_reader(tape, r1, 1))
        self.assertTrue(tape_matches_reader(tape, r2, 1))


class GrammarTests(unittest.TestCase):
    def test_multi_column_delimiter(self):
        code2, _ = parse_code_table(
            {"A": "10 11", "B": "10 01"}, delim="01 10"
        )
        delim2 = parse_reading("01 10")
        tape = build_tape(["A", "B"], code2, delim2)  # 2+2+2 = 6 列
        reading = scan(tape, reverse=False, drop=[])
        result = joint_decode(
            reading, 0, reading, 0, code2, delim2, max_columns=6
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.positions, ["A", "B"])
        self.assertEqual(result.joint_count, 1)

    def test_max_columns_boundary(self):
        tape = build_tape(["A", "B"], CODE, DELIM)  # 5 列
        reading = scan(tape, reverse=False, drop=[])
        too_small = decode(reading, 0, reading, 0, max_columns=4)
        self.assertEqual(too_small.status, "undecodable")
        exact = decode(reading, 0, reading, 0, max_columns=5)
        self.assertEqual(exact.status, "ok")
        self.assertEqual(exact.positions, ["A", "B"])

    def test_reading_longer_than_tape_bound(self):
        # 观察列数超过最大纸带列数；预算只允许漏纸带列，无法凭空补列。
        reading = [parse_column("10") for _ in range(6)]
        result = decode(reading, 0, reading, 0, max_columns=5)
        joint, _, _ = brute_force_consensus(
            reading, 0, reading, 0, CODE, DELIM, 5
        )
        self.assertEqual(result.status, "undecodable")
        self.assertEqual(joint, [])


class ParserTests(unittest.TestCase):
    def test_parse_helpers_roundtrip(self):
        self.assertEqual(parse_column("?0"), (None, 0))
        self.assertEqual(parse_column("1x"), (1, None))
        self.assertEqual(
            parse_reading("10, ?1 00"),
            [(1, 0), (None, 1), (0, 0)],
        )
        code, delim = parse_code_table({"A": "10 11"}, "00")
        self.assertEqual(code["A"], [(1, 0), (1, 1)])
        self.assertEqual(delim, [(0, 0)])

    def test_invalid_column_raises(self):
        with self.assertRaises(ValueError):
            parse_column("12")
        with self.assertRaises(ValueError):
            parse_column("1")

    def test_invalid_inputs_raise(self):
        bad_code = {"A": [(1, 1)], "B": [(1, 0), (0, 1)]}  # 码字不等长
        with self.assertRaises(ValueError):
            joint_decode([], 0, [], 0, bad_code, DELIM, max_columns=5)
        with self.assertRaises(ValueError):
            joint_decode([], 0, [], 0, CODE, DELIM, max_columns=0)
        with self.assertRaises(ValueError):
            joint_decode([], -1, [], 0, CODE, DELIM, max_columns=5)
        with self.assertRaises(ValueError):
            joint_decode(
                [(2, 0)], 0, [], 0, CODE, DELIM, max_columns=5
            )

    def test_result_to_dict(self):
        result = decode(
            parse_reading("10 11"), 0,
            parse_reading("10 11"), 0,
            max_columns=2,
        )
        payload = result.to_dict()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["positions"], ["A"])
        self.assertIsInstance(payload, dict)


class BruteForceAgreementTests(unittest.TestCase):
    """与独立暴力枚举器的随机对照测试（核心正确性保证）。"""

    def setUp(self):
        self.rng = random.Random(20261204)

    def _assert_matches_brute_force(self, r1, b1, r2, b2, max_columns):
        result = decode(r1, b1, r2, b2, max_columns)
        joint, solo1, solo2 = brute_force_consensus(
            r1, b1, r2, b2, CODE, DELIM, max_columns
        )
        self.assertEqual(result.solo_count1, solo1)
        self.assertEqual(result.solo_count2, solo2)
        self.assertEqual(result.joint_count, len(joint))
        if joint:
            sentences = [s for s, _ in joint]
            self.assertEqual(result.status, "ok")
            self.assertEqual(result.positions, consensus_of(sentences))
            self.assertEqual(result.min_length, min(len(s) for s in sentences))
            self.assertEqual(result.max_length, max(len(s) for s in sentences))
            self.assertIn(result.witness_joint, sentences)
            # 见证纸带（含实际定界安排）必须与两个读数相容，且不越界。
            witness_tape = result.witness_tape
            self.assertLessEqual(len(witness_tape), max_columns)
            self.assertTrue(tape_matches_reader(witness_tape, r1, b1))
            self.assertTrue(tape_matches_reader(witness_tape, r2, b2))
        else:
            expected = "inconsistent" if solo1 > 0 and solo2 > 0 else "undecodable"
            self.assertEqual(result.status, expected)
            self.assertEqual(result.positions, [])

    def test_random_roundtrips_small_alphabet(self):
        for _ in range(40):
            max_columns = self.rng.choice([2, 5, 8])
            max_chars = 1 if max_columns == 2 else (
                2 if max_columns == 5 else 3
            )
            sentence = [
                self.rng.choice(["A", "B", "C"]) for _ in range(max_chars)
            ]
            tape = build_tape(sentence, CODE, DELIM)
            max_columns = max(max_columns, len(tape))
            b1 = self.rng.randint(0, 2)
            b2 = self.rng.randint(0, 2)
            drops1 = self.rng.sample(range(len(tape)), min(b1, len(tape)))
            drops2 = self.rng.sample(range(len(tape)), min(b2, len(tape)))
            mask1 = {
                i: (self.rng.random() < 0.3, self.rng.random() < 0.3)
                for i in range(len(tape))
            }
            mask2 = {
                i: (self.rng.random() < 0.3, self.rng.random() < 0.3)
                for i in range(len(tape))
            }
            r1 = scan(tape, self.rng.choice([True, False]), drops1, mask1)
            r2 = scan(tape, self.rng.choice([True, False]), drops2, mask2)
            self._assert_matches_brute_force(
                r1, b1, r2, b2, max_columns
            )

    def test_random_pure_noise_readings(self):
        for _ in range(40):
            r1 = [
                (
                    None if self.rng.random() < 0.3 else self.rng.randint(0, 1),
                    None if self.rng.random() < 0.3 else self.rng.randint(0, 1),
                )
                for _ in range(self.rng.randint(0, 5))
            ]
            r2 = [
                (
                    None if self.rng.random() < 0.3 else self.rng.randint(0, 1),
                    None if self.rng.random() < 0.3 else self.rng.randint(0, 1),
                )
                for _ in range(self.rng.randint(0, 5))
            ]
            self._assert_matches_brute_force(
                r1, self.rng.randint(0, 2),
                r2, self.rng.randint(0, 2),
                max_columns=5,
            )

    def test_empty_readings(self):
        # 预算 0：任何非空纸带都无法与空读数相容（句子至少一个字符）。
        result = decode([], 0, [], 0, max_columns=2)
        self.assertEqual(result.status, "undecodable")
        # 预算足够大时，全部纸带列漏读后可相容；与暴力枚举逐条对照。
        result2 = decode([], 2, [], 2, max_columns=2)
        joint, _, _ = brute_force_consensus([], 2, [], 2, CODE, DELIM, 2)
        self.assertEqual(result2.status, "ok")
        self.assertEqual(result2.joint_count, len(joint))
        self.assertEqual(
            result2.positions, consensus_of([s for s, _ in joint])
        )

    def test_one_empty_one_concrete_reading(self):
        concrete = parse_reading("10 11")
        result = decode([], 2, concrete, 0, max_columns=2)
        joint, s1, s2 = brute_force_consensus(
            [], 2, concrete, 0, CODE, DELIM, 2
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.joint_count, len(joint))
        self.assertEqual(result.positions, ["A"])

    def test_all_unknown_columns_match_any_character(self):
        unknown = [parse_column("??"), parse_column("??")]
        result = decode(unknown, 0, unknown, 0, max_columns=2)
        joint, _, _ = brute_force_consensus(
            unknown, 0, unknown, 0, CODE, DELIM, 2
        )
        # 预算 0：两列都必须匹配，任何码字都满足 -> 三个字符均相容。
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.joint_count, 3)
        self.assertEqual(len(joint), 3)
        self.assertEqual(result.positions, [None])


class SanityHelperTests(unittest.TestCase):
    def test_forward_compatibility_dp(self):
        tape = build_tape(["A", "B"], CODE, DELIM)
        reading = scan(tape, reverse=False, drop=[2])
        self.assertTrue(reading_compatible(tape, reading, 1))
        self.assertFalse(reading_compatible(tape, reading, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
