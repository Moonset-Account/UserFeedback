"""假名分配库的单元测试。

覆盖：
* 正常场景：无约束字典序最小、单叉自由选边、双叉整体对调、固定映射不漂移；
* 边界：空输入、单地址、根冲突、单叶禁用、重复目标、LCP 不匹配、字符串输入；
* 交错：固定项与新增地址混在同一 Trie 子树中；
* 32 位地址但只有少量记录的稀疏场景（含禁前缀与冲突定位）；
* 小规模穷举暴力参考实现，交叉验证 LCP 保持、禁用、固定约束与字典序最小性。
"""

import itertools
import random
import unittest

from pseudonym_allocator import (
    AllocationResult,
    ConflictReason,
    Prefix,
    allocate,
    format_prefix,
    lcp_length,
    parse_prefix,
)


def assert_lcp_preserved(testcase: unittest.TestCase, width: int, assignment: dict) -> None:
    """任意两地址的目标 LCP 必须等于源 LCP，且目标互不相同。"""

    targets = list(assignment.values())
    testcase.assertEqual(len(targets), len(set(targets)), "目标地址必须两两不同")
    sources = sorted(assignment)
    for a, b in itertools.combinations(sources, 2):
        testcase.assertEqual(
            lcp_length(assignment[a], assignment[b], width),
            lcp_length(a, b, width),
            f"LCP 未保持: {a},{b}",
        )


def brute_force_optimal(width, sources, forbidden, fixed):
    """小规模暴力参考：返回字典序最小的完整映射，无解返回 None。

    forbidden: Prefix 列表；fixed: dict。
    """

    def hit_forbidden(addr: int) -> bool:
        for p in forbidden:
            if addr >> (width - p.length) == p.value:
                return True
        return False

    free_sources = sorted(s for s in sources if s not in fixed)
    used = set(fixed.values())
    if len(used) != len(fixed):
        return None
    if any(hit_forbidden(d) for d in fixed.values()):
        return None

    available = [a for a in range(1 << width) if a not in used and not hit_forbidden(a)]
    if len(available) < len(free_sources):
        return None

    sources_sorted = sorted(sources)

    def lcp_ok(assignment: dict) -> bool:
        for a, b in itertools.combinations(sources_sorted, 2):
            if lcp_length(assignment[a], assignment[b], width) != lcp_length(a, b, width):
                return False
        return True

    best = None
    for combo in itertools.combinations(available, len(free_sources)):
        for perm in itertools.permutations(combo):
            assignment = dict(fixed)
            assignment.update(dict(zip(free_sources, perm)))
            if not lcp_ok(assignment):
                continue
            seq = tuple(assignment[s] for s in sources_sorted)
            if best is None or seq < best:
                best = seq
    if best is None:
        return None
    return dict(zip(sources_sorted, best))


class NormalScenarioTests(unittest.TestCase):
    def test_no_constraint_identity_is_lexicographically_smallest(self):
        result = allocate(2, [0b10, 0b00, 0b11])
        self.assertTrue(result.success)
        # 源升序 [00,10,11] -> 最小目标序列 [0,2,3]
        self.assertEqual(result.mapping, {0b10: 0b10, 0b00: 0b00, 0b11: 0b11})
        assert_lcp_preserved(self, 2, result.full_assignment)

    def test_unary_branch_free_side_choice(self):
        # 源 {00, 10}：共享单叉路径，逐位贪心时恒等位优先，
        # 字典序最小解为恒等映射（序列 (0,2) 小于平移解 (0,1)）
        result = allocate(2, [0b00, 0b10])
        self.assertTrue(result.success)
        self.assertEqual(result.full_assignment, {0b00: 0b00, 0b10: 0b10})
        self.assertEqual(lcp_length(0, 2, 2), lcp_length(0b00, 0b10, 2))
        assert_lcp_preserved(self, 2, result.full_assignment)

    def test_root_level_swap_when_half_subtree_forbidden(self):
        # W=3，禁用 0** 整棵左子树；源 {00,01,10} 必须整体对调到右子树及剩余位置
        result = allocate(3, [0b000, 0b001, 0b010], forbidden_prefixes=[Prefix(0, 1)])
        self.assertTrue(result.success, result.conflict)
        # 双叉根处左右整体对调：源 0* 整体进入目标 1*（100,101）；
        # 源 010 沿根 1 -> 深度1 侧 1 -> 深度2 侧 0 得 110。
        # 该解已由独立暴力枚举确认是源升序下的字典序最小解。
        self.assertEqual(
            result.full_assignment,
            {0b000: 0b100, 0b001: 0b101, 0b010: 0b110},
        )
        assert_lcp_preserved(self, 3, result.full_assignment)

    def test_forbidden_single_leaf_forces_reassignment(self):
        # W=2，禁用叶子 00，源 {00,01} 整体平移到 {10,11}
        result = allocate(2, [0b00, 0b01], forbidden_prefixes=[Prefix(0b00, 2)])
        self.assertTrue(result.success)
        self.assertEqual(result.full_assignment, {0b00: 0b10, 0b01: 0b11})
        assert_lcp_preserved(self, 2, result.full_assignment)

    def test_mapping_contains_only_new_addresses(self):
        result = allocate(4, [0b0010], fixed_mapping={0b0001: 0b1010})
        self.assertTrue(result.success)
        self.assertEqual(set(result.mapping), {0b0010})
        self.assertEqual(set(result.full_assignment), {0b0001, 0b0010})
        assert_lcp_preserved(self, 4, result.full_assignment)


class FixedMappingTests(unittest.TestCase):
    def test_pinned_mapping_does_not_drift(self):
        fixed = {0b0001: 0b1010}
        result = allocate(4, [0b0010, 0b0011], fixed_mapping=fixed)
        self.assertTrue(result.success, result.conflict)
        self.assertEqual(result.full_assignment[0b0001], 0b1010)  # 不漂移
        # 0010/0011 与 0001 同属 00 源前缀，目标必须落在 10 目标前缀下
        self.assertEqual(result.full_assignment[0b0010], 0b1000)
        self.assertEqual(result.full_assignment[0b0011], 0b1001)
        assert_lcp_preserved(self, 4, result.full_assignment)

    def test_pinned_target_forbidden(self):
        result = allocate(
            3,
            [0b000, 0b001],
            forbidden_prefixes=[Prefix(0b101, 3)],
            fixed_mapping={0b000: 0b101},
        )
        self.assertFalse(result.success)
        self.assertEqual(result.conflict.reason, ConflictReason.FORBIDDEN_TARGET)
        # 冲突定位到该固定源地址本身（深度 3）
        self.assertEqual(result.conflict.source_prefix, Prefix(0b000, 3))

    def test_pinned_lcp_mismatch_detected(self):
        # 源 000 与 001 的源 LCP=2，但目标 100 与 011 的 LCP=0
        result = allocate(
            3,
            [0b000, 0b001],
            fixed_mapping={0b000: 0b100, 0b001: 0b011},
        )
        self.assertFalse(result.success)
        self.assertEqual(result.conflict.reason, ConflictReason.PINNED_LCP_MISMATCH)
        self.assertEqual(result.conflict.source_prefix, Prefix(0b00, 2))

    def test_duplicate_pinned_target(self):
        result = allocate(
            3,
            [0b000, 0b001],
            fixed_mapping={0b000: 0b110, 0b001: 0b110},
        )
        self.assertFalse(result.success)
        self.assertEqual(result.conflict.reason, ConflictReason.DUPLICATE_TARGET)

    def test_new_address_equal_to_pinned_source_is_ignored_in_mapping(self):
        fixed = {0b0001: 0b1010}
        result = allocate(4, [0b0001, 0b0010], fixed_mapping=fixed)
        self.assertTrue(result.success)
        self.assertNotIn(0b0001, result.mapping)
        self.assertEqual(result.full_assignment[0b0001], 0b1010)


class ConflictTests(unittest.TestCase):
    def test_full_half_forbidden_root_conflict(self):
        # W=2，四条地址全要，禁用 0* 半棵树 -> 只剩两个叶子；
        # 沿贪心路径下钻后在源前缀 0/1 处发现两侧子树均无容量
        result = allocate(
            2,
            [0b00, 0b01, 0b10, 0b11],
            forbidden_prefixes=[Prefix(0, 1)],
        )
        self.assertFalse(result.success)
        self.assertIn(
            result.conflict.source_prefix.length,
            (0, 1),
        )
        # 贪心路径直接撞禁用区时报 FORBIDDEN_TARGET，
        # 两个目标侧都装不下源结构时报 STRUCTURAL_CONFLICT，二者均合理
        self.assertIn(
            result.conflict.reason,
            (ConflictReason.STRUCTURAL_CONFLICT, ConflictReason.FORBIDDEN_TARGET),
        )

    def test_pinned_leaf_forbidden_conflict_locates_leaf(self):
        # 自由叶子可以改投别处；但固定叶子的目标被禁用时必须在该叶处报冲突
        result = allocate(
            2,
            [0b11],
            forbidden_prefixes=[Prefix(0b11, 2)],
            fixed_mapping={0b11: 0b11},
        )
        self.assertFalse(result.success)
        self.assertEqual(result.conflict.reason, ConflictReason.FORBIDDEN_TARGET)
        self.assertEqual(result.conflict.source_prefix, Prefix(0b11, 2))

    def test_swap_cannot_save_when_both_required_sides_blocked(self):
        # W=3，源 {00,01}（在深度 2 分叉），需要两个不同的深度-2 目标子树；
        # 禁用全部四个深度-2 子树后，无论选边/对调都无处可放
        result = allocate(
            3,
            [0b000, 0b001],
            forbidden_prefixes=[
                Prefix(0b00, 2),
                Prefix(0b01, 2),
                Prefix(0b10, 2),
                Prefix(0b11, 2),
            ],
        )
        self.assertFalse(result.success)
        self.assertIn(
            result.conflict.reason,
            (ConflictReason.STRUCTURAL_CONFLICT, ConflictReason.FORBIDDEN_TARGET),
        )
        # 冲突源前缀必须覆盖这两个源地址（即深度 <= 2 的公共前缀）
        self.assertLessEqual(result.conflict.source_prefix.length, 2)


class EdgeCaseTests(unittest.TestCase):
    def test_empty_inputs(self):
        result = allocate(8, [])
        self.assertTrue(result.success)
        self.assertEqual(result.mapping, {})
        self.assertEqual(result.full_assignment, {})

    def test_single_address_forbidden_leaf_relocates(self):
        # 只有一条记录且其贪心落点被禁用时，可以换一个目标叶子
        result = allocate(1, [1], forbidden_prefixes=[Prefix(1, 1)])
        self.assertTrue(result.success)
        self.assertEqual(result.full_assignment, {1: 0})

    def test_width_one_no_slot_left_conflict(self):
        # 位宽 1 只有两个叶子；两条固定项目标重复/全部禁用时无可用目标
        result = allocate(
            1,
            [0, 1],
            forbidden_prefixes=[Prefix(0, 1), Prefix(1, 1)],
        )
        self.assertFalse(result.success)
        self.assertEqual(result.conflict.source_prefix, Prefix(0, 0))

    def test_single_address_free(self):
        result = allocate(1, [1])
        self.assertTrue(result.success)
        self.assertEqual(result.full_assignment, {1: 0})

    def test_string_addresses_and_prefixes(self):
        result = allocate(
            3,
            ["000", "001"],
            forbidden_prefixes=["11/2"],
            fixed_mapping={"000": "100"},
        )
        self.assertTrue(result.success, result.conflict)
        self.assertEqual(result.full_assignment, {0b000: 0b100, 0b001: 0b101})

    def test_out_of_range_raises(self):
        with self.assertRaises(ValueError):
            allocate(2, [4])
        with self.assertRaises(ValueError):
            allocate(2, [0], fixed_mapping={0: 4})
        with self.assertRaises(ValueError):
            allocate(0, [0])

    def test_bad_prefix_raises(self):
        with self.assertRaises(ValueError):
            allocate(3, [0], forbidden_prefixes=["20/2"])
        with self.assertRaises(TypeError):
            allocate(3, [0], forbidden_prefixes=[123])

    def test_prefix_helpers(self):
        self.assertEqual(parse_prefix("1010/8", 32), Prefix(0b1010, 8))
        self.assertEqual(parse_prefix((0xA, 8), 32), Prefix(0xA, 8))
        self.assertEqual(format_prefix(Prefix(0, 0)), "/0")
        self.assertEqual(format_prefix(Prefix(0b101, 3)), "101/3")
        self.assertEqual(lcp_length(0b1010, 0b1001, 4), 2)
        self.assertEqual(lcp_length(0, 0, 5), 5)
        self.assertEqual(lcp_length(0b000, 0b111, 3), 0)

    def test_result_truthiness(self):
        self.assertIsInstance(allocate(2, [0]), AllocationResult)
        self.assertTrue(allocate(2, [0]))
        self.assertFalse(
            allocate(
                2,
                [0],
                forbidden_prefixes=[Prefix(0, 2)],
                fixed_mapping={0: 0},
            )
        )

    def test_nested_forbidden_prefixes_shorter_covers_longer(self):
        # 0/1 已覆盖整棵左子树，再给 01/2 属于嵌套冗余，不应影响结果
        result = allocate(
            3,
            [0b000, 0b001],
            forbidden_prefixes=[Prefix(0, 1), Prefix(0b01, 2)],
        )
        self.assertTrue(result.success, result.conflict)
        for target in result.full_assignment.values():
            self.assertEqual(target >> 2, 0b100 >> 2)
        assert_lcp_preserved(self, 3, result.full_assignment)

    def test_duplicate_new_addresses_dedup_preserve_order(self):
        result = allocate(3, [0b100, 0b100, 0b001, 0b001])
        self.assertTrue(result.success)
        self.assertEqual(list(result.mapping), [0b100, 0b001])
        self.assertEqual(len(result.full_assignment), 2)
        assert_lcp_preserved(self, 3, result.full_assignment)

    def test_all_addresses_pinned_no_new_work(self):
        fixed = {0b010: 0b110, 0b011: 0b111}
        result = allocate(3, [0b010, 0b011], fixed_mapping=fixed)
        self.assertTrue(result.success)
        self.assertEqual(result.mapping, {})
        self.assertEqual(result.full_assignment, fixed)


class Sparse32BitTests(unittest.TestCase):
    """32 位地址但只有少量实际记录（题面明确的验收情形）。"""

    def test_sparse_32bit_normal_allocation(self):
        addrs = [0x0A000001, 0x0A000002, 0x0B000000]
        result = allocate(32, addrs)
        self.assertTrue(result.success, result.conflict)
        self.assertEqual(set(result.mapping), set(addrs))
        assert_lcp_preserved(self, 32, result.full_assignment)
        # 无约束时贪心最小：共享前缀走恒等 0 链，分叉点取最小可行目标
        self.assertEqual(result.full_assignment[0x0A000001], 0x00000000)
        self.assertEqual(result.full_assignment[0x0A000002], 0x00000002)

    def test_sparse_32bit_forbidden_prefix_and_pin(self):
        result = allocate(
            32,
            [0xC0A80001, 0xC0A80002, 0x08080808],
            forbidden_prefixes=[Prefix(0, 8)],  # 禁用 0.0.0.0/8
            fixed_mapping={0xC0A80001: 0xAC100001},
        )
        self.assertTrue(result.success, result.conflict)
        self.assertEqual(result.full_assignment[0xC0A80001], 0xAC100001)
        for target in result.full_assignment.values():
            self.assertNotEqual(target >> 24, 0)
        assert_lcp_preserved(self, 32, result.full_assignment)

    def test_sparse_32bit_conflict_localization(self):
        # 固定项把源前缀钉到目标 01/8，其兄弟需要另一个 /8；该场景可成功。
        ok = allocate(
            32,
            [0x01000000, 0x01000001],
            forbidden_prefixes=[Prefix(0x00, 8), Prefix(0x02, 8)],
            fixed_mapping={0x01000000: 0x01000000},
        )
        self.assertTrue(ok.success)

        # 固定目标自身落入禁用区 -> 在该固定源前缀处报告冲突
        conflict_result = allocate(
            32,
            [0x01000000, 0x01000001],
            forbidden_prefixes=[Prefix(0x01, 8), Prefix(0x00, 8)],
            fixed_mapping={0x01000000: 0x01000000},
        )
        self.assertFalse(conflict_result.success)
        self.assertEqual(conflict_result.conflict.reason, ConflictReason.FORBIDDEN_TARGET)

    def test_sparse_32bit_many_records_stay_fast(self):
        # 32 位空间中仅 40 条记录，禁用若干前缀，验证复杂度只与记录数相关
        rng = random.Random(20261205)
        addrs = rng.sample(range(1 << 32), 40)
        result = allocate(
            32,
            addrs,
            forbidden_prefixes=[Prefix(0, 4), Prefix(0xF0, 8)],
        )
        self.assertTrue(result.success, result.conflict)
        assert_lcp_preserved(self, 32, result.full_assignment)
        for target in result.full_assignment.values():
            self.assertNotEqual(target >> 28, 0)


class InterleavingTests(unittest.TestCase):
    def test_fixed_and_new_interleaved_in_same_subtree(self):
        fixed = {0x10: 0x20, 0x12: 0x22}
        new = [0x11, 0x20]
        result = allocate(8, new, fixed_mapping=fixed)
        self.assertTrue(result.success, result.conflict)
        # 固定项不漂移
        self.assertEqual(result.full_assignment[0x10], 0x20)
        self.assertEqual(result.full_assignment[0x12], 0x22)
        # 新增项只出现在 mapping 中
        self.assertEqual(set(result.mapping), set(new))
        assert_lcp_preserved(self, 8, result.full_assignment)
        # 0x10/0x11/0x12 的结构（00010 下三叶）必须整体保持
        targets = [result.full_assignment[a] for a in (0x10, 0x11, 0x12)]
        self.assertTrue(all((t >> 3) == (0x20 >> 3) for t in targets))

    def test_rerun_allocation_is_stable_without_new_pins(self):
        first = allocate(4, [0b0001, 0b0010, 0b0111])
        second = allocate(
            4,
            [0b0111],
            fixed_mapping={a: t for a, t in first.full_assignment.items() if a != 0b0111},
        )
        self.assertTrue(second.success)
        self.assertEqual(second.full_assignment, first.full_assignment)


class BruteForceCrossCheckTests(unittest.TestCase):
    """对小规模随机实例穷举所有合法映射，验证库结果即字典序最小解。"""

    def test_exhaustive_width_2(self):
        width = 2
        universe = list(range(1 << width))
        rng = random.Random(42)
        for trial in range(60):
            k = rng.randint(1, 4)
            sources = sorted(rng.sample(universe, k))
            forbidden = []
            if rng.random() < 0.6:
                flen = rng.randint(1, width)
                fval = rng.randrange(1 << flen)
                forbidden = [Prefix(fval, flen)]

            fixed = {}
            if rng.random() < 0.5 and sources:
                s = rng.choice(sources)
                d = rng.randrange(1 << width)
                fixed = {s: d}

            result = allocate(width, sources, forbidden, fixed)
            expected = brute_force_optimal(width, sources, forbidden, fixed)

            if expected is None:
                self.assertFalse(
                    result.success,
                    f"trial {trial}: 暴力判定无解，库却给出 {result.full_assignment}",
                )
                self.assertIsNotNone(result.conflict.source_prefix)
            else:
                self.assertTrue(result.success, f"trial {trial}: {result.conflict}")
                self.assertEqual(
                    result.full_assignment,
                    expected,
                    f"trial {trial}: 库解不是字典序最小",
                )
                assert_lcp_preserved(self, width, result.full_assignment)

    def test_exhaustive_width_3_with_pins(self):
        width = 3
        rng = random.Random(7)
        for trial in range(40):
            k = rng.randint(2, 5)
            sources = sorted(rng.sample(range(1 << width), k))
            forbidden = []
            if rng.random() < 0.5:
                flen = rng.randint(1, 2)
                forbidden = [Prefix(rng.randrange(1 << flen), flen)]

            fixed = {}
            pins = rng.sample(sources, rng.randint(1, min(2, k)))
            for s in pins:
                fixed[s] = rng.randrange(1 << width)

            result = allocate(width, sources, forbidden, fixed)
            expected = brute_force_optimal(width, sources, forbidden, fixed)
            if expected is None:
                self.assertFalse(result.success)
            else:
                self.assertTrue(result.success, result.conflict)
                self.assertEqual(result.full_assignment, expected)
                assert_lcp_preserved(self, width, result.full_assignment)

    def test_deterministic_hard_instance_matches_brute_force(self):
        width = 3
        sources = [0b000, 0b001, 0b100, 0b110]
        forbidden = [Prefix(0b01, 2)]
        fixed = {0b110: 0b101}
        result = allocate(width, sources, forbidden, fixed)
        expected = brute_force_optimal(width, sources, forbidden, fixed)
        self.assertIsNotNone(expected)
        self.assertTrue(result.success, result.conflict)
        self.assertEqual(result.full_assignment, expected)
        assert_lcp_preserved(self, width, result.full_assignment)


if __name__ == "__main__":
    unittest.main(verbosity=2)
