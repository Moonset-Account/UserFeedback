"""题面综合验收：窄脉冲 + 振荡环 + 同时稳定总线（两种输入排列）。

每个排列都在回放中途保存一次快照再恢复，要求恢复前后的完整
波形与一口气跑完的参考波形逐字段一致。
"""

import unittest

from bus_sim import DelayMode, Simulator, Value


def build_integrated(driver_order):
    """构造三条相互独立的网络。

    1. 窄脉冲：惯性连线吞掉宽度 3 的脉冲，传输对照线保留它；
    2. 振荡环：三个零时延反相器，检测后标 X 并继续；
    3. 同时稳定总线：两个驱动在同一物理时刻一起更新。
    """
    sim = Simulator()

    # ---- 网络 1：窄脉冲 ------------------------------------------------
    sim.add_node("P_IN", initial=Value.ZERO)
    sim.add_node("P_I", initial=Value.ZERO)
    sim.add_node("P_T", initial=Value.ZERO)
    sim.add_source(
        "pulse",
        "P_IN",
        [(10, Value.ONE), (13, Value.ZERO), (20, Value.ONE), (40, Value.ZERO)],
        initial=Value.ZERO,
    )
    sim.add_wire(
        "w_inertial", "P_IN", "P_I", delay=10,
        mode=DelayMode.INERTIAL, initial=Value.ZERO,
    )
    sim.add_wire(
        "w_transport", "P_IN", "P_T", delay=10,
        mode=DelayMode.TRANSPORT, initial=Value.ZERO,
    )

    # ---- 网络 2：振荡环（EN 在 t=18 拉高后进入零时延振荡）-------------
    sim.add_node("EN", initial=Value.ZERO)
    sim.add_node("R0", initial=Value.ONE)
    sim.add_node("R1", initial=Value.ZERO)
    sim.add_node("R2", initial=Value.ONE)
    sim.add_source("en_src", "EN", [(18, Value.ONE)], initial=Value.ZERO)
    sim.add_gate("i0", "NAND", ["R2", "EN"], "R0", initial=Value.ONE)
    sim.add_gate("i1", "NOT", ["R0"], "R1", initial=Value.ZERO)
    sim.add_gate("i2", "NOT", ["R1"], "R2", initial=Value.ONE)

    # ---- 网络 3：同时刻稳定总线 ---------------------------------------
    sim.add_node("BUS", initial=Value.Z)

    def add_zero_driver():
        sim.add_source(
            "d_zero",
            "BUS",
            [(12, Value.ZERO), (25, Value.Z)],
            initial=Value.Z,
        )

    def add_one_driver():
        sim.add_source(
            "d_one",
            "BUS",
            [(12, Value.ONE), (25, Value.ONE)],
            initial=Value.Z,
        )

    for which in driver_order:
        if which == "zero":
            add_zero_driver()
        else:
            add_one_driver()

    return sim


ALL_NODES = ["P_IN", "P_I", "P_T", "EN", "R0", "R1", "R2", "BUS"]
EXPECTED_INERTIAL = [(0, 0, "0"), (30, 0, "1"), (50, 0, "0")]
EXPECTED_TRANSPORT = [
    (0, 0, "0"),
    (20, 0, "1"),
    (23, 0, "0"),
    (30, 0, "1"),
    (50, 0, "0"),
]


class IntegratedScenarioTest(unittest.TestCase):
    def test_waveforms_match_between_permutations(self):
        reference = build_integrated(("zero", "one"))
        reference.run()
        swapped = build_integrated(("one", "zero"))
        swapped.run()

        for node in ALL_NODES:
            self.assertEqual(
                reference.waveform(node),
                swapped.waveform(node),
                msg=f"节点 {node} 的波形依赖驱动插入排列",
            )

        # 窄脉冲核对
        inertial = [(e["time"], e["microstep"], e["value"])
                    for e in reference.waveform("P_I")]
        transport = [(e["time"], e["microstep"], e["value"])
                     for e in reference.waveform("P_T")]
        self.assertEqual(inertial, EXPECTED_INERTIAL)
        self.assertEqual(transport, EXPECTED_TRANSPORT)

        # 振荡环核对
        reports = reference.oscillations()
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].time, 18)
        self.assertEqual(set(reports[0].participants), {"i0", "i1", "i2"})
        for node in ("R0", "R1", "R2"):
            self.assertIs(reference.value(node), Value.X)
        self.assertIs(reference.value("EN"), Value.ONE)

        # 同时稳定总线核对：争用 X -> 高阻被忽略后稳定为 1
        bus = [(e["time"], e["value"]) for e in reference.waveform("BUS")]
        self.assertEqual(bus, [(0, "Z"), (12, "X"), (25, "1")])

    def test_checkpoint_mid_replay_preserves_everything(self):
        for order in (("zero", "one"), ("one", "zero")):
            with self.subTest(order=order):
                full = build_integrated(order)
                full.run()

                replayed = build_integrated(order)
                # 回放中途：t=14 时窄脉冲待发边沿刚被撤销、t=12 总线争用已发生
                replayed.run_until(14)
                pending_before = replayed.pending_events()
                restored = Simulator.from_json(replayed.to_json())
                self.assertEqual(restored.pending_events(), pending_before)
                restored.run()

                for node in ALL_NODES:
                    self.assertEqual(
                        restored.waveform(node),
                        full.waveform(node),
                        msg=f"排列 {order} 节点 {node} 恢复后波形不一致",
                    )
                self.assertEqual(
                    [r.to_dict() for r in restored.oscillations()],
                    [r.to_dict() for r in full.oscillations()],
                )
                self.assertEqual(restored.forced_nodes(), full.forced_nodes())

    def test_step_descriptor_and_exhaustion(self):
        sim = build_integrated(("zero", "one"))
        # 无环部分在 t=0 拓扑上电即稳定，首个 step() 直接处理最早的
        # 物理事件（窄脉冲上升沿 t=10）及其后续微步。
        descriptor = sim.step()
        self.assertEqual(descriptor["time"], 10)
        self.assertEqual(descriptor["phase"], "physical")
        sim.run()
        self.assertFalse(sim.has_work())
        # 再跑一次是空操作而非报错。
        sim.run()


if __name__ == "__main__":
    unittest.main()
