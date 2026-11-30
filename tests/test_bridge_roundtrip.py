"""端到端往返桥接测试。

重点覆盖题面要求的场景：

* 寄存器只差一槽与隐藏返回地址同时出现的签名，往返核对所有字段；
* HFA 与混合结构在两套 ABI 上的不同落位；
* 大返回值经隐藏指针缓冲区的回程映射；
* 变参提升与 RSA 在两端的差异；
* 填充字节不参与值比较、具名字段完整保留；
* 字节序差异下的逐字段核对。
"""

import math
import struct
import unittest

from framebridge.abi import INT, FLT, north_abi, south_abi
from framebridge.allocate import REG, STACK, needs_sret
from framebridge.bridge import Bridge
from framebridge.encode import (
    decode_return,
    encode_return,
    equal_values,
)
from framebridge.signature import Signature, Param
from framebridge.types import (
    i8,
    i16,
    i32,
    i64,
    u8,
    u16,
    u32,
    u64,
    f32,
    f64,
    Array,
    Struct,
)

NORTH = north_abi()
SOUTH = south_abi()


def make_values(t):
    """生成覆盖全部具名字段的确定性测试值。"""
    from framebridge.types import Int, Float, Array as Arr, Struct as St
    if isinstance(t, Int):
        lo, _ = _int_bounds(t)
        return lo + 17
    if isinstance(t, Float):
        return 2.5 if t.width == 4 else math.pi
    if isinstance(t, Arr):
        return [make_values(t.element) for _ in range(t.count)]
    if isinstance(t, St):
        return {f.name: make_values(f.type) for f in t.fields}
    raise TypeError(t)


def _int_bounds(t):
    if t.signed:
        b = 1 << (8 * t.width - 1)
        return -b, b - 1
    return 0, (1 << (8 * t.width)) - 1


class TestSimpleRoundTrip(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge(NORTH, SOUTH)

    def test_scalars_both_directions(self):
        sig = Signature([i32, i64, u8, f64], return_type=i64)
        values = [-(2**30), -(2**62), 200, -2.75]
        result = self.bridge.round_trip(sig, values, callee=lambda args: args[1] + 1)
        self.assertEqual(result.return_value, values[1] + 1)
        self.assertEqual(result.logical_args, values)

    def test_south_to_north_direction(self):
        bridge = Bridge(SOUTH, NORTH)
        sig = Signature([i32, f32], return_type=f64)
        result = bridge.round_trip(sig, [123, 1.5], callee=lambda args: 4.0)
        self.assertEqual(result.return_value, 4.0)

    def test_void_return(self):
        sig = Signature([i64])
        result = self.bridge.round_trip(sig, [42])
        self.assertIsNone(result.return_value)
        with self.assertRaises(ValueError):
            encode_return(sig.return_type, 1, NORTH, result.source_frame)


class TestHFARoundTrip(unittest.TestCase):
    def setUp(self):
        self.hfa4 = Struct("V4", [(c, f32) for c in "xyzw"])
        self.bridge = Bridge(NORTH, SOUTH)

    def test_hfa_registers_north_vs_blocks_south(self):
        sig = Signature([self.hfa4])
        values = [{"x": 1.0, "y": -2.0, "z": 3.25, "w": -0.5}]
        sp, sf = self.bridge.build_source_frame(sig, values)
        # 北端：4 个连续浮点寄存器槽
        north_entry = sp.entries[0]
        self.assertTrue(all(loc.kind == REG and loc.group == FLT
                            for loc in north_entry.locs))
        logical, tp, tf = self.bridge.translate(sig, sf)
        # 南端 hfa_max=2：12+ 字节结构退化为块切分，8+4 两个浮点块
        south_entry = tp.entries[0]
        self.assertFalse(any(p.hfa for p in south_entry.parts))
        self.assertTrue(all(loc.kind == REG and loc.group == FLT
                            for loc in south_entry.locs))
        self.assertEqual(len(south_entry.locs), 2)
        # 逻辑值逐字段一致
        self.assertTrue(equal_values(self.hfa4, logical[0], values[0]))

    def test_hfa_spill_on_south_then_recover(self):
        # 6 个 f64 占满南端浮点槽，再传 HFA -> 南端 HFA 整体落栈
        hfa2 = Struct("V2", [("a", f32), ("b", f32)])
        sig = Signature([f64] * 6 + [hfa2])
        values = [0.5 * (i + 1) for i in range(6)] + [{"a": 9.5, "b": -1.25}]
        result = self.bridge.round_trip(sig, values)
        self.assertTrue(result.target_plan.entries[6].on_stack_only)
        # 北端寄存器充足，走寄存器
        self.assertFalse(result.source_plan.entries[6].on_stack_only)
        self.assertEqual(result.logical_args, values)

    def test_hfa_array_roundtrip(self):
        arr = Array(f32, 4)
        sig = Signature([arr, i64])
        values = [[1.25, 2.5, -3.75, 0.0], 777]
        result = self.bridge.round_trip(sig, values)
        for t, a, b in zip([arr, i64], values, result.logical_args):
            self.assertTrue(equal_values(t, a, b))


class TestMixedStructRoundTrip(unittest.TestCase):
    def setUp(self):
        # 24 字节：i64 / f64 / i32 + 4 尾填充
        self.mixed = Struct("Mixed", [("a", i64), ("b", f64), ("c", i32)])
        self.bridge = Bridge(NORTH, SOUTH)

    def test_split_differs_between_abis(self):
        sig = Signature([i64] * 6 + [self.mixed])
        values = [100 + i for i in range(6)] + [
            {"a": -(2**60), "b": math.e, "c": 123456}
        ]
        result = self.bridge.round_trip(sig, values)
        north_entry = result.source_plan.entries[6]
        south_entry = result.target_plan.entries[6]
        # 北端 8 槽只用掉 6 个整数槽，剩余槽位够放整个混合结构 -> 整体进寄存器
        self.assertFalse(north_entry.on_stack_only)
        self.assertEqual(
            [(loc.kind, loc.group) for loc in north_entry.locs],
            [(REG, INT), (REG, FLT), (REG, INT)],
        )
        # 南端只有 6 整数槽，已被 6 个 i64 占满 -> 拆分：
        # 两个整数块落栈，浮点块仍进浮点寄存器
        kinds = [(loc.kind, loc.group) for loc in south_entry.locs]
        self.assertEqual(kinds, [(STACK, None), (REG, FLT), (STACK, None)])
        self.assertTrue(equal_values(self.mixed,
                                     result.logical_args[6], values[6]))

    def test_all_or_nothing_spills_when_registers_exhausted(self):
        # 8 个 i64 耗尽北端整数槽，混合结构整组落栈（含它的浮点块）
        sig = Signature([i64] * 8 + [self.mixed])
        values = [i + 1 for i in range(8)] + [
            {"a": 7, "b": 0.5, "c": 11}
        ]
        result = self.bridge.round_trip(sig, values)
        north_entry = result.source_plan.entries[8]
        self.assertTrue(north_entry.on_stack_only)
        self.assertTrue(all(loc.group is None for loc in north_entry.locs))
        self.assertTrue(equal_values(self.mixed,
                                     result.logical_args[8], values[8]))

    def test_padding_garbage_still_compares_equal(self):
        sig = Signature([self.mixed])
        values = [{"a": 5, "b": 1.0, "c": 9}]
        plan, frame = self.bridge.build_source_frame(sig, values)
        # 污染北端栈/寄存器里结构体尾部 4 个填充字节所在块的高位
        entry = plan.entries[0]
        last_loc = entry.locs[-1]
        slot = frame.int_regs[last_loc.index] if last_loc.kind == REG else None
        self.assertIsNotNone(slot)
        slot[4:8] = b"\xDE\xAD\xBE\xEF"
        logical, _, _ = self.bridge.translate(sig, frame)
        self.assertTrue(equal_values(self.mixed, logical[0], values[0]))
        # 具名字段 c 没有被污染影响
        self.assertEqual(logical[0]["c"], 9)

    def test_nested_struct_all_fields_roundtrip(self):
        inner = Struct("Inner", [("k", u32), ("v", i16)])  # 8 字节
        outer = Struct("Outer", [
            ("tag", i8),
            ("inner", inner),
            ("scale", f64),
            ("ids", Array(i32, 3)),
        ])
        values = [{
            "tag": 31,
            "inner": {"k": 0xDEADBEEF, "v": -1234},
            "scale": -math.tau,
            "ids": [11, -22, 33],
        }]
        result = self.bridge.round_trip(Signature([outer]), values)
        self.assertTrue(equal_values(outer, result.logical_args[0], values[0]))
        self.assertEqual(result.logical_args[0]["inner"]["v"], -1234)


class TestOneSlotShortWithSret(unittest.TestCase):
    """题面点名场景：只差一槽与隐藏返回地址同时出现，往返核对所有字段。"""

    def setUp(self):
        # 北端 8 整数槽；24 字节返回值触发 sret，先吃掉整数槽 0，
        # 8 个 i64 实参只剩 7 槽 —— 前 7 个进寄存器，第 8 个恰好差一槽而整组落栈。
        self.big_return = Struct("BigRet", [("r0", i64), ("r1", i64), ("r2", i64)])
        self.sig = Signature(
            [i64] * 8,
            return_type=self.big_return,
        )
        self.values = [1, 20, 300, 4000, 50000, 600000, -(7**12), -(2**62)]
        self.bridge = Bridge(NORTH, SOUTH)

    def test_north_plan_sret_plus_one_slot_short(self):
        plan = self.bridge.plans(self.sig)[0]
        self.assertIsNotNone(plan.sret_loc)
        self.assertEqual((plan.sret_loc.group, plan.sret_loc.index), (INT, 0))
        # sret 吃掉槽 0，8 个实参只剩 7 槽：前 7 个进寄存器，恰好差一槽的第 8 个落栈
        self.assertEqual(
            [e.locs[0].kind for e in plan.entries],
            [REG] * 7 + [STACK],
        )
        self.assertTrue(plan.entries[7].on_stack_only)
        # 没有 sret 的对照签名，8 个 i64 恰好放满，证明确实只差一槽
        control = self.bridge.plans(Signature([i64] * 8))[0]
        self.assertFalse(any(e.on_stack_only for e in control.entries))

    def test_full_roundtrip_all_fields_and_sret_copy(self):
        def callee(args):
            return {"r0": args[0] + args[1], "r1": args[6], "r2": args[7]}

        result = self.bridge.round_trip(self.sig, self.values, callee=callee)

        # 源帧：sret 在寄存器；目标帧：同样触发 sret（南端阈值 12）
        self.assertIsNotNone(result.source_frame.sret_addr)
        self.assertIsNotNone(result.target_frame.sret_addr)
        self.assertEqual(
            result.source_plan.sret_loc.kind, REG
        )
        # 南端 6 整数槽：sret 占 0 号，5 个实参用 1..5，其余 3 个拆分落栈
        south_entries = result.target_plan.entries
        self.assertEqual(
            [e.locs[0].kind for e in south_entries],
            [REG, REG, REG, REG, REG, STACK, STACK, STACK],
        )

        # 所有逻辑实参逐字段核对
        self.assertEqual(result.logical_args, self.values)

        # 大返回值经两侧各自的隐藏指针缓冲区回程，字段全部保住
        expected = callee(self.values)
        self.assertEqual(result.return_value, expected)
        # 源端按自身 ABI 再解一次仍然一致
        reread = decode_return(
            self.big_return, NORTH, result.source_frame,
            sret_memory=self.bridge._source_sret,
        )
        self.assertEqual(reread, expected)

    def test_sret_buffers_are_independent_between_abis(self):
        result = self.bridge.round_trip(
            self.sig, self.values,
            callee=lambda args: {"r0": 1, "r1": 2, "r2": 3},
        )
        # 两端的 sret 地址空间各自独立，内容都应是同一份逻辑返回值
        src_raw = self.bridge._source_sret.read(
            result.source_frame.sret_addr, self.big_return.size
        )
        tgt_raw = self.bridge._target_sret.read(
            result.target_frame.sret_addr, self.big_return.size
        )
        # 字节序不同 -> 原始字节不同，但逻辑值相同
        self.assertNotEqual(src_raw, tgt_raw)
        from framebridge.encode import deserialize
        self.assertEqual(deserialize(self.big_return, src_raw, NORTH),
                         deserialize(self.big_return, tgt_raw, SOUTH))


class TestReturnRegisterRemap(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge(NORTH, SOUTH)

    def test_small_struct_return_reclassified_on_target(self):
        # 16 字节混合返回：北端 <=16 走寄存器，南端 >12 走 sret
        rtype = Struct("Ret", [("a", i64), ("b", f64)])
        self.assertFalse(needs_sret(rtype, NORTH))
        self.assertTrue(needs_sret(rtype, SOUTH))
        bridge = Bridge(NORTH, SOUTH)
        sig = Signature([i32], return_type=rtype)
        result = bridge.round_trip(
            sig, [7], callee=lambda args: {"a": 99, "b": -1.5}
        )
        self.assertEqual(result.return_value, {"a": 99, "b": -1.5})

        # 反向：目标端走寄存器，源端走 sret
        bridge2 = Bridge(SOUTH, NORTH)
        result2 = bridge2.round_trip(
            sig, [7], callee=lambda args: {"a": 99, "b": -1.5}
        )
        self.assertEqual(result2.return_value, {"a": 99, "b": -1.5})

    def test_scalar_return_endianness(self):
        sig = Signature([u64], return_type=u64)
        result = self.bridge.round_trip(
            sig, [0x0102030405060708],
            callee=lambda args: args[0],
        )
        self.assertEqual(result.return_value, 0x0102030405060708)


class TestVariadicRoundTrip(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge(NORTH, SOUTH)

    def test_variadic_full_roundtrip_with_rsa(self):
        params = [Param(i32, False), Param(i64, False),
                  Param(i8, True), Param(f32, True), Param(u64, True)]
        sig = Signature(params, variadic=True)
        values = [12, -99, -42, 6.25, 2**64 - 1]
        result = self.bridge.round_trip(sig, values)

        # 北端变参走寄存器并有 RSA；南端变参整组走栈，RSA 只快照固定部分
        self.assertTrue(result.source_frame.rsa_matches_regs())
        self.assertTrue(result.target_frame.rsa_matches_regs())
        self.assertTrue(all(result.target_plan.entries[i].on_stack_only
                            for i in (2, 3, 4)))
        self.assertEqual(result.logical_args, values)

    def test_promoted_float_keeps_f32_bit_pattern(self):
        params = [Param(f32, True)]
        sig = Signature(params, variadic=True)
        value = [3.1415927]  # 单精度可表示的 pi 近似
        result = self.bridge.round_trip(sig, value)
        self.assertEqual(
            struct.pack("<f", result.logical_args[0]),
            struct.pack("<f", value[0]),
        )


class TestEndiannessAcrossBridge(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge(NORTH, SOUTH)

    def test_big_endian_target_bytes_differ_but_values_match(self):
        sig = Signature([i32, i16], return_type=i32)
        values = [0x0A0B0C0D, -2]
        result = self.bridge.round_trip(sig, values, callee=lambda a: a[0])

        # 北端小端寄存器字节
        north_blob = bytes(result.source_frame.int_regs[0][:4])
        self.assertEqual(north_blob, b"\x0D\x0C\x0B\x0A")
        # 南端大端
        south_blob = bytes(result.target_frame.int_regs[0][:4])
        self.assertEqual(south_blob, b"\x0A\x0B\x0C\x0D")
        self.assertEqual(result.logical_args, values)
        self.assertEqual(result.return_value, 0x0A0B0C0D)

    def test_struct_endianness_preserved_field_by_field(self):
        s = Struct("Pkt", [("head", u16), ("len", u32)])
        sig = Signature([s])
        values = [{"head": 0x1234, "len": 0xCAFEBABE}]
        result = self.bridge.round_trip(sig, values)
        # 南端栈块（整组落栈场景下）按大端写入
        plan, frame = result.target_plan, result.target_frame
        loc0 = plan.entries[0].locs[0]
        raw = frame.stack.read(loc0.index, 8) if loc0.kind == STACK else \
            bytes(frame.int_regs[loc0.index][:8])
        self.assertEqual(raw[0:2], b"\x12\x34")
        self.assertEqual(raw[4:8], b"\xCA\xFE\xBA\xBE")
        self.assertTrue(equal_values(s, result.logical_args[0], values[0]))


class TestStackOnlyArgument(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge(NORTH, SOUTH)

    def test_all_stack_reconstruction(self):
        # 北端 8 个 i64 + 第 9 个实参 -> 整组落栈
        sig = Signature([i64] * 9)
        values = [i + 1 for i in range(9)]
        result = self.bridge.round_trip(sig, values)
        self.assertTrue(result.source_plan.entries[8].on_stack_only)
        self.assertEqual(result.logical_args, values)
        self.assertEqual(result.source_plan.stack_size, 8)


if __name__ == "__main__":
    unittest.main()
