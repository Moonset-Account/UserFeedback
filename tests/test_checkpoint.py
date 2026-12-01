"""回放中途保存 / 恢复测试：待撤销传播、微步与波形必须保留。"""

import json
import os
import tempfile
import unittest

from bus_sim import DelayMode, Simulator, Value


class CheckpointTest(unittest.TestCase):
    def _build(self):
        sim = Simulator()
        sim.add_node("IN", initial=Value.ZERO)
        sim.add_node("OUT", initial=Value.ZERO)
        sim.add_source(
            "stim",
            "IN",
            [(10, Value.ONE), (13, Value.ZERO), (20, Value.ONE), (40, Value.ZERO)],
            initial=Value.ZERO,
        )
        sim.add_wire("w", "IN", "OUT", delay=10, mode=DelayMode.INERTIAL)
        sim.add_node("LOG", initial=Value.ZERO)
        sim.add_gate("probe", "BUF", ["OUT"], "LOG", initial=Value.ZERO)
        return sim

    def test_pending_propagation_survives_restore(self):
        sim = self._build()
        sim.run_until(14)  # 窄脉冲的待发边沿已撤销，宽脉冲边仍在队列
        snapshot = sim.to_json()
        restored = Simulator.from_json(snapshot)

        self.assertEqual(restored.pending_events(), sim.pending_events())
        self.assertEqual(restored.time, sim.time)
        self.assertEqual(restored.phase, sim.phase)

        sim.run()
        restored.run()
        self.assertEqual(restored.waveform("OUT"), sim.waveform("OUT"))
        self.assertEqual(restored.waveform("LOG"), sim.waveform("LOG"))

    def test_file_roundtrip(self):
        sim = self._build()
        sim.run_until(12)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "snapshot.json")
            sim.save(path)
            with open(path, encoding="utf-8") as handle:
                json.load(handle)  # 必须是合法 JSON
            restored = Simulator.load(path)
        sim.run()
        restored.run()
        self.assertEqual(restored.to_json()["waveform"], sim.to_json()["waveform"])

    def test_microstep_preserved_in_checkpoint(self):
        # 三级零时延 BUF：在 t=8 事件触发后的微步中途保存，
        # 恢复对象必须保留微步序号并从同一状态继续。
        sim = Simulator()
        sim.add_node("A", initial=Value.ZERO)
        sim.add_node("B", initial=Value.ZERO)
        sim.add_node("C", initial=Value.ZERO)
        sim.add_node("D", initial=Value.ZERO)
        sim.add_source("s", "A", [(8, Value.ONE)], initial=Value.ZERO)
        sim.add_gate("g1", "BUF", ["A"], "B", initial=Value.ZERO)
        sim.add_gate("g2", "BUF", ["B"], "C", initial=Value.ZERO)
        sim.add_gate("g3", "BUF", ["C"], "D", initial=Value.ZERO)

        # 无环组合网络在 t=0 拓扑上电即建立；step() 推进到最早的
        # 物理事件（t=8）并执行微步 1（limit 会停在事件前，故用 step）。
        while sim.time < 8 and sim.has_work():
            sim.step()
        self.assertEqual(sim.time, 8)
        self.assertEqual(sim.microstep, 1)
        self.assertIs(sim.value("B"), Value.ONE)
        self.assertIs(sim.value("C"), Value.ZERO)

        restored = Simulator.from_json(sim.to_json())
        self.assertEqual(restored.microstep, 1)
        self.assertEqual(restored.time, 8)
        self.assertEqual(restored.phase, "microstep")

        restored.run()
        sim.run()
        self.assertIs(restored.value("D"), Value.ONE)
        self.assertEqual(restored.waveform("D"), sim.waveform("D"))
        self.assertEqual(
            [(e["time"], e["microstep"]) for e in restored.waveform("D")],
            [(0, 0), (8, 3)],
        )

    def test_oscillation_state_restored(self):
        # 事件触发的 NAND+NOT+NOT 环：EN 在 t=5 拉高后振荡。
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

        restored = Simulator.from_json(sim.to_json())
        self.assertEqual(
            [r.to_dict() for r in restored.oscillations()],
            [r.to_dict() for r in sim.oscillations()],
        )
        self.assertEqual(restored.forced_nodes(), sim.forced_nodes())
        for node in ("R0", "R1", "R2"):
            self.assertIs(restored.value(node), Value.X)
        self.assertIs(restored.value("EN"), Value.ONE)

    def test_structure_frozen_after_initialization(self):
        sim = Simulator()
        sim.add_node("A")
        sim.add_source("s", "A", [(1, Value.ONE)])
        sim.run_until(1)
        with self.assertRaises(Exception):
            sim.add_node("B")
        with self.assertRaises(Exception):
            sim.add_gate("g", "BUF", ["A"], "B")


if __name__ == "__main__":
    unittest.main()
