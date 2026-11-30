"""分块与参数落位测试：HFA、混合结构、整组落栈/拆分、隐藏返回指针。"""

import unittest

from framebridge.abi import INT, FLT, north_abi, south_abi
from framebridge.abi import (
    ABI,
    SPILL_SPLIT,
    VAR_FP_AS_IS,
    VAR_REGS_ALLOWED,
)
from framebridge.allocate import (
    Part,
    REG,
    STACK,
    allocate,
    classify_parts,
    needs_sret,
    promote_type,
)
from framebridge.signature import Signature
from framebridge.types import (
    i8,
    i32,
    i64,
    f32,
    f64,
    Array,
    Struct,
)

NORTH = north_abi()
SOUTH = south_abi()


class TestClassifyParts(unittest.TestCase):
    def test_scalars(self):
        self.assertEqual(classify_parts(i64, NORTH), [Part(INT, 0, 8, False)])
        self.assertEqual(classify_parts(f64, NORTH), [Part(FLT, 0, 8, True)])

    def test_hfa_one_float_slot_per_leaf(self):
        hfa4 = Struct("V4", [("a", f32), ("b", f32), ("c", f32), ("d", f32)])
        parts = classify_parts(hfa4, NORTH)
        self.assertEqual(len(parts), 4)
        self.assertTrue(all(p.group == FLT and p.hfa for p in parts))
        self.assertEqual([p.offset for p in parts], [0, 4, 8, 12])

    def test_hfa_exceeding_max_becomes_block_slicing(self):
        hfa3 = Struct("V3", [("a", f32), ("b", f32), ("c", f32)])  # 12 字节
        # 南端 hfa_max=2 -> 退化为 8 字节切块
        parts = classify_parts(hfa3, SOUTH)
        self.assertFalse(any(p.hfa for p in parts))
        self.assertEqual([(p.group, p.offset, p.size) for p in parts],
                         [(FLT, 0, 8), (FLT, 8, 4)])

    def test_mixed_struct_blocks_follow_slot_boundaries(self):
        s = Struct("M", [("a", i64), ("b", f64), ("c", i32)])  # 24 字节
        parts = classify_parts(s, NORTH)
        self.assertEqual(
            [(p.group, p.offset, p.size) for p in parts],
            [(INT, 0, 8), (FLT, 8, 8), (INT, 16, 8)],
        )

    def test_mixed_bytes_in_one_block_go_integer_group(self):
        # i32@0 + f32@4 挤进同一个 8 字节块 -> 混合块归整数组
        s = Struct("Tight", [("a", i32), ("b", f32)])
        parts = classify_parts(s, NORTH)
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0].group, INT)
        self.assertFalse(parts[0].hfa)

    def test_integer_array_blocks(self):
        arr = Array(i32, 4)  # 16 字节 -> 两个整数块
        parts = classify_parts(arr, NORTH)
        self.assertEqual([(p.group, p.size) for p in parts],
                         [(INT, 8), (INT, 8)])


class TestSretAndSlotShortage(unittest.TestCase):
    def test_large_return_needs_sret(self):
        big_north = Struct("BigN", [("a", i64), ("b", i64), ("c", i64)])
        self.assertTrue(needs_sret(big_north, NORTH))   # 24 > 16
        small = Struct("Small", [("a", i64), ("b", i64)])
        self.assertFalse(needs_sret(small, NORTH))      # 16 <= 16

        big_south = Struct("BigS", [("a", i64), ("b", i64)])
        self.assertTrue(needs_sret(big_south, SOUTH))   # 16 > 12

    def test_sret_takes_first_int_slot_north(self):
        rtype = Struct("R", [("a", i64), ("b", i64), ("c", i64)])
        sig = Signature([i64] * 8, return_type=rtype)
        plan = allocate(sig, NORTH)
        # 隐藏指针占整数槽 0，实参只剩 7 槽 -> 前 7 个进寄存器，第 8 个整组落栈
        self.assertEqual(plan.sret_loc.kind, REG)
        self.assertEqual((plan.sret_loc.group, plan.sret_loc.index), (INT, 0))
        self.assertEqual(
            [e.locs[0].kind for e in plan.entries],
            [REG] * 7 + [STACK],
        )
        self.assertTrue(plan.entries[7].on_stack_only)
        self.assertEqual(plan.stack_size, 8)
        # 对照：没有 sret 时 8 个 i64 恰好全进寄存器
        plan2 = allocate(Signature([i64] * 8), NORTH)
        self.assertIsNone(plan2.sret_loc)
        self.assertFalse(any(e.on_stack_only for e in plan2.entries))

    def test_sret_with_split_policy_south(self):
        rtype = Struct("R", [("a", i64), ("b", i64)])  # 16 > 12 -> sret
        sig = Signature([i64] * 6, return_type=rtype)
        plan = allocate(sig, SOUTH)
        self.assertEqual(plan.sret_loc.kind, REG)
        self.assertEqual(plan.sret_loc.index, 0)
        # 6 个实参只有 5 个整数槽（1..5），最后一个拆分落栈
        reg_locs = [e.locs[0] for e in plan.entries[:5]]
        self.assertTrue(all(loc.kind == REG and loc.index == i + 1
                            for i, loc in enumerate(reg_locs)))
        last = plan.entries[5].locs[0]
        self.assertEqual(last.kind, STACK)
        self.assertEqual(last.index, 0)
        self.assertEqual(plan.stack_size, 8)


class TestSpillPolicies(unittest.TestCase):
    def test_all_or_nothing_spills_whole_hfa(self):
        hfa4 = Struct("V4", [(c, f32) for c in "abcd"])
        # 北端 8 个浮点槽：前两个 HFA 各占 4 槽，第三个整体落栈
        sig = Signature([hfa4, hfa4, hfa4])
        plan = allocate(sig, NORTH)
        self.assertEqual(
            [loc.kind for loc in plan.entries[0].locs], [REG] * 4
        )
        self.assertEqual(
            [loc.kind for loc in plan.entries[1].locs], [REG] * 4
        )
        third = plan.entries[2]
        self.assertTrue(third.on_stack_only)
        self.assertEqual([loc.index for loc in third.locs], [0, 8, 16, 24])
        self.assertEqual(plan.stack_size, 32)

    def test_all_or_nothing_spills_whole_mixed_struct(self):
        s = Struct("M", [("a", i64), ("b", f64), ("c", i32)])
        sig = Signature([i64] * 8 + [s])
        plan = allocate(sig, NORTH)
        # 整数槽被前 8 个 i64 耗尽，混合结构整组落栈（含它的浮点块）
        entry = plan.entries[8]
        self.assertTrue(entry.on_stack_only)
        self.assertEqual([loc.index for loc in entry.locs], [0, 8, 16])
        self.assertEqual(plan.stack_size, 24)

    def test_split_policy_keeps_float_block_when_int_exhausted(self):
        s = Struct("M", [("a", i64), ("b", f64), ("c", i32)])
        sig = Signature([i64] * 6 + [s])  # 南端只有 6 个整数槽
        plan = allocate(sig, SOUTH)
        entry = plan.entries[6]
        kinds = [(loc.kind, loc.group) for loc in entry.locs]
        self.assertEqual(kinds, [(STACK, None), (REG, FLT), (STACK, None)])
        # 浮点块仍拿到第一个浮点槽
        self.assertEqual(entry.locs[1].index, 0)
        self.assertEqual([loc.index for loc in entry.locs if loc.kind == STACK],
                         [0, 8])
        self.assertEqual(plan.stack_size, 16)

    def test_split_policy_hfa_needs_contiguous_slots(self):
        hfa2 = Struct("V2", [("x", f32), ("y", f32)])
        # 南端 6 浮点槽，hfa_max=2：先占 5 槽，再让 HFA 因不足 2 连续槽整体落栈
        sig = Signature([f64] * 5 + [hfa2])
        plan = allocate(sig, SOUTH)
        hfa_entry = plan.entries[5]
        self.assertTrue(hfa_entry.on_stack_only)
        self.assertEqual(plan.entries[0].locs[0].index, 0)
        self.assertEqual(plan.entries[4].locs[0].index, 4)

    def test_interleaved_int_float_advance_independently(self):
        s = Struct("M", [("a", i64), ("b", f64), ("c", i32)])
        sig = Signature([i32, s, f64])
        plan = allocate(sig, NORTH)
        # i32 -> int0；混合结构 -> int1, fp0, int2；f64 -> fp1
        self.assertEqual(plan.entries[0].locs[0], _reg(INT, 0, 4))
        mixed = plan.entries[1].locs
        self.assertEqual([(l.group, l.index) for l in mixed],
                         [(INT, 1), (FLT, 0), (INT, 2)])
        self.assertEqual(plan.entries[2].locs[0], _reg(FLT, 1, 8))


class TestPromotion(unittest.TestCase):
    def test_narrow_int_promoted_only_for_variadic(self):
        self.assertEqual(promote_type(i8, NORTH, False), i8)
        promoted = promote_type(i8, NORTH, True)
        self.assertEqual((promoted.width, promoted.signed), (4, True))

    def test_float32_promoted_to_float64_variadic(self):
        promoted = promote_type(f32, NORTH, True)
        self.assertEqual(promoted.width, 8)
        self.assertEqual(promote_type(f32, NORTH, False), f32)

    def test_aggregate_not_promoted(self):
        arr = Array(i8, 3)
        self.assertEqual(promote_type(arr, NORTH, True), arr)


class TestNarrowAbiEdges(unittest.TestCase):
    """自定义窄 ABI 上的边界：sret 抢槽后实参全部落栈。"""

    def _tiny_abi(self, int_regs):
        return ABI(
            name=f"tiny{int_regs}",
            endian="little",
            int_regs=int_regs,
            float_regs=2,
            slot_size=8,
            spill_policy=SPILL_SPLIT,
            hfa_max=2,
            large_return_size=8,
            variadic_promote_int=False,
            variadic_promote_float=VAR_FP_AS_IS,
            variadic_reg_usage=VAR_REGS_ALLOWED,
            rsa_enabled=False,
            rsa_int_size=0,
            rsa_float_size=0,
        )

    def test_sret_consumes_only_slot_then_all_args_spill(self):
        rtype = Struct("R", [("a", i64), ("b", i64)])  # 16 > 8 -> sret
        sig = Signature([i64, i64], return_type=rtype)
        plan = allocate(sig, self._tiny_abi(1))
        self.assertEqual(plan.sret_loc.kind, REG)
        self.assertEqual(plan.sret_loc.index, 0)
        self.assertTrue(all(e.on_stack_only for e in plan.entries))
        self.assertEqual(plan.stack_size, 16)

    def test_two_slot_abi_mixes_sret_reg_and_stack(self):
        rtype = Struct("R", [("a", i64), ("b", i64)])
        sig = Signature([i64, i64], return_type=rtype)
        plan = allocate(sig, self._tiny_abi(2))
        self.assertEqual(plan.sret_loc.index, 0)
        self.assertEqual(plan.entries[0].locs[0].kind, REG)
        self.assertEqual(plan.entries[0].locs[0].index, 1)
        self.assertTrue(plan.entries[1].on_stack_only)


def _reg(group, index, size):
    from framebridge.allocate import Loc
    return Loc.reg(group, index, size)


if __name__ == "__main__":
    unittest.main()
