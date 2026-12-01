"""同一物理时刻多驱动一起更新与总线争用测试。"""

import unittest

from bus_sim import Simulator, Value


def build_bus(order):
    """两个激励在同一时刻驱动同一总线，order 控制构件插入排列。"""
    sim = Simulator()
    sim.add_node("BUS", initial=Value.Z)

    def add_d0():
        sim.add_source("d0", "BUS", [(5, Value.ZERO), (15, Value.Z)], initial=Value.Z)

    def add_d1():
        sim.add_source("d1", "BUS", [(5, Value.ONE), (15, Value.ONE)], initial=Value.Z)

    for which in order:
        (add_d0 if which == "d0" else add_d1)()
    return sim


class SimultaneousBusTest(unittest.TestCase):
    def test_contention_independent_of_input_permutation(self):
        orders = [("d0", "d1"), ("d1", "d0")]
        waveforms = []
        finals = []
        for order in orders:
            sim = build_bus(order)
            sim.run()
            waveforms.append(sim.waveform("BUS"))
            finals.append(sim.value("BUS"))

        self.assertEqual(waveforms[0], waveforms[1])
        # t=5：0 与 1 争用 -> X；t=15：d0 高阻被忽略 -> 1。
        self.assertEqual(
            [(e["time"], e["value"]) for e in waveforms[0]],
            [(0, "Z"), (5, "X"), (15, "1")],
        )
        self.assertEqual(finals, [Value.ONE, Value.ONE])

    def test_unknown_driver_wins_over_contention(self):
        sim = Simulator()
        sim.add_node("BUS", initial=Value.Z)
        sim.add_source("d0", "BUS", [(5, Value.ZERO)], initial=Value.Z)
        sim.add_source("d1", "BUS", [(5, Value.ONE)], initial=Value.Z)
        sim.add_source("d2", "BUS", [(5, Value.X)], initial=Value.Z)
        sim.run()
        self.assertIs(sim.value("BUS"), Value.X)

    def test_all_high_impedance_returns_high_impedance(self):
        sim = Simulator()
        sim.add_node("BUS", initial=Value.ONE)
        sim.add_source("d0", "BUS", [(4, Value.Z)], initial=Value.Z)
        sim.add_source("d1", "BUS", [(4, Value.Z)], initial=Value.ONE)
        sim.run()
        self.assertIs(sim.value("BUS"), Value.Z)

    def test_drivers_update_together_before_propagation(self):
        # 同一时刻两个驱动变化，门只在后续微步看到“一起更新后”的输入。
        sim = Simulator()
        sim.add_node("A", initial=Value.ZERO)
        sim.add_node("B", initial=Value.ONE)
        sim.add_node("Y", initial=Value.Z)
        sim.add_source("sa", "A", [(5, Value.ONE)], initial=Value.ZERO)
        sim.add_source("sb", "B", [(5, Value.ZERO)], initial=Value.ONE)
        sim.add_gate("eq", "XNOR", ["A", "B"], "Y", initial=Value.Z)
        sim.run()
        wave = [(e["time"], e["microstep"], e["value"]) for e in sim.waveform("Y")]
        # 拓扑上电时门一次性建立：节点初值 Z 被门输出 0 取代（同为 t=0
        # microstep 0）；t=5 同刻交换输入后 1 XNOR 0 仍为 0，无毛刺。
        self.assertEqual(wave, [(0, 0, "Z"), (0, 0, "0")])

    def test_microstep_records_combinational_propagation(self):
        sim = Simulator()
        sim.add_node("A", initial=Value.ZERO)
        sim.add_node("B", initial=Value.ZERO)
        sim.add_node("C", initial=Value.ZERO)
        sim.add_source("s", "A", [(3, Value.ONE)], initial=Value.ZERO)
        sim.add_gate("g1", "BUF", ["A"], "B", initial=Value.ZERO)
        sim.add_gate("g2", "BUF", ["B"], "C", initial=Value.ZERO)
        sim.run()
        wave_b = [(e["time"], e["microstep"], e["value"]) for e in sim.waveform("B")]
        wave_c = [(e["time"], e["microstep"], e["value"]) for e in sim.waveform("C")]
        self.assertEqual(wave_b, [(0, 0, "0"), (3, 1, "1")])
        self.assertEqual(wave_c, [(0, 0, "0"), (3, 2, "1")])


if __name__ == "__main__":
    unittest.main()
