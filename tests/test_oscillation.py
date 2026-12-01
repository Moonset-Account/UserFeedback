"""零时延振荡环检测与隔离测试。"""

import unittest

from bus_sim import Simulator, Value


def build_ring_with_independent_network():
    """带使能端的零时延环（NAND + 两个 NOT）+ 一条独立 BUF 网络。

    EN=0 时 NAND 被钳位为 1，环稳定在自洽态；EN 在 t=5 拉高后
    环失去不动点，进入真正的零时延振荡。
    """
    sim = Simulator()
    sim.add_node("EN", initial=Value.ZERO)
    sim.add_node("R0", initial=Value.ONE)
    sim.add_node("R1", initial=Value.ZERO)
    sim.add_node("R2", initial=Value.ONE)
    sim.add_source("en_src", "EN", [(5, Value.ONE)], initial=Value.ZERO)
    sim.add_gate("i0", "NAND", ["R2", "EN"], "R0", initial=Value.ONE)
    sim.add_gate("i1", "NOT", ["R0"], "R1", initial=Value.ZERO)
    sim.add_gate("i2", "NOT", ["R1"], "R2", initial=Value.ONE)

    sim.add_node("S_IN", initial=Value.ZERO)
    sim.add_node("S_OUT", initial=Value.ZERO)
    sim.add_source("s_stim", "S_IN", [(7, Value.ONE)], initial=Value.ZERO)
    sim.add_gate("s_buf", "BUF", ["S_IN"], "S_OUT", initial=Value.ZERO)
    return sim


class OscillationTest(unittest.TestCase):
    def test_ring_detected_and_forced_unknown(self):
        sim = build_ring_with_independent_network()
        sim.run()

        reports = sim.oscillations()
        self.assertEqual(len(reports), 1)
        report = reports[0]
        self.assertEqual(report.time, 5)
        self.assertEqual(set(report.participants), {"i0", "i1", "i2"})
        self.assertEqual(set(report.forced), {"R0", "R1", "R2"})
        # 重复快照的微步序号应早于当前微步。
        self.assertLess(report.repeating_microstep, report.microstep)

        for node in ("R0", "R1", "R2"):
            self.assertIs(sim.value(node), Value.X)
        self.assertEqual(sim.forced_nodes(), ["R0", "R1", "R2"])
        # 使能端是环外输入，不被强制未知。
        self.assertIs(sim.value("EN"), Value.ONE)

    def test_independent_network_keeps_running(self):
        sim = build_ring_with_independent_network()
        sim.run()
        # 独立网络不受振荡处置影响，t=7 正常翻转。
        wave = [(e["time"], e["microstep"], e["value"]) for e in sim.waveform("S_OUT")]
        self.assertIn((7, 1, "1"), wave)
        self.assertIs(sim.value("S_IN"), Value.ONE)

    def test_oscillation_can_start_after_physical_event(self):
        # 环：R0=NAND(R2,EN), R1=NOT(R0), R2=NOT(R1)。
        # EN=1 时环自激振荡；EN=0 时 NAND 被钳位为 1，环稳定。
        # 激励在 t=5 把 EN 拉高，环在该物理时刻之后才开始振荡。
        sim = Simulator()
        sim.add_node("EN", initial=Value.ZERO)
        sim.add_node("R0", initial=Value.ONE)
        sim.add_node("R1", initial=Value.ZERO)
        sim.add_node("R2", initial=Value.ONE)
        sim.add_source("en_src", "EN", [(5, Value.ONE)], initial=Value.ZERO)
        sim.add_gate("i0", "NAND", ["R2", "EN"], "R0", initial=Value.ONE)
        sim.add_gate("i1", "NOT", ["R0"], "R1", initial=Value.ZERO)
        sim.add_gate("i2", "NOT", ["R1"], "R2", initial=Value.ONE)
        sim.run()
        self.assertEqual(len(sim.oscillations()), 1)
        report = sim.oscillations()[0]
        self.assertEqual(report.time, 5)
        self.assertEqual(set(report.participants), {"i0", "i1", "i2"})
        for node in ("R0", "R1", "R2"):
            self.assertIs(sim.value(node), Value.X)
        # 激励节点不属于振荡环，不被强制未知。
        self.assertIs(sim.value("EN"), Value.ONE)

    def test_stable_ring_initial_state_does_not_report(self):
        # 自洽的 3 反相器环（偶数反相才自洽，这里用 2 个反相器 + 1 个
        # BUF），初始与门初值一致，全程无事件无振荡。
        sim = Simulator()
        sim.add_node("R0", initial=Value.ONE)
        sim.add_node("R1", initial=Value.ZERO)
        sim.add_node("R2", initial=Value.ONE)
        sim.add_gate("i0", "NOT", ["R2"], "R0", initial=Value.ONE)
        sim.add_gate("i1", "NOT", ["R0"], "R1", initial=Value.ZERO)
        sim.add_gate("b2", "BUF", ["R1"], "R2", initial=Value.ONE)
        sim.run()
        self.assertEqual(sim.oscillations(), [])
        self.assertIs(sim.value("R0"), Value.ONE)
        self.assertIs(sim.value("R1"), Value.ZERO)
        self.assertIs(sim.value("R2"), Value.ONE)

    def test_unknown_propagation_terminates_without_false_report(self):
        # 输入在 t=4 变为 X，反相器稳定输出 X，属于收敛而非振荡。
        sim = Simulator()
        sim.add_node("A", initial=Value.ZERO)
        sim.add_node("B", initial=Value.ONE)
        sim.add_source("ax", "A", [(4, Value.X)], initial=Value.ZERO)
        sim.add_gate("n", "NOT", ["A"], "B", initial=Value.ONE)
        sim.run()
        self.assertEqual(sim.oscillations(), [])
        self.assertIs(sim.value("A"), Value.X)
        self.assertIs(sim.value("B"), Value.X)
        wave = [(e["time"], e["microstep"], e["value"]) for e in sim.waveform("B")]
        self.assertEqual(wave, [(0, 0, "1"), (4, 1, "X")])

    def test_zero_delay_wire_oscillation(self):
        # 零时延连线 + 反相器构成环：B --wire--> A, A --NOT--> B。
        sim = Simulator()
        sim.add_node("A", initial=Value.ZERO)
        sim.add_node("B", initial=Value.ONE)
        sim.add_gate("inv", "NOT", ["A"], "B", initial=Value.ONE)
        sim.add_wire("loop", "B", "A", delay=0, mode="inertial")
        sim.run()
        self.assertEqual(len(sim.oscillations()), 1)
        report = sim.oscillations()[0]
        self.assertEqual(set(report.participants), {"inv", "loop"})
        self.assertIs(sim.value("A"), Value.X)
        self.assertIs(sim.value("B"), Value.X)


if __name__ == "__main__":
    unittest.main()
