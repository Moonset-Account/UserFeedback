"""传输 / 惯性延迟与窄脉冲撤销测试。"""

import unittest

from bus_sim import DelayMode, Simulator, Value


def values_at(sim: Simulator, node: str):
    return [(e["time"], e["microstep"], e["value"]) for e in sim.waveform(node)]


class NarrowPulseTest(unittest.TestCase):
    """题面：传输延迟保留每个边沿，惯性延迟取消未稳定到门槛的待发边沿。"""

    def _build(self, mode: DelayMode, rejection=None):
        sim = Simulator()
        sim.add_node("IN", initial=Value.ZERO)
        sim.add_node("OUT", initial=Value.ZERO)
        sim.add_source(
            "stim",
            "IN",
            [
                (10, Value.ONE),   # 上升沿
                (13, Value.ZERO),  # 宽度 3 的窄脉冲
                (20, Value.ONE),   # 正常宽脉冲
                (40, Value.ZERO),
            ],
            initial=Value.ZERO,
        )
        sim.add_wire(
            "w",
            "IN",
            "OUT",
            delay=10,
            mode=mode,
            rejection=rejection,
            initial=Value.ZERO,
        )
        return sim

    def test_inertial_swallows_narrow_pulse(self):
        sim = self._build(DelayMode.INERTIAL)  # r = d = 10
        sim.run()
        self.assertEqual(
            values_at(sim, "OUT"),
            [
                (0, 0, "0"),   # 连线初始驱动显式为 0
                (30, 0, "1"),  # t=20 的宽脉冲上升沿保留，窄脉冲整体被吞
                (50, 0, "0"),
            ],
        )

    def test_transport_keeps_every_edge(self):
        sim = self._build(DelayMode.TRANSPORT)
        sim.run()
        self.assertEqual(
            values_at(sim, "OUT"),
            [
                (0, 0, "0"),
                (20, 0, "1"),  # 10+10
                (23, 0, "0"),  # 13+10，窄脉冲完整保留
                (30, 0, "1"),  # 20+10
                (50, 0, "0"),  # 40+10
            ],
        )

    def test_partial_rejection_window(self):
        # r = 2 < 脉冲宽 3：第一个上升沿不被撤销，窄脉冲得以通过。
        sim = self._build(DelayMode.INERTIAL, rejection=2)
        sim.run()
        self.assertEqual(
            values_at(sim, "OUT"),
            [
                (0, 0, "0"),
                (20, 0, "1"),
                (23, 0, "0"),
                (30, 0, "1"),
                (50, 0, "0"),
            ],
        )

    def test_rejection_bounds_validated(self):
        sim = Simulator()
        sim.add_node("IN")
        sim.add_node("OUT")
        with self.assertRaises(ValueError):
            sim.add_wire("w", "IN", "OUT", delay=5, mode=DelayMode.INERTIAL, rejection=6)
        with self.assertRaises(ValueError):
            sim.add_wire("w2", "IN", "OUT", delay=5, mode=DelayMode.INERTIAL, rejection=-1)

    def test_transport_forces_zero_rejection(self):
        sim = Simulator()
        sim.add_node("IN")
        sim.add_node("OUT")
        wire = sim.add_wire(
            "w", "IN", "OUT", delay=5, mode=DelayMode.TRANSPORT, rejection=4
        )
        self.assertEqual(wire.rejection, 0)

    def test_pending_events_cancelled_before_firing(self):
        sim = self._build(DelayMode.INERTIAL)
        sim.run_until(14)  # 处理完 t=10、t=13，窄脉冲待发边沿应已撤销
        pending = sim.pending_events()
        pending_nodes = {(e["time"], e["value"]) for e in pending}
        # t=20 的上升沿（30,1）仍在；被吞掉的 (20,1)/(23,0) 不在其中。
        self.assertIn((30, "1"), pending_nodes)
        self.assertNotIn((20, "1"), pending_nodes)
        self.assertNotIn((23, "0"), pending_nodes)

    def test_inertial_coalesces_same_value_pending_edge(self):
        sim = Simulator()
        sim.add_node("IN", initial=Value.ZERO)
        sim.add_node("OUT", initial=Value.ZERO)
        sim.add_source(
            "stim",
            "IN",
            [(10, Value.ONE), (12, Value.ZERO), (14, Value.ONE)],
            initial=Value.ZERO,
        )
        sim.add_wire(
            "w", "IN", "OUT", delay=10, mode=DelayMode.INERTIAL,
            initial=Value.ZERO,
        )
        sim.run_until(13)
        pending = {(e["time"], e["value"]) for e in sim.pending_events()}
        # 经历 10/12 两个边后，同值的待发 1 边被合并，只剩一条。
        ones = [t for t, v in pending if v == "1"]
        self.assertEqual(len(ones), 1)
        # 继续跑完，输出最终只反映合并后的单个上升沿。
        sim.run()
        self.assertEqual(
            values_at(sim, "OUT"),
            [(0, 0, "0"), (24, 0, "1")],
        )

    def test_zero_delay_wire_is_direct_through(self):
        sim = Simulator()
        sim.add_node("IN", initial=Value.ZERO)
        sim.add_node("OUT", initial=Value.ZERO)
        sim.add_source("stim", "IN", [(5, Value.ONE)], initial=Value.ZERO)
        sim.add_wire("w", "IN", "OUT", delay=0, mode=DelayMode.INERTIAL)
        sim.run()
        # 零时延连线透明：OUT 的有效驱动即源节点，初值直接为 0，
        # t=5 在微步 1 翻为 1，无独立的高阻过渡记录。
        self.assertEqual(
            values_at(sim, "OUT"), [(0, 0, "0"), (5, 1, "1")]
        )


if __name__ == "__main__":
    unittest.main()
