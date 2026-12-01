"""端到端冒烟演示 (合成数据, 无网络/无依赖)。

运行: python3 demo.py
打印内容:
  1. 公开分支剪枝 + 私密选择双侧占材的预留规划;
  2. 两方在分支交汇前后分别重启的材料台账轨迹;
  3. 每方最早能继续的运算。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prepmats.engine import PartyAgent, Workbench  # noqa: E402
from prepmats.store import MaterialState  # noqa: E402

from tests._builders import (  # noqa: E402
    branch_join_graph,
    make_stores,
    make_workbench,
    receipt_for,
)


def line(title: str) -> None:
    print(f"\n=== {title} ===")


def print_status(bench: Workbench) -> None:
    for party in bench.parties:
        st = bench.status(party)
        print(
            f"[{party}] 可用={st.available[:6]}... "
            f"预留={st.reserved} 锁定={st.locked} 已耗={st.consumed}"
        )
        op = bench.earliest(party)
        print(
            f"      最早可继续: instance={op.instance_id} "
            f"material={op.material_id} stage={op.stage}"
        )


def main() -> None:
    graph = branch_join_graph()
    bench, _ = make_workbench(graph)

    line("活跃实例 (公开分支剪枝 m1x; 私密选择 m2/m3 双侧保留)")
    print([m.instance_id for m in graph.active_instances()])

    line("预留规划: 确定性材料编号 1..5")
    plan = bench.reserve_plan()
    print(plan)
    print_status(bench)

    def send_both(inst, payload):
        for party in bench.parties:
            bench.send(party, inst, payload)

    def confirm_both(inst, payload):
        mid = plan[inst]
        rnd = bench._rounds[inst]
        for party in bench.parties:
            bench.deliver_receipt(receipt_for(party, inst, mid, payload, rnd))

    line("交汇前: m0、m1 跑完; m2 两方已发送 (锁定, 回执未齐)")
    send_both("m0", b"m0"); confirm_both("m0", b"m0")
    send_both("m1", b"m1"); confirm_both("m1", b"m1")
    send_both("m2", b"m2")
    print_status(bench)

    line("P1 交汇前掉电重启, 重发 m2 原消息")
    p1 = PartyAgent(bench, "P1")
    p1.crash()
    p1 = PartyAgent.recover(bench, "P1")
    p1.send("m2", b"m2")  # 幂等重发
    print("P1 发送日志保留 m2:", p1.journal().has_sent("m2"))

    confirm_both("m2", b"m2")
    send_both("m3", b"m3"); confirm_both("m3", b"m3")

    line("越过交汇点: m0..m3 已耗, m4 仅预留; P2 掉电并从事件日志重建")
    durable = bench.to_durable()
    rebuilt = Workbench.from_durable(durable, graph, make_stores())
    p2 = PartyAgent.recover(rebuilt, "P2")
    print("P2 历史发送记录:", [
        inst for inst in ("m0", "m1", "m2", "m3")
        if p2.journal().has_sent(inst)
    ])
    print_status(rebuilt)

    line("重建后继续完成交汇后的 m4")
    for party in rebuilt.parties:
        rebuilt.send(party, "m4", b"m4")
    mid4 = rebuilt.allocator.material_for("m4")
    rnd = rebuilt._rounds["m4"]
    for party in rebuilt.parties:
        rebuilt.deliver_receipt(receipt_for(party, "m4", mid4, b"m4", rnd))
    print_status(rebuilt)

    line("最终材料生命周期 (P1 视角)")
    store = rebuilt.allocator.stores["P1"]
    for mid in range(1, 6):
        print(f"  material {mid}: {store.state_of(mid).value}")


if __name__ == "__main__":
    main()
