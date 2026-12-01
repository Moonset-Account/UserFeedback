"""端到端冒烟验证：人工观察三类核心场景的真实波形（非测试断言）。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bus_sim import DelayMode, Simulator, Value


def show(sim, node):
    wave = ", ".join(
        f"t{e['time']}/u{e['microstep']}={e['value']}" for e in sim.waveform(node)
    )
    print(f"  {node:4s}: {wave}")


print("== 1. 窄脉冲：惯性 vs 传输 ==")
for mode in (DelayMode.INERTIAL, DelayMode.TRANSPORT):
    sim = Simulator()
    sim.add_node("IN", initial=Value.ZERO)
    sim.add_node("OUT", initial=Value.ZERO)
    sim.add_source(
        "stim", "IN",
        [(10, Value.ONE), (13, Value.ZERO), (20, Value.ONE), (40, Value.ZERO)],
        initial=Value.ZERO,
    )
    sim.add_wire("w", "IN", "OUT", 10, mode=mode, initial=Value.ZERO)
    sim.run()
    print(f" {mode.value}:")
    show(sim, "OUT")

print("\n== 2. 振荡环（NAND+NOT+NOT，EN t=5 起振）==")
sim = Simulator()
sim.add_node("EN", initial=Value.ZERO)
for n, v in (("R0", Value.ONE), ("R1", Value.ZERO), ("R2", Value.ONE)):
    sim.add_node(n, initial=v)
sim.add_source("en", "EN", [(5, Value.ONE)], initial=Value.ZERO)
sim.add_gate("i0", "NAND", ["R2", "EN"], "R0", initial=Value.ONE)
sim.add_gate("i1", "NOT", ["R0"], "R1", initial=Value.ZERO)
sim.add_gate("i2", "NOT", ["R1"], "R2", initial=Value.ONE)
sim.run()
for r in sim.oscillations():
    print("  report:", r.to_dict())
print("  forced:", sim.forced_nodes(), "EN =", sim.value("EN").value)

print("\n== 3. 同时刻总线争用，两种驱动排列 ==")
for order in (("d0", "d1"), ("d1", "d0")):
    sim = Simulator()
    sim.add_node("BUS", initial=Value.Z)

    def d0():
        sim.add_source("d0", "BUS", [(5, Value.ZERO), (15, Value.Z)], initial=Value.Z)

    def d1():
        sim.add_source("d1", "BUS", [(5, Value.ONE), (15, Value.ONE)], initial=Value.Z)

    for which in order:
        (d0 if which == "d0" else d1)()
    sim.run()
    print(f" order={order}:")
    show(sim, "BUS")

print("\n== 4. 回放中途保存/恢复，保留待撤销传播 ==")
sim = Simulator()
sim.add_node("IN", initial=Value.ZERO)
sim.add_node("OUT", initial=Value.ZERO)
sim.add_source(
    "stim", "IN",
    [(10, Value.ONE), (13, Value.ZERO), (20, Value.ONE)],
    initial=Value.ZERO,
)
sim.add_wire("w", "IN", "OUT", 10, DelayMode.INERTIAL, initial=Value.ZERO)
sim.run_until(14)
mid_pending = sim.pending_events()
restored = Simulator.from_json(sim.to_json())
print("  待发事件(中途):", mid_pending)
print("  恢复后一致:", restored.pending_events() == mid_pending)
sim.run()
restored.run()
print("  波形一致:", restored.waveform("OUT") == sim.waveform("OUT"))
show(restored, "OUT")
