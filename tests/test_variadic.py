"""变参部分测试：标量提升、stack_only 规则、RSA 快照内容。"""

import unittest

from framebridge.abi import INT, FLT
from framebridge.allocate import REG, allocate
from framebridge.encode import decode_frame, encode_frame
from framebridge.signature import Signature, Param
from framebridge.types import i8, i16, i32, i64, u8, f32, f64

NORTH = __import__("framebridge.abi", fromlist=["north_abi"]).north_abi()
SOUTH = __import__("framebridge.abi", fromlist=["south_abi"]).south_abi()


def var_sig(fixed, var_types, return_type=None):
    params = [Param(t, False) for t in fixed] + [Param(t, True) for t in var_types]
    return Signature(params, return_type=return_type, variadic=True)


class TestVariadicAllocation(unittest.TestCase):
    def test_north_variadic_consumes_registers_and_promotes(self):
        sig = var_sig([i32], [i8, f32, i64])
        plan = allocate(sig, NORTH)
        self.assertTrue(plan.rsa_required)
        # 固定 i32 -> int0；提升后的 i32 -> int1；f64 -> fp0；i64 -> int2
        self.assertEqual(
            [(e.eff_type.width, e.locs[0].kind, e.locs[0].group, e.locs[0].index)
             for e in plan.entries],
            [
                (4, REG, INT, 0),
                (4, REG, INT, 1),
                (8, REG, FLT, 0),
                (8, REG, INT, 2),
            ],
        )

    def test_south_variadic_forced_to_stack(self):
        sig = var_sig([i32], [i64, f32])
        plan = allocate(sig, SOUTH)
        fixed, v1, v2 = plan.entries
        self.assertEqual(fixed.locs[0].kind, REG)
        self.assertTrue(v1.on_stack_only and v2.on_stack_only)
        # 提升后的 f32 -> f64，占 8 字节栈块
        self.assertEqual(v1.eff_type.width, 8)
        self.assertEqual(v2.eff_type.width, 8)
        self.assertEqual([loc.index for loc in v1.locs], [0])
        self.assertEqual([loc.index for loc in v2.locs], [8])
        self.assertEqual(plan.stack_size, 16)

    def test_rsa_snapshot_matches_registers_north(self):
        sig = var_sig([i32, i64], [f64, u8])
        plan = allocate(sig, NORTH)
        frame = encode_frame(plan, [1, 2, 3.5, 250])
        self.assertTrue(frame.rsa_matches_regs())
        # RSA 覆盖全部寄存器槽，未使用的槽保持零
        self.assertEqual(len(frame.rsa[INT]), NORTH.rsa_int_size)
        self.assertEqual(len(frame.rsa[FLT]), NORTH.rsa_float_size)
        self.assertEqual(bytes(frame.rsa[INT][3]), b"\x00" * 8)

    def test_rsa_snapshot_south_only_fixed_part_uses_regs(self):
        sig = var_sig([i32, i16], [i64, f64])
        plan = allocate(sig, SOUTH)
        frame = encode_frame(plan, [7, -2, 99, 1.25])
        self.assertTrue(frame.rsa_matches_regs())
        # 变参全部走栈，RSA 里只有固定部分的两个槽非零
        self.assertEqual(bytes(frame.rsa[FLT][0]), b"\x00" * 8)
        self.assertEqual(plan.entries[2].on_stack_only, True)

    def test_decode_narrows_promoted_values(self):
        sig = var_sig([i32], [i8, f32])
        values = [10, -12, 2.5]
        plan_n = allocate(sig, NORTH)
        frame_n = encode_frame(plan_n, values)
        decoded_n = decode_frame(plan_n, frame_n)
        self.assertEqual(decoded_n[1], -12)
        # f32 经 f64 提升再收缩，位模式与源 f32 相同
        import struct
        self.assertEqual(struct.pack("<f", decoded_n[2]), struct.pack("<f", 2.5))
        self.assertIsInstance(decoded_n[2], float)

        plan_s = allocate(sig, SOUTH)
        frame_s = encode_frame(plan_s, values)
        decoded_s = decode_frame(plan_s, frame_s)
        self.assertEqual(decoded_s, values)

    def test_variadic_narrowing_out_of_range_rejected(self):
        sig = var_sig([], [i8])
        plan = allocate(sig, NORTH)
        frame = encode_frame(plan, [127])
        # 手工把提升后的 32 位槽改成超出 i8 的值，解码收缩必须报错
        import struct
        frame.int_regs[0][:4] = struct.pack("<i", 128)
        with self.assertRaises(OverflowError):
            decode_frame(plan, frame)

    def test_no_rsa_for_fixed_only_signature(self):
        sig = Signature([i32, i64], variadic=False)
        plan = allocate(sig, NORTH)
        self.assertFalse(plan.rsa_required)
        frame = encode_frame(plan, [1, 2])
        self.assertEqual(frame.rsa, {})


if __name__ == "__main__":
    unittest.main()
