"""组合门四值语义测试。"""

import unittest

from bus_sim import Value
from bus_sim.gates import (
    gate_and,
    gate_buf,
    gate_nand,
    gate_nor,
    gate_not,
    gate_or,
    gate_xor,
    gate_xnor,
)


class GateTruthTableTest(unittest.TestCase):
    def test_not(self):
        self.assertIs(gate_not([Value.ZERO]), Value.ONE)
        self.assertIs(gate_not([Value.ONE]), Value.ZERO)
        self.assertIs(gate_not([Value.Z]), Value.X)
        self.assertIs(gate_not([Value.X]), Value.X)

    def test_buf(self):
        self.assertIs(gate_buf([Value.ONE]), Value.ONE)
        self.assertIs(gate_buf([Value.ZERO]), Value.ZERO)
        self.assertIs(gate_buf([Value.Z]), Value.X)

    def test_and_short_circuit(self):
        self.assertIs(gate_and([Value.ONE, Value.ONE]), Value.ONE)
        self.assertIs(gate_and([Value.ONE, Value.ZERO]), Value.ZERO)
        # 确定的 0 控制位短路，即便另一输入未知。
        self.assertIs(gate_and([Value.ZERO, Value.X]), Value.ZERO)
        self.assertIs(gate_and([Value.ZERO, Value.Z]), Value.ZERO)
        # 1 与未知无法确定。
        self.assertIs(gate_and([Value.ONE, Value.X]), Value.X)
        self.assertIs(gate_and([Value.ONE, Value.Z]), Value.X)

    def test_or_short_circuit(self):
        self.assertIs(gate_or([Value.ZERO, Value.ZERO]), Value.ZERO)
        self.assertIs(gate_or([Value.ZERO, Value.ONE]), Value.ONE)
        self.assertIs(gate_or([Value.ONE, Value.X]), Value.ONE)
        self.assertIs(gate_or([Value.ZERO, Value.Z]), Value.X)

    def test_nand_nor(self):
        self.assertIs(gate_nand([Value.ONE, Value.ONE]), Value.ZERO)
        self.assertIs(gate_nand([Value.ONE, Value.X]), Value.X)
        self.assertIs(gate_nor([Value.ZERO, Value.ZERO]), Value.ONE)
        self.assertIs(gate_nor([Value.ZERO, Value.X]), Value.X)

    def test_xor_needs_all_known(self):
        self.assertIs(gate_xor([Value.ONE, Value.ZERO]), Value.ONE)
        self.assertIs(gate_xor([Value.ONE, Value.ONE]), Value.ZERO)
        self.assertIs(gate_xor([Value.ONE, Value.X]), Value.X)
        self.assertIs(gate_xnor([Value.ONE, Value.ONE]), Value.ONE)

    def test_gate_through_simulator(self):
        from bus_sim import Simulator

        sim = Simulator()
        sim.add_source("a", "A", [(2, Value.ONE), (4, Value.ZERO)], initial=Value.ZERO)
        sim.add_source("b", "B", [(3, Value.ONE)], initial=Value.ZERO)
        sim.add_gate("g_and", "AND", ["A", "B"], "Y", initial=Value.ZERO)
        sim.run()
        wave = [(e["time"], e["microstep"], e["value"]) for e in sim.waveform("Y")]
        # 初始 0&0=0（微步 1 求值无变化）；t=3: 1&1=1；t=4: 0&1=0
        self.assertEqual(
            wave,
            [(0, 0, "0"), (3, 1, "1"), (4, 1, "0")],
        )

    def test_unknown_gate_kind_rejected(self):
        from bus_sim import Simulator

        sim = Simulator()
        with self.assertRaises(ValueError):
            sim.add_gate("bad", "LATCH", ["A"], "Y")


if __name__ == "__main__":
    unittest.main()
